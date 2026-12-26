extends Node
## Offline shell invariants use the real Main layout, dock, and binding with a counting transport.
const ChatTests := preload("res://tests/test_hub_chat_binding.gd")
const Words := preload("res://scripts/arena/ArenaText.gd")

class ShellFixture extends "res://scenes/Main.gd":
	func _ready() -> void:
		theme = ThemeController.grid_theme
		UIManager.set_viewport(_viewport)
		UIManager.application_shell = self
		_build_application_dock()
		_build_result_notice()
		AppState.session_changed.connect(_update_application_space)

class RoomTransport extends "res://autoload/ChatManager.gd":
	var opened := 0
	var requested: Array = []
	var posted: Array = []
	signal release_post(response: Dictionary)
	func _open_socket() -> void:
		opened += 1
		_connected = true
		connection_changed.emit(true)
	func _request_history(path: String) -> Dictionary:
		requested.append(path)
		if path.contains("/42/chat/history"):
			return {"ok": true, "total": 1, "items": [{"id": 1001, "room_id": 42,
				"sender_user_id": 7, "sender_name": "Mira", "text": "persisted room history"}]}
		return {"ok": true, "items": []}
	func _post_room_message(room_id: int, text: String) -> Dictionary:
		posted.append([room_id, text])
		return await release_post

var _checks := 0
var _failures: Array[String] = []

func _ready() -> void:
	_run.call_deferred()

func _check(condition: bool, description: String) -> void:
	_checks += 1
	if not condition:
		_failures.append(description)
		push_error("[GlobalChatShellTest] " + description)

func _frames(count := 5) -> void:
	for frame in range(count):
		await get_tree().process_frame

