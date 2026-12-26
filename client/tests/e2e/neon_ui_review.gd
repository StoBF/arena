extends Node
## Explicit owned-loopback UI acceptance. API/component actions; no OS input.
const EXPECTED_BATTLE := "984ba067-7211-5d2e-ad6b-b40699383e4c"
var _output := ""
var _config: Dictionary = {}
var _main: Control
var _dock_id := 0
var _checks: Array[Dictionary] = []
var _captures: Array[Dictionary] = []
var _started_us := 0
var _completed := false
var _setup_actions: Array[Dictionary] = []

func _ready() -> void:
	call_deferred("_run")

func _run() -> void:
	_started_us = Time.get_ticks_usec()
	_output = OS.get_environment("ARENA_NEON_OUTPUT")
	var credentials := OS.get_environment("ARENA_NEON_LOGIN")
	if OS.get_environment("ARENA_NEON_UI_REVIEW") != "true" or credentials.is_empty() or _output.is_empty() or ServerConfig.base_url() != "http://127.0.0.1:8778":
		push_error("Neon review requires explicit owned-loopback configuration")
		get_tree().quit(2)
		return
	_config = JSON.parse_string(FileAccess.get_file_as_string(credentials))
	ClientSettings.set_display_settings(Vector2i(int(_config.width), int(_config.height)), "windowed", false)
	preload("res://scripts/arena/ArenaText.gd").set_locale("uk")
	if not await _login(_config):
		_finish(3)
		return
	_check(AppState.user_id() == int(_config.expected_user_id), "Authenticated owned five-hero fixture account")
	_identity_contract()
	_main = preload("res://scenes/Main.tscn").instantiate()
	get_tree().root.add_child(_main)
	DisplayServer.window_set_title("GRID NeonReview %dx%d" % [int(_config.width), int(_config.height)])
	_dock_id = UIManager.global_chat_dock.get_instance_id()
	if not await _wait_page("PlayerHub"):
		_finish(6)
		return
	_check(HeroManager.get_heroes().size() == 5, "Existing account still has five active heroes")
	await _capture("01-command")
	if bool(_config.get("focused", false)):
		if not await _navigate("Arena"):
			_finish(6)
			return
		var arena_page: Node = UIManager._current_scene
		var context: Control = arena_page.get("_room_context")
		var briefing: Control = _main.get("_default_context")
		_check(is_instance_valid(context) and not context.is_visible_in_tree() and briefing.is_visible_in_tree(), "Hidden Arena context keeps the command briefing visible")
		_setup_actions.append({"action": "controlled_room_view_render_for_context_visibility_only", "room_id": 0, "no_room_commands": true})
		arena_page.call("_set_state", 2)
		await _settle(0.1)
		_check(not briefing.is_visible_in_tree(), "Visible page context replaces the briefing")
		arena_page.call("_set_state", 0)
		await _settle(0.1)
		_check(briefing.is_visible_in_tree(), "Hiding the page context immediately restores briefing")
		await _capture("arena-modes")
		await _technical_result_fixture(arena_page)
		await _capture("fixture-technical-cancelled")
		if not await _navigate("PlayerHub"):
			_finish(6)
			return
		_check(not is_instance_valid(_main.get("_page_context")) and briefing.is_visible_in_tree(), "Existing page exit detaches its context and keeps briefing visible")
		await _real_replay()
		_finish(0)
		return
	for route: String in ["Hero", "Generate", "Warehouse", "Auction", "Settings", "Medical", "DeletedHeroes"]:
		if not await _navigate(route):
			_finish(6)
			return
		if route == "Generate":
			_check((UIManager._current_scene.get("_generate_action_btn") as Button).disabled, "Five confirmed active heroes disable only a new generation intent")
			var generation: Node = UIManager._current_scene
			var pending_before: Dictionary = generation.get("_pending_generation").duplicate(true)
			generation.set("_pending_generation", {"boost_amount": 0})
			generation.call("_set_generating", false)
			_check(not (generation.get("_generate_action_btn") as Button).disabled and not (generation.get("_boost_display") as LineEdit).editable, "Controlled UI-only pending state keeps same-intent reconciliation available and boost locked; no request sent")
			generation.set("_pending_generation", pending_before)
			generation.call("_set_generating", false)
		if route == "Auction":
			var page: Node = UIManager._current_scene
			(page.get("_resources_tab_btn") as Button).pressed.emit()
			await _settle(0.5)
			_check((page.get("_empty_market_panel") as Control).is_visible_in_tree(), "Market presents a clear real empty resources tab")
		await _capture("page-" + route.to_lower())
	if not await _navigate("Arena"):
		_finish(6)
		return
	await _capture("arena-modes")
	var arena: Node = UIManager._current_scene
	(arena.get("_one_vs_one_btn") as Button).pressed.emit()
	await _settle(1.5)
	await _capture("arena-one-v-one")
	arena.call("_on_back_to_mode_pressed")
	await _settle(0.4)
	(arena.get("_five_vs_five_btn") as Button).pressed.emit()
	await _settle(1.5)
	await _capture("arena-five-v-five")
	await _technical_result_fixture(arena)
	await _capture("fixture-technical-cancelled")
	await _real_replay()
	_finish(0)

