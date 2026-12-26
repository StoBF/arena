extends Node

const Binding = preload("res://scripts/ui/components/ChatPanelBinding.gd")
const RosterQuery = preload("res://scripts/ui/components/HeroRosterQuery.gd")

class FakeHeroes extends "res://autoload/HeroManager.gd":
	var pages: Array = []
	var offsets: Array = []
	var waiting: bool = false
	signal release

	func _request_page(offset: int) -> Dictionary:
		offsets.append(offset)
		if waiting:
			await release
		return pages.pop_front()

class FakeHistory extends "res://autoload/ChatManager.gd":
	func refresh_system_messages() -> void:
		pass # This transport fixture tests reconnect, not the separate durable-result poll.
	var requested_path: String = ""
	var opened: int = 0
	func _open_socket() -> void:
		opened += 1
	func _ensure_live_session() -> bool:
		_live_ticket = "fixture-ticket"
		return true
	func _request_history(path: String) -> Dictionary:
		requested_path = path
		if path.begins_with("/chat/live?"):
			return {"ok": true, "items": [{"id": 1}, {"id": 2}], "has_more": false}
		return {"ok": true, "items": [{"id": 2}, {"id": 1}]}

class FakeChat extends Node:
	signal message_received(channel: String, data: Dictionary)
	signal connection_changed(connected: bool)
	signal inbox_changed(items: Array, unread_count: int)
	var reads: Array = []
	var watchers: int = 0
	func watch_inbox() -> void:
		watchers += 1
	func unwatch_inbox() -> void:
		watchers -= 1
	func inbox_items() -> Array:
		return []
	func unread_count() -> int:
		return 0
	func mark_private_read(sender_id: int, through_delivery_id: int) -> void:
		reads.append([sender_id, through_delivery_id])
	signal release_general
	var connected: bool = true
	var accept_send: bool = false
	var delayed: bool = false
	var sent_to: int = 0
	var active: String = ""

	func connect_channel(channel: String) -> void:
		active = channel
	func disconnect_current() -> void:
		active = ""
	func is_connected_to_chat() -> bool:
		return connected
	func send_message(_text: String, recipient_id: int = 0) -> bool:
		sent_to = recipient_id
		return accept_send
	func load_history(channel: String, _recipient: int = 0) -> Array:
		if delayed and channel == "general":
			await release_general
		return [{"id": 1, "text": channel + " history", "sender_id": 2}]

class FakeInbox extends "res://autoload/ChatManager.gd":
	var responses: Array = []
	var requests: Array = []
	var read_requests: Array = []
	var read_ok: bool = true
	var delay_history: bool = false
	var delay_read: bool = false
	signal release_history
	signal release_read
	func _ensure_live_session() -> bool:
		_live_ticket = "fixture-ticket"
		return true
	func _request_history(path: String) -> Dictionary:
		requests.append(path)
		if delay_history:
			await release_history
		return responses.pop_front()
	func _post_read(payload: Dictionary) -> Dictionary:
		read_requests.append(payload.duplicate())
		if delay_read:
			await release_read
		return {"ok": read_ok}

var _checks: int = 0
var _failures: Array[String] = []

func _ready() -> void:
	_run.call_deferred()

func _check(condition: bool, description: String) -> void:
	_checks += 1
	if not condition:
		_failures.append(description)
		push_error("[HeroManagerChatTest] " + description)

func _run() -> void:
	ChatManager.set_process(false) # Dummy fixture tokens must never reach configured network endpoints.
	AppState.session_changed.disconnect(ChatManager._on_session_changed)
	AppState.set_user({"id": 1, "nickname": "Tester"})
	await _test_heroes()
	await _test_transport()
	await _test_chat_panel()
	await _test_inbox()
	_test_roster()
	AppState.clear_tokens()
	AppState.session_changed.connect(ChatManager._on_session_changed)
	await get_tree().process_frame
	print("[HeroManagerChatTest] checks=%d failures=%d" % [_checks, _failures.size()])
	get_tree().quit(0 if _failures.is_empty() else 1)

