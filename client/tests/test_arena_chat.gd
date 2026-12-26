extends Node

const ShellTests := preload("res://tests/test_global_chat_shell.gd")
const ChatTests = preload("res://tests/test_hero_manager_chat.gd")

class OfflineSponsor extends "res://scripts/ui/experience/SponsorPlacement.gd":
	func refresh() -> void: pass # This domain/layout gate never contacts a configured backend.

class ArenaFixture extends "res://scenes/arena/ArenaScene.gd":
	var chat: Node
	var delay_history: bool = false
	var delay_send: bool = false
	var sent: Array = []
	signal history_ready(room_id: int, response: Dictionary)
	signal send_ready(response: Dictionary)

	func _ready() -> void:
		theme = ThemeController.grid_theme
		_setup_chat(chat)
		_mode_selection_panel.hide()
		_room_view_panel.show()
		_setup_hero_card_previews()
		_setup_canonical_hero_selection_panel()
		_setup_room_layout()
		_setup_broadcast_identity() # Use the actual padded presentation, not theme defaults.
		for sponsor: Node in get_tree().get_nodes_in_group("sponsor_placements"):
			if is_ancestor_of(sponsor):
				sponsor.set_script(OfflineSponsor)

	func _request_room_chat_history(room_id: int) -> Dictionary:
		if delay_history:
			var reply: Array = await history_ready
			while reply[0] != room_id:
				reply = await history_ready
			return reply[1]
		return {"ok": true, "items": []}

	func _post_room_chat_message(room_id: int, text: String) -> Dictionary:
		sent.append({"room_id": room_id, "text": text})
		if delay_send:
			return await send_ready
		return {"ok": false, "error": "test offline"}

var _checks: int = 0
var _failures: Array[String] = []

func _ready() -> void:
	_run.call_deferred()

func _check(condition: bool, description: String) -> void:
	_checks += 1
	if not condition:
		_failures.append(description)
		push_error("[ArenaChatTest] " + description)

func _message(id: int, room_id: int, text: String) -> Dictionary:
	return {"ok": true, "id": id, "room_id": room_id, "sender_user_id": 7,
		"sender_name": "Mira", "text": text, "created_at": "2026-09-20T12:30:00"}

