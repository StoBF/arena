extends Node
## Actual persistent dock handlers and shared binding; no HTTP or external chat.
const Dock := preload("res://scripts/ui/components/GlobalChatDock.gd")

const Binding := preload("res://scripts/ui/components/ChatPanelBinding.gd")
const Words := preload("res://scripts/ui/components/ChatPresentationText.gd")
const ArenaWords := preload("res://scripts/arena/ArenaText.gd")


class CounterChat extends Node:
	signal message_received(channel: String, data: Dictionary)
	signal connection_changed(connected: bool)
	signal inbox_changed(items: Array, unread_count: int)
	signal send_state_changed(state: String)
	signal release_history
	var connects: Array = []
	var histories: Array = []
	var sends: Array = []
	var disconnects: int = 0
	var watchers: int = 0
	var hold_history: bool = false
	var accept_send: bool = true
	var connected: bool = true
	var _send_retry_available: bool = false
	var _send_pending: Dictionary = {}
	func watch_inbox() -> void:
		watchers += 1
	func unwatch_inbox() -> void:
		watchers -= 1
	var inbox: Array = []
	func inbox_items() -> Array:
		return inbox
	func unread_count() -> int:
		return 0
	func mark_private_read(_sender: int, _through: int) -> void:
		pass
	func connect_channel(channel: String) -> void:
		connects.append(channel)
	func disconnect_current() -> void:
		disconnects += 1
	func is_connected_to_chat() -> bool:
		return connected
	func load_history(channel: String, recipient: int = 0) -> Array:
		histories.append([channel, recipient])
		if hold_history:
			await release_history
		return [{"id": 101, "sender_id": 2, "text": "history:" + channel}]
	func send_message(text: String, recipient: int = 0) -> bool:
		sends.append([text, recipient])
		if accept_send: send_state_changed.emit("stored")
		return accept_send



var _checks: int = 0
var _failures: Array[String] = []


func _ready() -> void:
	_run.call_deferred()


func _check(condition: bool, description: String) -> void:
	_checks += 1
	if not condition:
		_failures.append(description)
		push_error("[HubChatBindingTest] " + description)


func _run() -> void:
	var previous_locale: String = ArenaWords.locale
	ArenaWords.locale = "en"
	AppState.clear_tokens()
	AppState.set_user({"id": 1, "nickname": "Fixture"})
	await _test_actual_hub_handlers()
	await _test_localized_binding()
	ArenaWords.locale = previous_locale
	AppState.clear_tokens()
	await get_tree().process_frame
	print("[HubChatBindingTest] checks=%d failures=%d" % [_checks, _failures.size()])
	get_tree().quit(0 if _failures.is_empty() else 1)


func _test_actual_hub_handlers() -> void:
	var manager := CounterChat.new()
	add_child(manager)
	manager.hold_history = true
	var hub := Dock.new()
	hub.chat_manager = manager
	add_child(hub)
	var binding: Node = hub.binding
	_check(manager.watchers == 1 and manager.message_received.get_connections().size() == 1,
		"one binding owns inbox watch and incoming subscription")
	manager.hold_history = true
	hub.binding.switch_channel("general")
	_check(manager.histories == [["general", 0]] and manager.connects == ["general"],
		"one Shell channel selection performs one history read and one socket selection")
	_check(manager.disconnects == 1, "one selection closes the previous socket once")
	manager.message_received.emit("general", {"sender_id": 2, "text": "live-during-history"})
	_check(binding._entries.is_empty(), "incoming messages wait for the selected history")
	manager.hold_history = false
	manager.release_history.emit()
	await get_tree().process_frame
	_check(hub.messages.get_parsed_text().count("history:general") == 1,
		"the selected history is rendered once")
	_check(hub.messages.get_parsed_text().count("live-during-history") == 1,
		"one incoming signal renders one buffered entry")
	hub.binding.append_message({"sender_id": 2, "text": "[b]literal-hub-entry[/b]"})
	_check(hub.messages.get_parsed_text().count("[b]literal-hub-entry[/b]") == 1,
		"actual shell append delegates once and preserves literal user BBCode")
	hub.binding.receive_message("general", {"sender_id": 2, "text": "direct-handler-entry"})
	_check(hub.messages.get_parsed_text().count("direct-handler-entry") == 1,
		"actual shell incoming handler delegates once")
	hub.input.text = "accepted draft"
	hub.send.pressed.emit()
	_check(manager.sends == [["accepted draft", 0]] and hub.input.text == "",
		"one real Send button press sends once and clears the accepted draft")
	manager.accept_send = false
	hub.input.text = "retained draft"
	hub.input.text_submitted.emit("retained draft")
	_check(manager.sends.size() == 2 and manager.sends[1] == ["retained draft", 0]
		and hub.input.text == "retained draft", "failed shell send is attempted once and keeps its draft")
	var selections: int = manager.connects.size()
	var reads: int = manager.histories.size()
	hub.binding.switch_channel("private")
	_check(manager.connects.size() == selections and manager.histories.size() == reads
		and hub.send.disabled, "private tab without a recipient starts no history or socket")
	binding._on_recipient_submitted("7")
	_check(manager.histories.back() == ["private", 7] and manager.histories.size() == reads + 1
		and manager.connects.size() == selections + 1, "private recipient selection reads and connects once")
	manager.accept_send = true
	hub.input.text = "private draft"
	hub._send_message()
	_check(manager.sends.back() == ["private draft", 7] and manager.sends.size() == 3,
		"actual shell send retains the chosen private recipient")
	hub.binding.switch_channel("trade")
	hub.binding.switch_channel("private")
	_check(binding._recipient_id == 7 and manager.histories.back() == ["private", 7],
		"returning to the private tab remembers its recipient")
	var entries: int = binding._entries.size()
	manager.message_received.emit("private", {"sender_id": 8, "recipient_id": 1, "text": "other-dialog"})
	_check(binding._entries.size() == entries, "unrelated private conversations stay out of the selected dialog")
	remove_child(hub)
	_check(manager.watchers == 0 and manager.message_received.get_connections().is_empty(),
		"Shell teardown synchronously releases its binding subscription and inbox watch")
	hub.queue_free()
	manager.queue_free()
	await get_tree().process_frame