func _test_heroes() -> void:
	var manager := FakeHeroes.new()
	add_child(manager)
	var first_page: Array = []
	for id in range(1, 101):
		first_page.append({"id": id, "name": "Hero %d" % id})
	first_page[0]["stats"] = {"strength": 10}
	var last_hero: Dictionary = {"id": 102, "owner_id": 1}
	manager.pages = [{"ok": true, "total": 102, "items": first_page}, {"ok": true, "total": 102, "items": [{"id": 101}, last_hero]}]
	await manager.load_heroes()
	_check(manager.offsets == [0, 100], "hero pagination follows server offsets")
	_check(manager.get_heroes().size() == 102, "all heroes beyond first 100 are loaded")
	_check(manager.find_hero(102).get("id") == 102, "indexed lookup finds later pages")
	_check(manager.find_hero(1).get("owner_id") == 1 and manager.find_hero(101).get("owner_id") == 1, "private hero pages bind missing owners to the requesting account")
	_check(manager.find_hero(102).get("owner_id") == 1, "explicit matching hero owner is preserved")
	manager.find_hero(1)["stats"]["strength"] = 20
	_check(not first_page[0].has("owner_id") and first_page[0]["stats"]["strength"] == 10, "owner normalization and cached nested data do not mutate the network response")
	var ownership_errors: Array = []
	manager.hero_load_failed.connect(func(error: String) -> void: ownership_errors.append(error))
	var foreign_hero: Dictionary = {"id": 700, "owner_id": 2}
	manager.pages = [{"ok": true, "total": 2, "items": [{"id": 103}, foreign_hero]}]
	await manager.load_heroes()
	_check(manager.get_heroes().size() == 102 and manager.find_hero(103).is_empty() and manager.find_hero(700).is_empty(), "explicit foreign owner rejects the whole refresh and preserves the prior roster")
	_check(ownership_errors.size() == 1 and not manager._loading and foreign_hero["owner_id"] == 2, "foreign ownership is reported without relabeling the response")
	manager.pages = [{"ok": false, "error": "offline"}]
	await manager.load_heroes()
	_check(manager.get_heroes().size() == 102, "refresh failure preserves prior roster")
	manager.pages = [{"ok": true, "total": 2, "items": []}]
	await manager.load_heroes()
	_check(manager.get_heroes().size() == 102, "incomplete response does not replace roster")
	manager.pages = [{"ok": true, "total": 1, "items": [{"id": 500}]}]
	manager.waiting = true
	manager.load_heroes()
	var request_count: int = manager.offsets.size()
	manager.load_heroes()
	_check(manager.offsets.size() == request_count, "duplicate refresh is coalesced")
	AppState.set_user({"id": 2})
	_check(manager.get_heroes().is_empty() and manager.find_hero(102).is_empty(), "session change clears roster and index")
	manager.release.emit()
	_check(manager.get_heroes().is_empty() and not manager._loading, "old session response is discarded")
	manager.pages = [{"ok": true, "total": 1, "items": [{"id": 501}]}]
	manager.load_heroes()
	AppState.clear_tokens()
	AppState.set_user({"id": 2})
	manager.release.emit()
	_check(manager.get_heroes().is_empty() and manager.find_hero(501).is_empty() and not manager._loading, "old response stays discarded after logging back into the same account")
	manager.waiting = false
	manager.pages = [{"ok": true, "total": 1, "items": [{"id": 502}]}]
	await manager.load_heroes()
	_check(manager.find_hero(502).get("owner_id") == 2, "new session can load its own normalized roster after stale responses")
	manager._heroes = [{"id": 23.0, "name": "Fixture hero"}]
	_check(manager.find_hero(23).get("name") == "Fixture hero", "existing cache fixture assignments maintain integer lookup")
	manager.queue_free()
	AppState.set_user({"id": 1, "nickname": "Tester"})

func _test_transport() -> void:
	var manager := FakeHistory.new()
	add_child(manager)
	var history: Array = await manager.load_history("general")
	_check(history[0].id == 1 and history[1].id == 2, "history renders oldest first")
	_check(manager.requested_path.contains("/chat/live?session=fixture-ticket&channel=general"), "ordinary history uses owner-bound live session")
	await manager.load_archived_history("private", 7)
	_check(manager.requested_path.contains("/chat/private-history?user_id=1&other_id=7"), "private history uses participant endpoint")
	manager._active_channel = "private"
	var received: Array = []
	manager.message_received.connect(func(_channel: String, data: Dictionary) -> void: received.append(data))
	manager._send_pending = {"nonce": "fixture-nonce", "channel": "private", "to": 7, "text": "hello"}
	manager._handle_incoming(JSON.stringify({"type": "stored", "nonce": "fixture-nonce"}))
	_check(received.is_empty() and manager._send_pending.is_empty(), "stored acknowledgement does not duplicate an entry")
	manager._handle_incoming(JSON.stringify({"id": 300, "sender_id": 7, "recipient_id": 1, "text": "hello"}))
	manager._handle_incoming(JSON.stringify({"id": 300, "sender_id": 7, "recipient_id": 1, "text": "hello"}))
	_check(received.size() == 1 and received[0].sender_id == 7 and received[0].recipient_id == 1, "live private delivery is participant-scoped and deduplicated")
	manager._send_pending = {"nonce": "failed"}
	manager._handle_incoming(JSON.stringify({"type": "error"}))
	_check(manager._send_pending.is_empty(), "server error resolves the pending send")
	var expired_key: String = manager._local_echo_key({"sender_id": 1, "recipient_id": 7, "text": "expired"})
	manager._pending_local_echoes[expired_key] = [Time.get_ticks_msec() - manager.ECHO_TTL_MS - 1]
	manager._expire_local_echoes()
	_check(not manager._pending_local_echoes.has(expired_key), "unacknowledged echoes expire")
	AppState.store_tokens("test-only", "", true)
	var initial_opened: int = manager.opened
	manager._schedule_reconnect()
	_check(manager._retry_remaining == 1.0, "reconnect begins with a one-second delay")
	manager._schedule_reconnect()
	_check(manager._retry_remaining == 2.0, "reconnect backs off after repeated failure")
	manager._process(2.1)
	_check(manager.opened == initial_opened + 1, "reconnect timer opens the selected channel")
	manager._retry_attempt = 20
	manager._schedule_reconnect()
	_check(manager._retry_remaining < 0.0, "automatic reconnect stops after its bounded attempts")
	manager.disconnect_current()
	_check(manager._retry_remaining < 0 and manager.active_channel() == "", "disconnect cancels reconnect")
	manager._process(60.0)
	_check(manager.opened == initial_opened + 1, "disconnected scene cannot reopen its socket")
	AppState.store_tokens("", "", true)
	manager.queue_free()