func _run() -> void:
	preload("res://scripts/arena/ArenaText.gd").set_locale("en")
	AppState.set_user({"id": 1, "nickname": "Tester"})
	var chat := ChatTests.FakeChat.new()
	add_child(chat)
	AppState.store_tokens("offline-arena-shell", "", true)
	NetworkManager._auth_state = "recovering" # Prevent every real protected request.
	var shell: Control = preload("res://scenes/Main.tscn").instantiate()
	shell.set_script(ShellTests.ShellFixture)
	shell.chat_manager = chat
	add_child(shell)
	var dock: Control = shell._chat_dock
	var arena: Control = load("res://scenes/arena/ArenaScene.tscn").instantiate()
	arena.set_script(ArenaFixture)
	arena.chat = chat
	shell._viewport.add_child(arena)
	var binding: Node = arena._chat_binding
	var hero: Dictionary = {"id": 1, "owner_id": 1, "name": "Astra", "primary_role": "VANGUARD", "current_hp": 144,
		"derived_stats": {"max_hp": 144, "accuracy": 48, "evasion": 55, "initiative": 62, "critical_chance": 21.6,
			"critical_resistance": 18.3, "armor_efficiency": 0.2393, "recovery_speed": 26.64, "trauma_resistance": 32.28, "attack_power": 8},
		"stats": {"health": 104, "stamina": 81, "defense": 16, "vision": 10, "speed": 7, "agility": 15, "luck": 6, "willpower": 3},
		"condition": "healthy", "hero_generation_level": 1, "available_for_gameplay": true}
	arena._selected_hero_id = "1"
	arena._render_heroes_in_list([hero], arena._hero_list)
	arena._set_card_hero(arena._player_card_hero_visual, hero, "a", true)
	arena._set_card_hero(arena._opponent_card_hero_visual, hero, "b", true)
	arena._hero_info_panel.render(hero)
	_check(arena._hero_info_panel._stat_cells.size() == 17 and arena._hero_info_panel._attack_cell.visible, "room geometry fixture uses all real primary/derived fields and supplied ATK")
	_check(not arena._player_card_hero_visual.install_action_animation_library, "Arena previews skip unused combat libraries")
	_check(chat.watchers == 1, "Arena watches the shared inbox")
	arena._switch_chat_channel("general")
	arena._chat_input.text = "general draft"
	arena._selected_room_id = 101
	arena._switch_chat_channel("room")
	_check(chat.active == "" and arena._room_tab_btn.button_pressed, "room chat disconnects global chat and selects its tab")
	arena._chat_input.text = "room 101 draft"
	arena._switch_chat_channel("general")
	_check(arena._chat_input.text == "general draft", "general draft survives a room visit")
	arena._switch_chat_channel("room")
	_check(arena._chat_input.text == "room 101 draft", "room draft is restored")
	arena._on_send_chat()
	_check(arena._chat_input.text == "room 101 draft", "failed room send retains draft")
	_check(not dock.send.disabled, "failed room send allows retry")
	binding._on_author_clicked(7)
	_check(arena._current_chat_channel == "private" and not arena._room_tab_btn.button_pressed, "author click updates Arena channel and tabs")
	_check(binding._recipient.visible and binding._recipient.text == "7", "Arena private chat has a recipient")
	arena._chat_input.text = "private draft"
	arena._on_send_chat()
	_check(chat.sent_to == 7 and arena._chat_input.text == "private draft", "private send targets recipient and retains failed draft")
	chat.accept_send = true
	arena._on_send_chat()
	_check(arena._chat_input.text == "", "accepted private send clears its draft")
	arena._switch_chat_channel("room")
	_check(arena._chat_input.text == "room 101 draft", "author navigation did not lose room draft")
	binding._on_inbox_changed([{"sender_id": 7, "nickname": "Mira", "unread_count": 105}], 105)
	_check(dock._tabs[2].text == "Private (99+)", "private unread badge is bounded")
	_check(chat.reads.is_empty(), "room view does not acknowledge private unread messages")

	arena.delay_history = true
	arena._switch_chat_channel("general")
	arena._switch_chat_channel("room")
	_check(dock.send.disabled, "sending waits for room history")
	arena._append_room_chat_message(_message(2, 101, "live second"), "ws")
	arena.history_ready.emit(101, {"ok": true, "items": [_message(1, 101, "first"), _message(2, 101, "live second")]})
	_check(binding._entries.size() == 2, "history and live room messages deduplicate")
	_check(binding._entries[0].text == "first" and binding._entries[1].text == "live second", "history renders before buffered live messages")
	arena._append_room_chat_message(_message(3, 999, "foreign room"), "ws")
	_check(binding._entries.size() == 2, "foreign room event is rejected")
	arena._append_room_chat_message(_message(3, 101, "[b]literal[/b]"), "ws")
	_check(arena._chat_messages.get_parsed_text().contains("[b]literal[/b]"), "room message markup remains literal")

	arena._switch_chat_channel("room")
	binding._on_author_clicked(7)
	arena.history_ready.emit(101, {"ok": true, "items": [_message(4, 101, "stale room")]})
	_check(not arena._chat_messages.get_parsed_text().contains("stale room"), "late room history cannot enter private chat")
	chat.delayed = true
	arena._switch_chat_channel("general")
	arena._switch_chat_channel("room")
	chat.release_general.emit()
	_check(binding._history_loading and binding._entries.is_empty(), "late global history cannot complete room history")
	chat.delayed = false
	arena._selected_room_id = 102
	arena._switch_chat_channel("room")
	arena.history_ready.emit(101, {"ok": false})
	_check(binding._history_loading, "old room error cannot finish another room's request")
	arena._append_room_chat_message(_message(5, 102, "buffered after error"), "ws")
	arena.history_ready.emit(102, {"ok": false})
	_check(not binding._history_loading and binding._entries.size() == 1, "history failure still releases buffered live messages")
	_check(binding._status.text == "Room history unavailable.", "history failure is visible")
	arena.delay_history = false
	arena._chat_input.text = "room 102 draft"
	arena._selected_room_id = 101
	arena._switch_chat_channel("room")
	_check(arena._chat_input.text == "room 101 draft", "drafts stay isolated between rooms")

	arena.delay_send = true
	arena._on_send_chat()
	var sends: int = arena.sent.size()
	arena._on_send_chat()
	_check(arena.sent.size() == sends and dock.send.disabled, "inflight room send cannot be duplicated")
	arena._chat_input.text = "new draft while sending"
	arena.send_ready.emit(_message(6, 101, "room 101 draft"))
	_check(arena._chat_input.text == "new draft while sending", "send completion does not erase newer typing")
	_check(binding._entries.size() == 1 and not dock.send.disabled, "send response appears and re-enables send")
	arena._append_room_chat_message(_message(6, 101, "room 101 draft"), "ws")
	_check(binding._entries.size() == 1, "send response and WebSocket echo deduplicate")
	arena._on_send_chat()
	binding._on_author_clicked(7)
	arena._chat_input.text = "private while sending"
	arena.send_ready.emit(_message(7, 101, "new draft while sending"))
	_check(arena._chat_input.text == "private while sending" and binding._entries.size() == 1, "late room send cannot clear or append into private chat")
	arena._switch_chat_channel("room")
	_check(arena._chat_input.text == "", "accepted background send clears only its saved room draft")

	for id in range(1, 251):
		arena._append_room_chat_message(_message(id, 101, "message %d" % id), "ws")
	_check(binding._entries.size() == 200 and binding._seen_ids.size() == 200, "room display and dedup cache are bounded")
	_check(binding._entries[0].id == 51, "bounded room history retains the newest messages")
	# Use the actual 1v1 card height and complete action row in the reserved page.
	for portrait: Control in [arena._player_portrait, arena._opponent_portrait]:
		portrait.custom_minimum_size = Vector2(170, 260)
	arena._ready_btn.custom_minimum_size.x = 230
	var close_view := Button.new()
	close_view.text = "До списку кімнат"
	arena._ready_btn.get_parent().add_child(close_view)
	await _check_layout(arena)
	for language in ["uk", "pl", "en"]:
		preload("res://scripts/arena/ArenaText.gd").set_locale(language)
		arena._localize_arena()
		_check(arena._room_right_panel.find_child("RoomInfoTitle", true, false).text == preload("res://scripts/arena/ArenaText.gd").text("arena_room"),
			language + ": reparented room context remains localized")
	arena._selected_room_id = 101
	arena._switch_chat_channel("room")
	arena._chat_input.text = "draft survives the actual Hub exit handler"
	var navigation_history: Array = binding._entries.duplicate(true)
	await arena._cleanup_arena_for_playerhub_exit()
	_check(binding._channel == "room" and binding._entries == navigation_history
		and arena._chat_input.text == "draft survives the actual Hub exit handler",
		"actual Arena Hub exit cleanup preserves global room channel, history and draft")
	arena._selected_room_id = 101

	arena._switch_chat_channel("room")
	arena._chat_input.text = "discard after leaving"
	arena._on_send_chat()
	arena._reset_room_flow_state()
	arena._selected_room_id = 102
	arena._switch_chat_channel("room")
	arena._chat_input.text = "new room after reset"
	arena.send_ready.emit(_message(300, 101, "discard after leaving"))
	_check(arena._chat_input.text == "new room after reset" and binding._entries.is_empty(), "late send after room reset is discarded")
	_check(not binding._drafts.has("room:101"), "room reset clears old room drafts")
	arena._reset_room_flow_state()
	_check(arena._chat_input.text == "" and dock.send.disabled, "leaving room clears input and disables send")
	arena.delay_history = true
	arena._selected_room_id = 103
	arena._switch_chat_channel("room")
	arena.get_parent().remove_child(arena)
	arena.history_ready.emit(103, {"ok": true, "items": [_message(1, 103, "after exit")]})
	_check(chat.watchers == 1 and is_instance_valid(dock.binding), "Arena exit preserves the shell binding and inbox watch")
	_check(binding._entries.is_empty(), "late history after scene exit is ignored")
	arena.queue_free()
	remove_child(shell)
	shell.queue_free()
	UIManager.global_chat_dock = null
	UIManager.application_shell = null
	UIManager._viewport = null
	chat.queue_free()
	AppState.clear_tokens()
	await get_tree().process_frame
	await get_tree().process_frame
	print("[ArenaChatTest] checks=%d failures=%d" % [_checks, _failures.size()])
	get_tree().quit(0 if _failures.is_empty() else 1)