func _login(credentials: Dictionary) -> bool:
	var response: Dictionary = await NetworkManager.post_json("/auth/login", {"login": credentials.login, "password": credentials.password})
	if not response.get("ok", false):
		_check(false, "Owned-loopback API authentication")
		return false
	AppState.store_tokens(str(response.access_token), str(response.refresh_token))
	var me: Dictionary = await NetworkManager.get_json("/auth/me")
	AppState.consume_authenticated_me_response(me)
	return bool(me.get("ok", false))

func _identity_contract() -> void:
	var original := AppState.user_data().duplicate(true)
	var legacy := original.duplicate(true)
	legacy.nickname = null
	legacy.username = "LegacyPilot"
	legacy.email = "private@example.invalid"
	AppState.set_user(legacy)
	_check(AppState.display_name() == "LegacyPilot", "Legal null nickname falls back to username")
	legacy.username = " "
	AppState.set_user(legacy)
	_check(AppState.display_name() == "Pilot" and not AppState.display_name().contains("@"), "Missing public names never expose email or <null>")
	AppState.set_user(original)

func _navigate(route: String) -> bool:
	var deck: Node = _main.get("_command_deck")
	var buttons: Dictionary = deck.get("_buttons")
	if buttons.has(route):
		(buttons[route] as Button).pressed.emit()
	else:
		UIManager.navigate_to(route)
	return await _wait_page(route)

func _has_property(node: Object, key: String) -> bool:
	for property: Dictionary in node.get_property_list():
		if str(property.name) == key:
			return true
	return false

func _wait_page(route: String) -> bool:
	var start := Time.get_ticks_msec()
	while Time.get_ticks_msec() - start < 90000:
		if UIManager._current_scene_name == route and is_instance_valid(UIManager._current_scene):
			var page: Node = UIManager._current_scene
			var ready := Time.get_ticks_msec() - start >= 1400
			if route == "PlayerHub": ready = ready and HeroManager.get_heroes().size() >= 5 and not bool(HeroManager.get("_loading"))
			if route == "Hero": ready = ready and bool(page.get("_hero_data_ready")) and not bool(HeroManager.get("_loading")) and not (page.get("_current_hero") as Dictionary).is_empty()
			if route == "Medical": ready = ready and not (page.get("_refresh") as Button).disabled and (page.get("_state") as VBoxContainer).get_child_count() > 0
			if route == "Warehouse" and _has_property(page, "_equipment_state_known"): ready = ready and bool(page.get("_equipment_state_known"))
			if route == "Generate": ready = ready and not bool(page.get("_generation_initial_loading"))
			if route == "Auction": ready = ready and not bool(page.get("_market_refresh_pending"))
			if ready:
				await _settle(0.35)
				_check(true, route + " ready through existing application flow")
				return true
		await get_tree().create_timer(0.1).timeout
	_check(false, route + " did not reach its ready state; capture stopped instead of showing a false empty page")
	return false

func _settle(seconds: float) -> void:
	await get_tree().create_timer(seconds).timeout
	for frame in range(3): await get_tree().process_frame