func _test_chat_panel() -> void:
	var manager := FakeChat.new()
	add_child(manager)
	var panel := VBoxContainer.new()
	add_child(panel)
	var messages := RichTextLabel.new()
	messages.bbcode_enabled = true
	panel.add_child(messages)
	var input := LineEdit.new()
	panel.add_child(input)
	var send := Button.new()
	panel.add_child(send)
	var binding := Binding.new()
	panel.add_child(binding)
	var tabs: Array = []
	for _index in range(3):
		var tab := Button.new()
		panel.add_child(tab)
		tabs.append(tab)
	binding.configure(manager, messages, input, send, tabs)
	manager.inbox_changed.emit([{"sender_id": 7, "nickname": "Mira", "unread_count": 105}], 105)
	_check(tabs[2].text == Binding.Words.text("private_badge", {"count": "99+"}) and binding._inbox_picker.get_item_id(1) == 7, "unread badge is bounded and inbox keeps sender identity")
	await binding.switch_channel("general")
	input.text = "draft"
	_check(not binding.send_message() and input.text == "draft", "failed send retains draft")
	await binding.switch_channel("trade")
	input.text = "trade draft"
	await binding.switch_channel("general")
	_check(input.text == "draft", "switching channel restores its draft")
	manager.accept_send = true
	_check(binding.send_message() and input.text == "", "accepted send clears only sent draft")
	await binding.switch_channel("private")
	_check(not input.editable and send.disabled, "private tab without recipient cannot send")
	await binding.switch_channel("private", 7)
	input.text = "private draft"
	_check(binding.send_message() and manager.sent_to == 7, "private send includes chosen recipient")
	await binding.switch_channel("trade")
	await binding.switch_channel("private")
	_check(binding._recipient_id == 7, "private tab remembers its selected conversation")
	var count: int = binding._entries.size()
	manager.message_received.emit("private", {"sender_id": 8, "recipient_id": 1, "text": "another conversation"})
	_check(binding._entries.size() == count, "other private conversations do not mix")
	manager.message_received.emit("private", {"id": 99, "sender_id": 7, "recipient_id": 1, "text": "[b]literal[/b]"})
	_check(messages.get_parsed_text().contains("[b]literal[/b]"), "user BBCode is rendered literally")
	manager.message_received.emit("private", {"id": 99, "sender_id": 7, "recipient_id": 1, "text": "duplicate"})
	_check(binding._entries.size() == count + 1, "duplicate persisted message is ignored")
	var legacy: Dictionary = {"id": 0, "delivery_id": 42, "sender_id": 7, "recipient_id": 1, "text": "legacy pending"}
	binding.receive_message("private", legacy)
	binding.receive_message("private", legacy)
	_check(binding._entries.size() == count + 2, "legacy offline delivery also deduplicates by receipt ID")
	binding._acknowledge_displayed_private()
	_check(manager.reads == [[7, 42]], "read receipt follows the displayed incoming message")
	manager.delayed = true
	binding.switch_channel("general")
	manager.message_received.emit("general", {"id": 80, "text": "buffered"})
	await binding.switch_channel("trade")
	binding._acknowledge_displayed_private()
	_check(manager.reads.size() == 1, "inactive private dialog cannot be marked read")
	manager.release_general.emit()
	_check(messages.get_parsed_text().contains("trade history") and not messages.get_parsed_text().contains("general history") and not messages.get_parsed_text().contains("buffered"), "late history and buffered messages cannot pollute new channel")
	binding.switch_channel("general")
	manager.message_received.emit("general", {"id": 81, "text": "arrived during history"})
	manager.release_general.emit()
	_check(messages.get_parsed_text().contains("arrived during history"), "live message arriving during history is retained")
	for id in range(300, 550):
		binding.append_message({"id": id, "text": "bounded"})
	_check(binding._entries.size() == 200 and binding._seen_ids.size() == 200, "rendered messages and ID cache are bounded")
	remove_child(panel)
	_check(manager.active == "" and not manager.message_received.is_connected(binding.receive_message), "scene exit closes chat and detaches subscriptions synchronously")
	_check(manager.watchers == 0 and not manager.inbox_changed.is_connected(binding._on_inbox_changed), "scene exit detaches unread watcher")
	panel.queue_free()
	manager.queue_free()

