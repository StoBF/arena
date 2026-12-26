extends Node
## A private message must say who wrote, open its own conversation and stay
## unread until then. Real dock and binding; the transport is scripted.
const Dock := preload("res://scripts/ui/components/GlobalChatDock.gd")
const Words := preload("res://scripts/ui/components/ChatPresentationText.gd")
const ArenaWords := preload("res://scripts/arena/ArenaText.gd")

class Transport extends Node:
	signal message_received(channel: String, data: Dictionary)
	signal connection_changed(connected: bool)
	signal inbox_changed(items: Array, unread_count: int)
	var inbox: Array = []
	var history: Array = []
	var reads: Array = []
	var connected := true
	func watch_inbox() -> void: pass
	func unwatch_inbox() -> void: pass
	func inbox_items() -> Array: return inbox
	func unread_count() -> int: return inbox.size()
	func connect_channel(_channel: String) -> void: pass
	func disconnect_current() -> void: pass
	func is_connected_to_chat() -> bool: return connected
	func load_history(channel: String, _peer: int = 0) -> Array: return history if channel == "private" else []
	func mark_private_read(peer: int, through: int) -> void: reads.append([peer, through])
	func send_message(_text: String, _peer: int = 0) -> bool: return true

class History extends "res://autoload/ChatManager.gd":
	var paths: Array = []
	var answers: Array = []
	func _ready() -> void: set_process(false)
	func _ensure_live_session() -> bool: return true
	func _request_history(path: String) -> Dictionary:
		paths.append(path)
		return answers.pop_front()

const TEXT := "Привіт! Зустріч о 20:00 на арені 🔥 — ґава, їжак, єнот"
var failures := 0
var checks := 0

func check(value: bool, description: String) -> void:
	checks += 1
	if not value:
		failures += 1
		push_error("[PrivateConversationTest] " + description)

func _ready() -> void:
	_run.call_deferred()

func utc(offset: int = 0) -> String:
	return Time.get_datetime_string_from_unix_time(int(Time.get_unix_time_from_system()) + offset)

func answer(binding: Node, incoming: Array, sent: Array = []) -> void:
	binding._receive_requests({"ok": true, "items": incoming, "sent": sent}, {"epoch": AppState.session_epoch(), "generation": binding.get("_requests_generation")})

func buttons(root: Node) -> Array:
	return root.find_children("*", "Button", true, false).filter(func(node: Button) -> bool: return node.is_visible_in_tree())

func press(dock: Control, part: String) -> bool:
	for button: Button in buttons(dock):
		if part in button.text:
			button.pressed.emit()
			return true
	return false

func shown(dock: Control, part: String) -> bool:
	return buttons(dock).any(func(button: Button) -> bool: return part in button.text) or (dock.messages.is_visible_in_tree() and part in dock.messages.get_parsed_text())