func _technical_result_fixture(arena: Node) -> void:
	var status := {"contract": "execution_status_v1", "job_id": "ui-fixture-job", "battle_uuid": "ui-fixture-cancelled", "room_id": 999999, "state": "TECHNICAL_CANCELLED", "status_version": 1, "terminal": true, "replay_available": false, "result_available": true, "error_code": "UI_FIXTURE_ONLY", "winner_team": null}
	var checked: Dictionary = arena.get("_execution_status").accept(status, 999999)
	_check(checked.get("ok", false), "Clearly labelled technical-cancel UI fixture uses the real validated status contract")
	var payload := {"battle_uuid": "ui-fixture-cancelled", "room_id": 999999, "viewer_team": "a", "viewer_outcome": "technical_cancelled", "winner_team": null, "rewards": {}}
	arena.set("_last_result_payload", payload)
	(arena.get("_result_title") as Label).text = preload("res://scripts/arena/ArenaText.gd").text("arena_result_interrupted")
	arena.call("_render_result_details", payload, [])
	arena.call("_set_open_replay_button_state", false, "UI fixture: no recorded battle")
	arena.call("_ensure_result_return_button")
	arena.call("_set_state", 4)
	var label := Label.new()
	label.name = "ExplicitUiFixtureLabel"
	label.text = "UI FIXTURE / TECHNICAL CANCELLATION - no player data changed"
	label.add_theme_font_size_override("font_size", 13)
	label.add_theme_color_override("font_color", Palette.ORANGE)
	label.position = Vector2(24, 8)
	arena.add_child(label)
	await _settle(0.5)
	_check((arena.get("_result_summary") as Label).is_visible_in_tree(), "Technical cancellation provides a visible player explanation")
	_check(not (arena.get("_open_replay_btn") as Button).is_visible_in_tree(), "Unavailable fixture replay action is hidden")

func _real_replay() -> void:
	AppState.clear_tokens()
	if not await _login(_config.replay): return
	UIManager.navigate_to("PlayerHub")
	await _settle(1.5)
	var result: Dictionary = {}
	var deadline := Time.get_ticks_msec() + 30000
	while Time.get_ticks_msec() < deadline and result.is_empty():
		await ChatManager.refresh_system_messages()
		for message: Dictionary in ChatManager.result_messages():
			if int(message.get("system_metadata", {}).get("room_id", 0)) == 1:
				result = message
				break
		if result.is_empty(): await _settle(0.2)
	_check(not result.is_empty(), "Existing real durable result is available to its participant")
	if result.is_empty(): return
	await ChatManager.open_result_replay(result.system_metadata)
	if not await _wait_page("CombatReplay"): return
	var page: Node = UIManager._current_scene
	if UIManager._current_scene_name != "CombatReplay": return
	var controller: Node = page.get("_controller")
	var package: Dictionary = controller.get("_replay_package")
	_check(str(package.get("manifest", {}).get("battle_uuid", "")) == EXPECTED_BATTLE, "Recorded replay identity matches the existing authorized battle")
	var events: Array = controller.get("_events")
	_check(events.size() == 1068, "Real persisted replay loads its existing 1068 events")
	_dismiss_prior_lab_notice(1)
	await _capture("replay-ready")
	controller.call("play")
	var started := Time.get_ticks_msec()
	var duration := 90000 if bool(_config.get("full_replay", false)) else 8000
	while bool(controller.get("_is_playing")) and Time.get_ticks_msec() - started < duration:
		await get_tree().process_frame
	controller.call("pause")
	await _capture("replay-played")
	if bool(_config.get("full_replay", false)):
		_check(int(controller.get("_applied_event_count")) == events.size(), "Full existing replay applies every event to terminal state")
		_check(int(controller.get("_current_tick")) == 425, "Full existing replay reaches tick425")
	page.call("_on_exit_replay_pressed")
	await _settle(1.0)
	_check(UIManager._current_scene_name == "PlayerHub", "Replay exits through its existing player action")
	_check(UIManager.global_chat_dock.get_instance_id() == _dock_id, "One persistent chat survives every route and account switch")

func _dismiss_prior_lab_notice(current_room: int) -> void:
	var notice: Control = _main.get("_result_notice")
	var metadata: Dictionary = _main.get("_notice_metadata")
	if not notice.is_visible_in_tree() or int(metadata.get("room_id", 0)) == current_room:
		return
	for node: Node in notice.find_children("*", "Button", true, false):
		var button := node as Button
		if button.text.length() == 1:
			_setup_actions.append({"action": "dismissed_unrelated_prior_owned_lab_result_via_existing_close_button", "prior_room_id": metadata.get("room_id"), "current_replay_room_id": current_room})
			button.pressed.emit()
			return