func _check_layout(arena: Control) -> void:
	preload("res://scripts/arena/ArenaText.gd").set_locale("uk")
	arena._localize_arena()
	var dock: Control = UIManager.global_chat_dock
	for viewport_size in [Vector2i(1366, 768), Vector2i(1920, 1080)]:
		get_window().size = viewport_size
		for channel in ["room", "private"]:
			if channel == "private":
				arena._chat_binding._on_author_clicked(7)
			else:
				arena._switch_chat_channel(channel)
				arena._append_room_chat_message(_message(501, 101, "Ready for the next round?"), "ws")
			for _frame in range(8):
				await get_tree().process_frame
			var button: Button = dock._tabs[2]
			_check(button.get_global_rect().end.x <= viewport_size.x + 1, "Arena chat tabs fit %s %s" % [viewport_size, channel])
			_check(arena._chat_input.size.x >= 60 and arena._chat_messages.size.y >= 80, "Arena chat remains usable at %s %s" % [viewport_size, channel])
			_check(arena._chat_input.get_global_rect().end.y <= viewport_size.y + 1, "chat input fits window height at %s %s" % [viewport_size, channel])
			var page_rect: Rect2 = arena.get_global_rect()
			var layout: Control = arena.get_node("MainLayout")
			_check(layout.get_global_rect().position.x >= page_rect.position.x and layout.get_global_rect().end.x <= page_rect.end.x,
				"actual themed room layout has no horizontal clipping at %s %s" % [viewport_size, channel])
			_check(arena._settings_btn.get_global_rect().position.x >= page_rect.position.x,
				"essential Settings action stays inside the page at %s %s" % [viewport_size, channel])
			_check(arena._leave_room_btn.get_global_rect().end.y <= page_rect.end.y + 1, "room actions fit window height at %s %s" % [viewport_size, channel])
			_check(arena._room_view_panel.get_global_rect().end.x <= page_rect.end.x + 1
				and arena._ready_btn.get_global_rect().end.x <= page_rect.end.x + 1
				and arena._leave_room_btn.get_global_rect().end.x <= page_rect.end.x + 1,
				"room content and every action stop before the reserved rail at %s %s" % [viewport_size, channel])
			_check(arena._room_right_panel.get_global_rect().position.x >= dock.get_global_rect().position.x
				and arena._room_right_panel.get_global_rect().end.y <= dock.get_global_rect().position.y - 12.0,
				"room context occupies the shared rail above fixed chat at %s %s" % [viewport_size, channel])
			if OS.get_environment("ARENA_CHAT_CAPTURE_DIR") != "" and DisplayServer.get_name() != "headless":
				await RenderingServer.frame_post_draw
				var path: String = OS.get_environment("ARENA_CHAT_CAPTURE_DIR").path_join("arena-%s-%dx%d.png" % [channel, viewport_size.x, viewport_size.y])
				_check(get_viewport().get_texture().get_image().save_png(path) == OK, "Arena screenshot exported")