func _test_localized_binding() -> void:
	var expected: Dictionary = {
		"en": ["General", "Trade", "Private", "Send", ""],
		"uk": ["Загальний", "Торгівля", "Приватний", "Надіслати", ""],
		"pl": ["Ogólny", "Handel", "Prywatny", "Wyślij", ""],
	}
	for locale in ["en", "uk", "pl"]:
		ArenaWords.locale = locale
		var manager := CounterChat.new()
		add_child(manager)
		var panel := VBoxContainer.new()
		add_child(panel)
		var messages := RichTextLabel.new()
		panel.add_child(messages)
		var input := LineEdit.new()
		panel.add_child(input)
		var send := Button.new()
		panel.add_child(send)
		var tabs: Array = []
		for _index in range(3):
			var tab := Button.new()
			panel.add_child(tab)
			tabs.append(tab)
		var binding := Binding.new()
		panel.add_child(binding)
		binding.configure(manager, messages, input, send, tabs)
		await binding.switch_channel("general")
		_check([tabs[0].text, tabs[1].text, tabs[2].text, send.text, binding._status.text] == expected[locale],
			locale + ": visible channel/send/connection labels use the selected locale")
		_check(input.placeholder_text == Words.text("message_placeholder")
			and binding._recipient.placeholder_text == Words.text("player_id")
			and binding._recipient.tooltip_text == Words.text("private_recipient"),
			locale + ": message and recipient controls use the selected locale")
		manager.inbox = [{"sender_id": 7, "unread_count": 105, "latest_text": "hello"}]
		manager.inbox_changed.emit(manager.inbox, 105)
		_check(tabs[2].text == Words.text("private_badge", {"count": "99+"})
			and binding._notice.visible and binding._notice.text == "● " + Words.text("player", {"id": 7}) + " (105) · hello",
			locale + ": unread labels localize while preserving the bounded badge and recipient ID")
		manager.accept_send = false
		input.text = "draft"
		binding.send_message()
		_check(binding._status.text == Words.text("send_failed") and input.text == "draft",
			locale + ": failed-send explanation is localized and preserves its draft")
		await binding.switch_channel("private")
		_check(binding._status.text == Words.text("no_recipient"), locale + ": missing-recipient status is localized")
		binding._on_recipient_submitted("invalid")
		_check(binding._status.text == Words.text("another_player"), locale + ": recipient validation is localized")
		binding.show_room(0)
		_check(binding._status.text == Words.text("no_room"), locale + ": absent-room status is localized")
		_check(Words.CATALOGUES[locale].keys().size() == Words.CATALOGUES.en.keys().size(),
			locale + ": the shared chat catalogue covers every English key")
		remove_child(panel)
		panel.queue_free()
		manager.queue_free()
		await get_tree().process_frame