func _capture(tag: String) -> void:
	await _settle(0.2)
	await RenderingServer.frame_post_draw
	var page: Control = UIManager._current_scene as Control
	var content: Control = _main.get_node("Viewport")
	var dock: Control = UIManager.global_chat_dock
	var deck: Control = _main.get("_command_deck")
	var expected_size := Vector2(int(_config.width) - 384, int(_config.height) - 120)
	_check(DisplayServer.window_get_size() == Vector2i(int(_config.width), int(_config.height)), tag + ": native size unchanged")
	_check(content.position == Vector2(0, 120) and content.size == expected_size, tag + ": header and rail reserve the intended content")
	_check(dock.size == Vector2(360, 240) and dock.get_global_rect().end == Vector2(int(_config.width) - 12, int(_config.height) - 12), tag + ": fixed chat dimensions and margins")
	_check(deck.get_global_rect().end.y <= 120 and deck.is_visible_in_tree(), tag + ": one command header fits above content")
	var nav_buttons: Dictionary = deck.get("_buttons")
	for route: String in nav_buttons:
		_check((nav_buttons[route] as Button).size.y >= 44, tag + ": large navigation target " + route)
	var legacy: Array = []
	var overflow: Array = []
	var small_actions: Array = []
	for node: Node in page.find_children("*", "Control", true, false):
		var control := node as Control
		if not control.is_visible_in_tree() or control.get_window() != get_tree().root: continue
		if control.name == "ExperienceHeader" or (control.name == "TopBar" and control.get_parent().name in ["MainLayout", "MainVBox"]): legacy.append(str(page.get_path_to(control)))
		var ancestor: Node = control.get_parent()
		var clipped := false
		while ancestor != null and ancestor != page:
			if ancestor is ScrollContainer: clipped = true
			ancestor = ancestor.get_parent()
		if not clipped and not page.get_global_rect().grow(1).encloses(control.get_global_rect()):
			overflow.append({"path": str(page.get_path_to(control)), "rect": str(control.get_global_rect()), "minimum": str(control.get_combined_minimum_size())})
		if control is Button and control.size.y < 43.5 and control.text.length() > 3 and not control.theme_type_variation.begins_with("Compact"):
			small_actions.append({"path": str(page.get_path_to(control)), "height": control.size.y, "text": control.text})
	_check(legacy.is_empty(), tag + ": duplicate legacy navigation is hidden")
	_check(overflow.is_empty(), tag + ": visible page controls fit reserved bounds")
	var image := get_viewport().get_texture().get_image()
	var png := tag + ".png"
	var error := image.save_png(_output.path_join(png))
	_check(error == OK, tag + ": original engine PNG captured")
	_captures.append({"tag": tag, "png": png, "route": UIManager._current_scene_name, "monotonic_us": Time.get_ticks_usec(), "draw_frame": Engine.get_frames_drawn(), "page_rect": str(page.get_global_rect()), "content_rect": str(content.get_global_rect()), "chat_rect": str(dock.get_global_rect()), "header_rect": str(deck.get_global_rect()), "legacy_visible": legacy, "overflow": overflow, "small_actions_for_review": small_actions, "fixture": tag.begins_with("fixture-")})
	if UIManager._current_scene_name == "CombatReplay":
		var replay_controller: Node = page.get("_controller")
		_captures[-1]["replay"] = {"tick": replay_controller.get("_current_tick"), "time_ms": replay_controller.get("_playback_time_ms"), "applied_events": replay_controller.get("_applied_event_count"), "total_events": (replay_controller.get("_events") as Array).size(), "speed": replay_controller.get("_replay_speed"), "playing": replay_controller.get("_is_playing")}
	_write()
	print("[NeonUiReview] CAPTURE " + tag + " overflow=" + str(overflow.size()) + " legacy=" + str(legacy.size()) + " small_actions=" + str(small_actions.size()))

func _check(passed: bool, detail: String) -> void:
	_checks.append({"passed": passed, "detail": detail})
	if not passed: push_warning("[NeonUiReview] CHECK false " + detail)

func _write() -> void:
	var file := FileAccess.open(_output.path_join("review.json"), FileAccess.WRITE)
	file.store_string(JSON.stringify({"launch": "explicit owned-loopback review; API/component actions, engine PNGs; not OS input or video", "rendering_method": RenderingServer.get_current_rendering_method(), "rendering_driver": RenderingServer.get_current_rendering_driver_name(), "resolution": [int(_config.width), int(_config.height)], "complete": _completed, "setup_actions": _setup_actions, "failures": _checks.filter(func(row: Dictionary) -> bool: return not row.passed).size(), "checks": _checks, "captures": _captures, "elapsed_us": Time.get_ticks_usec() - _started_us}, "\t"))

func _finish(code: int) -> void:
	_completed = true
	_write()
	var failures := _checks.filter(func(row: Dictionary) -> bool: return not row.passed).size()
	print("[NeonUiReview] COMPLETE checks=%d failures=%d" % [_checks.size(), failures])
	get_tree().quit(code if code != 0 else (1 if failures > 0 else 0))