func _run() -> void:
	AppState.clear_tokens()
	AppState.store_tokens("offline-shell-fixture", "offline-shell-refresh")
	# No fixture credential or request may leave this test process.
	NetworkManager._auth_state = "recovering"
	NetworkManager._refresh_retry_after = 2147483647
	AppState.set_user({"id": 1, "nickname": "Offline fixture"})
	var manager := ChatTests.CounterChat.new()
	add_child(manager)
	var shell: Control = preload("res://scenes/Main.tscn").instantiate()
	shell.set_script(ShellFixture)
	shell.chat_manager = manager
	add_child(shell)
	var dock: Control = shell._chat_dock
	var binding: Node = dock.binding
	var identity := dock.get_instance_id()
	await binding.switch_channel("trade")
	dock.input.text = "persistent trade draft"
	for index in range(1, 81):
		manager.message_received.emit("trade", {"id": index, "sender_id": 2,
			"created_at": "2026-11-15T12:34:00", "text": "Long message %d — wrapped history remains inside the fixed chat." % index})
	await _frames()
	var scroll: VScrollBar = dock.messages.get_v_scroll_bar()
	scroll.value = 120
	await _frames()
	var anchor := scroll.value
	var reads := manager.histories.size()
	var connects := manager.connects.size()
	var page: Control
	for dimensions in [Vector2i(1366, 768), Vector2i(1920, 1080)]:
		get_window().size = dimensions
		await _frames()
		var expected := Rect2(Vector2(dimensions.x - 372, dimensions.y - 252), Vector2(360, 240))
		for page_name in ["PlayerHub", "Hero", "Warehouse", "Auction", "Arena", "CombatReplay", "Settings", "Generate", "DeletedHeroes", "Medical"]:
			if is_instance_valid(page):
				shell._viewport.remove_child(page)
				page.queue_free()
			page = Control.new()
			page.name = page_name
			shell._viewport.add_child(page)
			page.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
			dock.release_page_focus()
			await _frames(2)
			_check(dock.get_instance_id() == identity and dock.get_global_rect().is_equal_approx(expected)
				and dock.is_visible_in_tree(), "%s %s: one view has invariant 360×240 geometry and margins" % [dimensions, page_name])
			_check(page.get_global_rect().end.x <= expected.position.x - 12.0,
				"%s %s: page space stops before the reserved rail" % [dimensions, page_name])
			_check(binding._channel == "trade" and dock.input.text == "persistent trade draft"
				and binding._entries.size() == 81, "page replacement retains channel, draft, and history")
		_check(manager.histories.size() == reads and manager.connects.size() == connects,
			"page replacement causes no history requests or socket selections")
		var result_text := "Long result summary with both combatant names and full details. ".repeat(20)
		shell._show_result_notice({"text": result_text, "system_metadata": {"outcome": "victory", "replay_available": true}})
		await _frames()
		var notice: Rect2 = shell._result_notice.get_global_rect()
		_check(is_equal_approx(notice.position.x, expected.position.x)
			and is_equal_approx(notice.position.y, 12.0) and is_equal_approx(notice.size.x, expected.size.x),
			"%s: result notice uses the same fixed right-rail width and top margin" % dimensions)
		var rail := Rect2(Vector2(expected.position.x, 12), Vector2(expected.size.x, dimensions.y - 276.0))
		_check(rail.encloses(notice) and shell._context_host.get_global_rect().position.y >= notice.end.y + 8.0 and not notice.intersects(expected)
			and not notice.intersects(page.get_global_rect()),
			"%s: result stays inside the rail and page context begins below it without covering chat or page controls" % dimensions)
		_check(notice.encloses(shell._result_notice_open.get_global_rect()),
			"%s: replay action fits inside the result notice" % dimensions)
		_check(shell._result_notice_label.max_lines_visible == 4
			and shell._result_notice_label.tooltip_text.ends_with(result_text),
			"%s: four-line summary retains the full result in its tooltip" % dimensions)
		_check(not shell._result_notice_label.text.is_empty() and shell._result_notice_label.size.y > 0.0
			and shell._result_notice_label.get_visible_line_count() >= 2,
			"%s: result title and message have real visible lines inside the rendered notice" % dimensions)
		shell._result_notice.hide()
	# Arena attaches its room tools once, then hides them outside a room. A
	# hidden context must give the rail back to the command briefing.
	var room_context := VBoxContainer.new()
	room_context.hide()
	shell.attach_page_context(room_context)
	await _frames()
	_check(shell._default_context.visible, "hidden page tools leave the command briefing visible")
	room_context.show()
	await _frames()
	_check(not shell._default_context.visible, "visible page tools replace the default briefing")
	room_context.hide()
	await _frames()
	_check(shell._default_context.visible, "hiding room tools restores the command briefing")
	shell.detach_page_context(room_context)
	await _frames()
	_check(shell._default_context.visible, "leaving the room keeps the command briefing available")
	_check(get_tree().get_nodes_in_group("global_chat_view").size() == 1
		and get_tree().get_nodes_in_group("global_chat_binding").size() == 1
		and manager.watchers == 1 and manager.message_received.get_connections().size() == 1,
		"exactly one live dock, binding, incoming subscription and inbox watch")
	# Set the reading anchor after the resize, then append while a page is replaced.
	scroll.value = 120
	await _frames()
	anchor = scroll.value
	var prior_unread := int(binding._reading_unread)
	manager.message_received.emit("trade", {"id": 201, "sender_id": 2, "text": "New message while reading earlier history"})
	await _frames()
	print("[GlobalChatShellTest] anchor=" + str(anchor) + " after=" + str(scroll.value) + " unread=" + str(prior_unread) + "→" + str(binding._reading_unread))
	_check(is_equal_approx(scroll.value, anchor) and binding._reading_unread == prior_unread + 1,
		"new message preserves a reading anchor and adds one unread indicator")
	var frozen_receipt: String = str(binding._entries.back().get("_client_received_time", ""))
	_check(not frozen_receipt.is_empty() and dock.messages.get_parsed_text().contains("~" + frozen_receipt.substr(0, 5)),
		"live messages without a server timestamp expose a marked, frozen receipt clock")
	var before_locale := dock.get_global_rect()
	for language in ["uk", "pl", "en"]:
		Words.set_locale(language)
		await _frames()
		_check(dock.get_global_rect().is_equal_approx(before_locale) and dock.input.text == "persistent trade draft",
			language + ": localization retains the fixed rectangle and draft")
	# Trimming the bounded cache must subtract the removed rendered paragraph height.
	for index in range(202, 320):
		manager.message_received.emit("trade", {"id": index, "sender_id": 2, "text": "Additional wrapped history %d, kept inside the same view." % index})
	await _frames()
	scroll.value = 340
	await _frames()
	var removed_line: int = dock.messages.get_character_line(binding._render_lengths[0])
	var removed_pixels: float = dock.messages.get_line_offset(removed_line) - dock.messages.get_line_offset(0)
	var before_trim := scroll.value
	manager.message_received.emit("trade", {"id": 500, "sender_id": 2, "text": "append past bounded cache"})
	await _frames()
	var retained_receipt := ""
	for entry: Dictionary in binding._entries:
		if int(entry.get("id", 0)) == 201:
			retained_receipt = str(entry.get("_client_received_time", ""))
	_check(retained_receipt == frozen_receipt, "bounded-history rerender preserves original receipt time")
	_check(is_equal_approx(scroll.value, maxf(0.0, before_trim - removed_pixels)) and binding._entries.size() == 200,
		"bounded history trimming preserves the same surviving reading line")
	binding.scroll_to_latest()
	await _frames()
	_check(binding._reading_unread == 0 and scroll.value + scroll.page >= scroll.max_value - 4,
		"explicit jump to latest clears reading unread")
	dock.send.pressed.emit()
	_check(manager.sends == [["persistent trade draft", 0]] and dock.input.text.is_empty(),
		"one persistent Send press produces one transport send")
	dock.input.text = "first account only"
	AppState.clear_tokens()
	await _frames()
	_check(not dock.visible and binding._entries.is_empty() and binding._drafts.is_empty()
		and dock.input.text.is_empty() and binding._reading_unread == 0,
		"logout clears account history, drafts and reading unread and hides dock")
	AppState.store_tokens("offline-second", "offline-second-refresh")
	NetworkManager._auth_state = "recovering"
	NetworkManager._refresh_retry_after = 2147483647
	AppState.set_user({"id": 2, "nickname": "Second offline fixture"})
	await _frames()
	_check(dock.visible and binding._channel == "general" and not dock.input.text.contains("first account")
		and not binding._drafts.has("trade:0"), "account switch starts a clean view on the same persistent instance")
	_check(dock.get_instance_id() == identity and manager.watchers == 1,
		"session boundary reuses the sole binding without another inbox watch")
	remove_child(shell)
	shell.queue_free()
	await _frames()
	_check(manager.watchers == 0 and manager.message_received.get_connections().is_empty(),
		"application teardown releases the sole transport subscription")
	manager.queue_free()
	await _test_room_while_away()
	UIManager.global_chat_dock = null
	UIManager.application_shell = null
	UIManager._viewport = null
	AppState.clear_tokens()
	print("[GlobalChatShellTest] checks=%d failures=%d" % [_checks, _failures.size()])
	get_tree().quit(0 if _failures.is_empty() else 1)