func _run() -> void:
	ArenaWords.locale = "uk"
	AppState.store_tokens("offline-fixture", "offline-fixture")
	NetworkManager._auth_state = "recovering"
	AppState.set_user({"id": 1, "nickname": "Богдана"})
	var transport := Transport.new()
	add_child(transport)
	var dock := Dock.new()
	dock.chat_manager = transport
	add_child(dock)
	var binding: Node = dock.binding
	await _frames()

	# 1. A request arrives while the player is typing in the general chat.
	dock.input.text = "недописане"
	dock.input.text_changed.emit(dock.input.text)
	var request := {"id": 5, "sender_id": 7, "nickname": "Андрій", "preview": TEXT, "created_at": utc() + "Z"}
	answer(binding, [request])
	check(shown(dock, "Андрій") and shown(dock, "Привіт!"), "the notice names the sender and shows the words")
	check(shown(dock, Time.get_time_string_from_system().substr(0, 5)), "the notice shows the player's own clock")
	check(binding._channel == "general" and dock.input.text == "недописане", "the notice changes neither the channel nor the draft")
	check(press(dock, "Андрій"), "the notice can be pressed")
	await _frames()
	check(binding._channel == "private" and binding._recipient_id == 7 and TEXT in dock.messages.get_parsed_text(), "the notice opens this conversation with the full text")
	check(shown(dock, "Прийняти") and shown(dock, "Відхилити") and shown(dock, "Заблокувати"), "all three answers are offered beside the text")
	check(dock.send.disabled and binding._status.text.contains("Андрій") and transport.reads.is_empty(), "no reply is possible, and nothing counts as read, before consent")
	press(dock, "Загальний")
	await _frames()
	check(dock.input.text == "недописане", "the draft is back in the general chat")

	# 2. Several people wrote: the private tab lists them all.
	transport.inbox = [{"sender_id": 8, "nickname": "Марія", "unread_count": 2, "last_delivery_id": 41, "latest_text": "Як справи?", "created_at": utc()}]
	transport.inbox_changed.emit(transport.inbox, 2)
	press(dock, "Приватний")
	await _frames()
	check(shown(dock, "Запит: Андрій") and shown(dock, "● Марія (2)"), "the private tab lists the request and the unread conversation")
	transport.history = [{"id": 90, "delivery_id": 40, "sender_id": 8, "recipient_id": 1, "nickname": "Марія", "text": "Привіт", "created_at": utc(-60)},
		{"id": 91, "delivery_id": 41, "sender_id": 8, "recipient_id": 1, "nickname": "Марія", "text": "Як справи?", "created_at": utc()}]
	check(transport.reads.is_empty(), "a listed message is still unread")
	press(dock, "Марія")
	await _frames()
	check("Як справи?" in dock.messages.get_parsed_text() and dock.input.editable, "the list opens the conversation with a reply field")
	binding._acknowledge_displayed_private()
	check(transport.reads == [[8, 41]], "only the opened conversation becomes read")
	transport.inbox = []
	transport.inbox_changed.emit([], 0)
	dock.input.text = "відповідь"
	dock.input.text_changed.emit(dock.input.text)
	transport.inbox = [{"sender_id": 9, "nickname": "Олег", "unread_count": 1, "latest_text": "Ще один", "created_at": utc()}]
	transport.inbox_changed.emit(transport.inbox, 1)
	check(binding._recipient_id == 8 and dock.input.text == "відповідь" and shown(dock, "Олег"), "another sender is announced without interrupting the reply")

	# 3. The sender sees the true state of a request.
	transport.history = []
	binding._contacts[6] = "Ірина"
	await binding.switch_channel("private", 6)
	answer(binding, [], [{"id": 11, "recipient_id": 6, "nickname": "Ірина", "preview": "Моє перше", "created_at": utc() + "Z", "status": "pending"}])
	check("Моє перше" in dock.messages.get_parsed_text() and binding._status.text == Words.text("sent_pending", {"name": "Ірина"}), "a waiting request is shown as not delivered")
	dock.input.text = "друге"
	dock.input.text_changed.emit(dock.input.text)
	check(dock.send.disabled and dock.input.text == "друге", "a second message waits for consent and keeps its draft")
	answer(binding, [], [{"id": 11, "recipient_id": 6, "nickname": "Ірина", "preview": "Моє перше", "created_at": utc() + "Z", "status": "not_accepted"}])
	check(binding._status.text == Words.text("sent_not_accepted"), "a refused request is not shown as delivered")
	transport.message_received.emit("private", {"id": 95, "type": "private", "sender_id": 1, "recipient_id": 6, "nickname": "Богдана", "text": "Моє перше", "created_at": utc()})
	check(dock.messages.get_parsed_text().count("Моє перше") == 1 and binding._status.text == "", "an accepted request becomes one ordinary message")

	# 4. A late answer from before a local decision cannot bring a request back.
	binding._requests_changed()
	binding._receive_requests({"ok": true, "items": [request]}, {"epoch": AppState.session_epoch(), "generation": binding._requests_generation - 1})
	check(binding._requests.is_empty(), "an outdated answer is ignored")

	# 5. Another player signs in through the same window.
	answer(binding, [request], [{"id": 11, "recipient_id": 6, "nickname": "Ірина", "preview": "Моє перше", "created_at": utc(), "status": "pending"}])
	transport.inbox = []
	AppState.set_user({"id": 2, "nickname": "Інший"})
	await _frames()
	press(dock, "Приватний")
	await _frames()
	for secret in ["Андрій", "Марія", "Олег", "Ірина", "Моє перше", "Привіт"]:
		check(not shown(dock, secret), "the next player does not see: " + secret)
	remove_child(dock)
	dock.queue_free()
	transport.queue_free()

	# 6. History comes from the stored conversation, and a failure is not an empty one.
	AppState.set_user({"id": 1, "nickname": "Богдана"})
	var manager := History.new()
	add_child(manager)
	manager._active_channel = "private"
	manager.answers = [{"ok": false, "_status_code": 0}, {"ok": true, "items": [{"id": 2}, {"id": 1}]}]
	var rows: Array = await manager.load_history("private", 7)
	check(rows.size() == 2 and int(rows[0].id) == 1 and manager.paths.size() == 2, "a conversation loads after the connection returns")
	check(manager.paths[0].begins_with("/chat/private-history?user_id=1&other_id=7"), "messages from before this login are included")
	manager.queue_free()
	AppState.clear_tokens()
	await _frames()
	print("[PrivateConversationTest] checks=%d failures=%d" % [checks, failures])
	get_tree().quit(0 if failures == 0 else 1)

func _frames() -> void:
	for index in 4:
		await get_tree().process_frame