func _test_inbox() -> void:
	var manager := FakeInbox.new()
	add_child(manager)
	manager.set_process(false)
	AppState.store_tokens("test-only", "", true)
	manager.responses = [
		{"ok": true, "items": [{"sender_id": 9}], "unread_count": 1},
		{"ok": true, "items": [{"sender_id": 7}], "total": 2, "unread_count": 3},
		{"ok": true, "items": [{"sender_id": 8}], "total": 2, "unread_count": 3},
	]
	await manager.refresh_inbox()
	_check(manager.requests[0].contains("/chat/live-inbox?session=fixture-ticket") and manager.unread_count() == 1, "default inbox uses only current live session")
	await manager.refresh_archived_inbox()
	_check(manager.inbox_items().size() == 2 and manager.unread_count() == 3, "inbox paginates and uses authoritative total unread count")
	_check(manager.requests[2].ends_with("offset=1"), "explicit archive pagination advances by actual page size")
	manager.responses = [{"ok": false}]
	await manager.refresh_archived_inbox()
	_check(manager.unread_count() == 3, "failed inbox refresh preserves known unread state")
	manager.read_ok = false
	await manager.mark_private_read(7, 3)
	_check(not manager._read_confirmed.has(7), "failed read request is not recorded as confirmed")
	manager.read_ok = true
	await manager.mark_private_read(7, 3)
	await manager.mark_private_read(7, 3)
	_check(manager.read_requests.size() == 2 and manager._read_confirmed[7] == 3, "read acknowledgement retries and then coalesces duplicates")
	manager.delay_read = true
	manager.mark_private_read(7, 5)
	manager.mark_private_read(7, 8)
	manager.delay_read = false
	manager.release_read.emit()
	_check(manager._read_confirmed[7] == 8 and manager.read_requests.size() == 4, "new receipts are not lost while an earlier read request is in flight")
	manager.responses = [{"ok": true, "items": [{"sender_id": 7, "last_delivery_id": 4}], "total": 1, "unread_count": 1}]
	await manager.refresh_archived_inbox()
	_check(not manager._read_confirmed.has(7), "late-committing receipt below prior cutoff invalidates local read cache")
	await manager.mark_private_read(7, 8)
	_check(manager.read_requests.size() == 5, "late-committing unread receipt can be acknowledged again")
	manager.delay_history = true
	manager.responses = [{"ok": true, "items": [{"sender_id": 99}], "total": 1, "unread_count": 9}]
	manager.refresh_archived_inbox()
	AppState.clear_tokens()
	manager.release_history.emit()
	_check(manager.inbox_items().is_empty() and manager.unread_count() == 0 and manager._read_confirmed.is_empty(), "logout clears unread/read state and rejects stale inbox responses")
	manager.queue_free()
	AppState.set_user({"id": 1, "nickname": "Tester"})

func _test_roster() -> void:
	var heroes: Array = [
		{"id": 2, "name": "Zed", "primary_role": "tank", "hero_generation_level": 4, "current_hp": 80, "available_for_gameplay": true},
		{"id": 1, "name": "Ada", "primary_role": "mage", "hero_generation_level": 2, "current_hp": 100, "available_for_gameplay": false},
	]
	_check(RosterQuery.select(heroes, "", false, 0)[0].id == 1, "name sorting")
	_check(RosterQuery.select(heroes, "", false, 1)[0].id == 2, "generation sorting")
	_check(RosterQuery.select(heroes, "", false, 2)[0].id == 1, "HP sorting")
	_check(RosterQuery.select(heroes, " TANK ", true, 0).size() == 1, "role search is trimmed and case insensitive")
	_check(RosterQuery.select(heroes, "Ada", true, 0).is_empty(), "availability filter")
	_check(RosterQuery.select(heroes, "1", false, 0)[0].id == 1, "ID search")
	_check(heroes[0].id == 2 and heroes.size() == 2, "sorting leaves canonical roster unchanged")