func _test_room_while_away() -> void:
	var manager := RoomTransport.new()
	add_child(manager)
	var shell: Control = preload("res://scenes/Main.tscn").instantiate()
	shell.set_script(ShellFixture)
	shell.chat_manager = manager
	add_child(shell)
	var dock: Control = shell._chat_dock
	await dock.select_room(42)
	_check(manager.active_channel() == "room" and manager.active_room_id() == 42
		and dock.binding._entries.size() == 1, "existing ChatManager owns persistent room selection and normalized history")
	var opens := manager.opened
	var reads := manager.requested.size()
	var identity := dock.get_instance_id()
	var page := Control.new()
	page.name = "WarehouseWhileRoomChatActive"
	shell._viewport.add_child(page)
	dock.detach_room_provider(page)
	await _frames()
	manager._handle_incoming(JSON.stringify({"event": "room_chat", "id": 1002, "room_id": 42,
		"sender_user_id": 7, "sender_name": "Mira", "text": "room message while away"}))
	manager._handle_incoming(JSON.stringify({"event": "room_chat", "id": 1003, "room_id": 999,
		"sender_user_id": 7, "text": "foreign room"}))
	_check(dock.binding._entries.size() == 2 and dock.messages.get_parsed_text().contains("room message while away")
		and not dock.messages.get_parsed_text().contains("foreign room"), "room receives while Arena is absent and rejects another room")
	manager.battle_result_received.emit({"id": 1002, "text": "durable victory remains visible", "system_metadata":
		{"kind": "battle_result", "event_id": "independent-sequence", "room_id": 42, "outcome": "victory"}})
	_check(dock.binding._entries.size() == 2 and not dock.messages.get_parsed_text().contains("durable victory remains visible"),
		"durable result uses its separate result surface and does not replace room chat")
	_check(dock.get_instance_id() == identity and manager.opened == opens and manager.requested.size() == reads,
		"page absence creates no extra room connection or history request")
	dock.input.text = "send while away"
	dock.send.pressed.emit()
	dock.send.pressed.emit()
	_check(manager.posted == [[42, "send while away"]] and dock.send.disabled,
		"persistent room Send is usable away from Arena and pending requests cannot duplicate")
	dock.input.text = "new typing while away"
	manager.release_post.emit({"ok": true, "id": 1004, "room_id": 42, "sender_user_id": AppState.user_id(), "text": "send while away"})
	await _frames()
	_check(dock.input.text == "new typing while away" and dock.binding._entries.size() == 3 and not dock.send.disabled,
		"room response displays once, re-enables Send and preserves newer typing")
	manager._handle_incoming(JSON.stringify({"event": "room_chat", "id": 1004, "room_id": 42,
		"sender_user_id": AppState.user_id(), "text": "send while away"}))
	_check(dock.binding._entries.size() == 3, "room HTTP response and WebSocket echo deduplicate across pages")
	dock.send.pressed.emit()
	manager.release_post.emit({"ok": false, "error": "fixture offline"})
	await _frames()
	_check(dock.input.text == "new typing while away" and not dock.send.disabled
		and dock.binding._status.text == preload("res://scripts/ui/components/ChatPresentationText.gd").text("send_failed"),
		"failed global room send restores retry and retains its draft")
	dock.send.pressed.emit()
	AppState.clear_tokens()
	await _frames()
	_check(dock.binding._entries.is_empty() and dock.input.text.is_empty() and not dock.visible,
		"logout clears a pending room view immediately")
	AppState.store_tokens("offline-same-account-session", "offline-same-account-refresh")
	NetworkManager._auth_state = "recovering"
	NetworkManager._refresh_retry_after = 2147483647
	AppState.set_user({"id": 2, "nickname": "Same account, new session"})
	await dock.select_room(42)
	dock.input.text = "new session draft"
	manager.release_post.emit({"ok": true, "id": 1005, "room_id": 42, "sender_user_id": 2, "text": "old account delivery"})
	await _frames()
	_check(dock.binding._entries.size() == 1 and dock.input.text == "new session draft"
		and not dock.messages.get_parsed_text().contains("old account delivery"),
		"late room response cannot enter a new session of the same account")
	remove_child(shell)
	shell.queue_free()
	manager.queue_free()
	await _frames()
