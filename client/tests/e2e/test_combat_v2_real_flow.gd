extends Node

const ArenaScenePacked := preload("res://scenes/arena/ArenaScene.tscn")
const CombatReplayLaunchResolverScript := preload("res://scripts/combat_replay/CombatReplayLaunchResolver.gd")
const CombatReplayLoaderScript := preload("res://scripts/combat_replay/CombatReplayLoader.gd")
const CombatEventApplierScript := preload("res://scripts/combat_replay/CombatEventApplier.gd")

class FakeVisual:
	extends Node

	var combatant_id: String = ""
	var sink: Array = []

	func _init(owner_id: String = "", output: Array = []) -> void:
		combatant_id = owner_id
		sink = output

	func play_timed_action(logical_action: String, timing: Dictionary = {}) -> void:
		sink.append({
			"combatant_id": combatant_id,
			"action": logical_action,
			"timing": timing,
		})

	func play_logical_action(logical_action: String) -> void:
		sink.append({
			"combatant_id": combatant_id,
			"action": logical_action,
			"timing": {},
		})


var _exit_code: int = 0
var _suffix: String = ""
var _password: String = "E2E-pass-2026"
var _viewport: Control = null
var _fake_visuals: Array[Node] = []
var _played_actions: Array = []


func _ready() -> void:
	call_deferred("_run")


func _run() -> void:
	_configure_server()
	_suffix = "%d" % Time.get_ticks_usec()

	var status: Dictionary = await NetworkManager.check_server_status(true)
	if not _require(bool(status.get("ok", false)), "server status check failed status=%s error=%s" % [
		str(status.get("_status_code", "")),
		str(status.get("error", "")),
	]):
		await _finish()
		return
	print("[CombatV2E2E] server status ok base_url=%s" % ServerConfig.base_url())

	var account_a: Dictionary = await _register_login_and_prepare_hero("a")
	if _exit_code != 0:
		await _finish()
		return
	var account_b: Dictionary = await _register_login_and_prepare_hero("b")
	if _exit_code != 0:
		await _finish()
		return

	_set_session(account_a)
	HeroManager.set("_heroes", account_a.get("heroes", []))
	HeroManager.set("_loading", false)
	_viewport = Control.new()
	_viewport.name = "CombatV2E2EViewport"
	_viewport.size = Vector2(1440.0, 900.0)
	get_tree().root.add_child(_viewport)
	UIManager.set_viewport(_viewport)

	var arena: Control = ArenaScenePacked.instantiate() as Control
	_viewport.add_child(arena)
	await _frames(8)
	print("[CombatV2E2E] arena ui opened scene=%s state=%s" % [
		arena.name,
		arena.call("_state_name", int(arena.get("_current_state"))),
	])
	arena.call("_on_mode_1v1_selected")
	await _frames(4)

	var created_ok: Variant = await arena.call("_on_create_room_pressed")
	created_ok = created_ok
	await _frames(8)
	var room_id: int = int(arena.get("_selected_room_id"))
	if not _require(room_id > 0, "arena create room did not set selected room id"):
		await _finish()
		return
	print("[CombatV2E2E] room created via ArenaScene room_id=%d" % room_id)
	_stop_arena_background_polling(arena)

	_set_session(account_b)
	HeroManager.set("_heroes", account_b.get("heroes", []))
	HeroManager.set("_loading", false)
	var hero_b: Dictionary = account_b.get("hero", {}) as Dictionary
	var hero_b_id: int = int(hero_b.get("id", 0))
	if not await _join_submit_ready_b(room_id, hero_b_id):
		await _finish()
		return

	_set_session(account_a)
	HeroManager.set("_heroes", account_a.get("heroes", []))
	HeroManager.set("_loading", false)
	arena.set_process(true)
	var refresh_result: Variant = await arena.call("_refresh_room_data")
	refresh_result = refresh_result
	await _frames(4)
	var hero_a: Dictionary = account_a.get("hero", {}) as Dictionary
	var hero_a_id: int = int(hero_a.get("id", 0))
	var lookup_hero: Dictionary = arena.call("_find_available_hero_by_id", str(hero_a_id)) as Dictionary
	if not _require(not lookup_hero.is_empty(), "visible hero lookup failed for string hero_id=%s" % str(hero_a_id)):
		await _finish()
		return
	arena.call("_select_hero_for_room", lookup_hero, str(hero_a_id), "e2e_visible_heroes")
	await _frames(8)
	if not _require(_array_has_int(arena.call("_selected_room_hero_ids") as Array, hero_a_id), "ArenaScene did not retain selected visible hero_id=%d" % hero_a_id):
		await _finish()
		return
	if not await _wait_until(func() -> bool:
		return not bool(arena.get("_hero_submit_in_progress")) and _array_has_int(_viewer_team_hero_ids(arena), hero_a_id)
	, 10.0, "A roster submission"):
		await _finish()
		return
	print("[CombatV2E2E] heroes submitted room_id=%d team_a_hero=%d team_b_hero=%d" % [
		room_id,
		hero_a_id,
		hero_b_id,
	])

	var ready_result: Variant = await arena.call("_on_ready_pressed")
	ready_result = ready_result
	await _frames(4)
	if not _require(bool(arena.get("_is_ready")), "ArenaScene did not mark team A ready"):
		await _finish()
		return
	print("[CombatV2E2E] team A ready acknowledged room_id=%d" % room_id)

	if not await _wait_for_completed_room(arena, room_id):
		await _finish()
		return
	if not await _wait_for_result_screen(arena, room_id):
		await _finish()
		return

	var result_payload: Dictionary = arena.get("_last_result_payload") as Dictionary
	var battle_uuid: String = await _validate_result_and_replay_availability(arena, room_id, result_payload)
	if _exit_code != 0:
		await _finish()
		return

	var launch_payload: Dictionary = await _resolve_replay_payload(room_id, result_payload, arena.call("_build_replay_launch_payload") as Dictionary)
	if _exit_code != 0:
		await _finish()
		return
	var replay_package: Dictionary = _load_replay_package_from_launch(launch_payload)
	if _exit_code != 0:
		await _finish()
		return
	await _validate_replay_events_and_animation_resolution(replay_package)
	if _exit_code != 0:
		await _finish()
		return

	if not await _open_play_replay_and_return_to_hub(arena, room_id, battle_uuid):
		await _finish()
		return
	if not await _reenter_arena_without_stale_state():
		await _finish()
		return

	print("[CombatV2E2E] PASS room_id=%d battle_uuid=%s winner_team=%s" % [
		room_id,
		battle_uuid,
		str(result_payload.get("winner_team", "")),
	])
	await _finish()


func _configure_server() -> void:
	var host: String = OS.get_environment("ARENA_E2E_HOST").strip_edges()
	if host == "":
		host = "127.0.0.1"
	var port_text: String = OS.get_environment("ARENA_E2E_PORT").strip_edges()
	var port: int = int(port_text) if port_text.is_valid_int() else 18081
	ServerConfig.set("_ip", host)
	ServerConfig.set("_http_port", port)
	ServerConfig.set("_ws_port", port)
	ServerConfig.set("_use_https", false)
	ServerConfig.set("_status_endpoint", ApiRoutes.SERVER_STATUS)
	ServerConfig.set("_loaded", true)
	ServerConfig.set("_config_loaded_from_file", false)
	print("[CombatV2E2E] configured server base_url=%s ws_base_url=%s" % [
		ServerConfig.base_url(),
		ServerConfig.ws_base_url(),
	])


func _register_login_and_prepare_hero(tag: String) -> Dictionary:
	var username: String = "e2e%s%s" % [tag, _suffix.right(14)]
	var body: Dictionary = {
		"email": "%s@arenatest.com" % username,
		"nickname": username,
		"password": _password,
	}
	var register_res: Dictionary = await NetworkManager.post_json(ApiRoutes.AUTH_REGISTER, body)
	if not _require(bool(register_res.get("ok", false)), "register %s failed status=%s error=%s" % [
		tag,
		str(register_res.get("_status_code", "")),
		str(register_res.get("error", "")),
	]):
		return {}
	var login_res: Dictionary = await NetworkManager.post_json(ApiRoutes.AUTH_LOGIN, {
		"login": "%s@arenatest.com" % username,
		"password": _password,
	})
	if not _require(bool(login_res.get("ok", false)), "login %s failed status=%s error=%s" % [
		tag,
		str(login_res.get("_status_code", "")),
		str(login_res.get("error", "")),
	]):
		return {}
	AppState.store_tokens(str(login_res.get("access_token", "")), str(login_res.get("refresh_token", "")))
	var me_res: Dictionary = await NetworkManager.get_json(ApiRoutes.AUTH_ME)
	if not _require(bool(me_res.get("ok", false)), "auth/me %s failed status=%s error=%s" % [
		tag,
		str(me_res.get("_status_code", "")),
		str(me_res.get("error", "")),
	]):
		return {}
	var profile: Dictionary = AppState.consume_authenticated_me_response(me_res)
	var heroes: Array = await _load_player_heroes(tag)
	if heroes.is_empty():
		var generated: Dictionary = await NetworkManager.post_json(ApiRoutes.HERO_GENERATE, {
			"locale": "en",
			"seed": "combat-v2-e2e-%s-%s" % [tag, _suffix],
			"boost_amount": 0,
		})
		if not _require(bool(generated.get("ok", false)), "hero generate %s failed status=%s error=%s" % [
			tag,
			str(generated.get("_status_code", "")),
			str(generated.get("error", "")),
		]):
			return {}
		heroes = await _load_player_heroes(tag)
	var hero: Dictionary = _first_available_hero(heroes)
	if not _require(not hero.is_empty(), "no available visible hero for user %s" % tag):
		return {}
	var account: Dictionary = {
		"nickname": username,
		"access_token": str(login_res.get("access_token", "")),
		"refresh_token": str(login_res.get("refresh_token", "")),
		"profile": profile,
		"heroes": heroes,
		"hero": hero,
	}
	print("[CombatV2E2E] login ok tag=%s user_id=%d nickname=%s" % [
		tag,
		int(profile.get("id", 0)),
		username,
	])
	print("[CombatV2E2E] player heroes loaded tag=%s count=%d selected_hero_id=%d" % [
		tag,
		heroes.size(),
		int(hero.get("id", 0)),
	])
	return account


func _set_session(account: Dictionary) -> void:
	AppState.store_tokens(str(account.get("access_token", "")), str(account.get("refresh_token", "")))
	AppState.set_user(account.get("profile", {}) as Dictionary)


func _load_player_heroes(tag: String) -> Array:
	var res: Dictionary = await NetworkManager.get_json(ApiRoutes.HEROES + "?limit=100&offset=0")
	if not _require(bool(res.get("ok", false)), "load heroes %s failed status=%s error=%s" % [
		tag,
		str(res.get("_status_code", "")),
		str(res.get("error", "")),
	]):
		return []
	var items: Array = _as_array(res.get("items", []))
	HeroManager.set("_heroes", items)
	HeroManager.set("_loading", false)
	return items


func _first_available_hero(heroes: Array) -> Dictionary:
	for raw_hero: Variant in heroes:
		if not (raw_hero is Dictionary):
			continue
		var hero: Dictionary = raw_hero as Dictionary
		if int(hero.get("id", hero.get("hero_id", 0))) <= 0:
			continue
		var status: String = str(hero.get("status", "")).strip_edges().to_lower()
		var available: bool = _coerce_bool(hero.get("available_for_gameplay", hero.get("available", true)))
		var is_dead: bool = bool(hero.get("is_dead", false)) or status == "dead" or int(hero.get("current_hp", 1)) <= 0
		if available and not is_dead:
			return hero
	return {}


func _join_submit_ready_b(room_id: int, hero_id: int) -> bool:
	var join_res: Dictionary = await NetworkManager.post_json(ApiRoutes.BATTLE_ROOM_JOIN % room_id, {})
	if not _require(bool(join_res.get("ok", false)), "B join failed room_id=%d status=%s error=%s" % [
		room_id,
		str(join_res.get("_status_code", "")),
		str(join_res.get("error", "")),
	]):
		return false
	var hero_res: Dictionary = await NetworkManager.post_json(ApiRoutes.BATTLE_ROOM_HEROES % room_id, {"hero_ids": [hero_id]})
	if not _require(bool(hero_res.get("ok", false)), "B hero submit failed room_id=%d hero_id=%d status=%s error=%s" % [
		room_id,
		hero_id,
		str(hero_res.get("_status_code", "")),
		str(hero_res.get("error", "")),
	]):
		return false
	var ready_res: Dictionary = await NetworkManager.post_json(ApiRoutes.BATTLE_ROOM_READY % room_id, {})
	if not _require(bool(ready_res.get("ok", false)), "B ready failed room_id=%d status=%s error=%s" % [
		room_id,
		str(ready_res.get("_status_code", "")),
		str(ready_res.get("error", "")),
	]):
		return false
	print("[CombatV2E2E] B joined/submitted/readied via Godot NetworkManager room_id=%d hero_id=%d" % [room_id, hero_id])
	return true


func _wait_for_completed_room(arena: Control, room_id: int) -> bool:
	var completed: bool = false
	var started: int = Time.get_ticks_msec()
	while Time.get_ticks_msec() - started < 120000:
		var room_res: Dictionary = await NetworkManager.get_json(ApiRoutes.BATTLE_ROOM_BY_ID % room_id)
		if bool(room_res.get("ok", false)):
			var raw_room: Variant = room_res.get("room", {})
			var room: Dictionary = {}
			if raw_room is Dictionary and not (raw_room as Dictionary).is_empty():
				room = raw_room as Dictionary
			else:
				room = room_res
			arena.call("_apply_room_snapshot", room, "e2e_poll")
			var status: String = str(room.get("status", "")).to_lower()
			print("[CombatV2E2E] poll room_id=%d status=%s" % [room_id, status])
			if status == "completed":
				completed = true
				break
		await get_tree().create_timer(0.5).timeout
	if not _require(completed, "room did not complete within E2E timeout room_id=%d" % room_id):
		return false
	print("[CombatV2E2E] room completed room_id=%d" % room_id)
	return true


func _wait_for_result_screen(arena: Control, room_id: int) -> bool:
	if not await _wait_until(func() -> bool:
		return bool(arena.get("_result_loaded")) and str(arena.call("_state_name", int(arena.get("_current_state")))) == "RESULT_SCREEN"
	, 12.0, "result screen"):
		return false
	var result_payload: Dictionary = arena.get("_last_result_payload") as Dictionary
	return _require(int(result_payload.get("room_id", 0)) == room_id, "result payload room mismatch expected=%d actual=%s" % [
		room_id,
		str(result_payload.get("room_id", "")),
	])


func _validate_result_and_replay_availability(arena: Control, room_id: int, result_payload: Dictionary) -> String:
	if not _require(str(result_payload.get("room_status", "")).to_lower() == "completed", "authoritative result room_status is not completed: %s" % str(result_payload.get("room_status", ""))):
		return ""
	var details_text: String = _label_text(arena, "ResultDetails")
	var title_text: String = _label_text(arena, "ResultTitle")
	if not _require(title_text in ["VICTORY!", "DEFEAT", "DRAW"], "result title not rendered from server outcome: %s" % title_text):
		return ""
	if not _require(details_text.contains("Winner team: %s" % str(result_payload.get("winner_team", "")).to_lower()), "result details missing authoritative winner"):
		return ""
	if not await _wait_until(func() -> bool:
		return bool(arena.get("_replay_launch_available")) and _label_text(arena, "ResultDetails").contains(preload("res://scripts/ui/experience/ExperienceText.gd").text("result_final_state") + ":")
	, 15.0, "replay availability and final state details"):
		return ""
	details_text = _label_text(arena, "ResultDetails")
	if not _require(details_text.contains("HP ") and (details_text.contains(" · " + preload("res://scripts/ui/experience/ExperienceText.gd").text("result_defeated")) or details_text.contains(" · " + preload("res://scripts/ui/experience/ExperienceText.gd").text("result_alive"))), "result final state missing death/HP summary"):
		return ""

	var manifest_res: Dictionary = await NetworkManager.get_json(ApiRoutes.BATTLE_ROOM_REPLAY_MANIFEST % room_id)
	if not _require(bool(manifest_res.get("ok", false)), "replay manifest fetch failed room_id=%d status=%s error=%s" % [
		room_id,
		str(manifest_res.get("_status_code", "")),
		str(manifest_res.get("error", "")),
	]):
		return ""
	var battle_uuid: String = str(manifest_res.get("battle_uuid", "")).strip_edges()
	if not _require(battle_uuid != "", "manifest response missing battle_uuid"):
		return ""
	print("[CombatV2E2E] result screen ok room_id=%d title=%s winner_team=%s" % [
		room_id,
		title_text,
		str(result_payload.get("winner_team", "")),
	])
	print("[CombatV2E2E] replay manifest ok room_id=%d battle_uuid=%s source=backend.replay_endpoints" % [
		room_id,
		battle_uuid,
	])
	return battle_uuid


func _resolve_replay_payload(room_id: int, result_payload: Dictionary, fallback_payload: Dictionary) -> Dictionary:
	var resolver = CombatReplayLaunchResolverScript.new()
	var launch_payload: Dictionary = await resolver.resolve_launch_payload(room_id, result_payload, fallback_payload)
	if not _require(not launch_payload.is_empty(), "launch payload empty"):
		return {}
	if not _require(str(launch_payload.get("data_source", "")) == "backend.replay_endpoints", "unexpected replay data_source=%s" % str(launch_payload.get("data_source", ""))):
		return {}
	var replay_inputs: Dictionary = launch_payload.get("replay_inputs", {}) as Dictionary
	if not _require(replay_inputs.has("manifest") and replay_inputs.has("events"), "backend launch payload missing manifest/events"):
		return {}
	if not _require(not launch_payload.has("fallback_reason"), "backend launch unexpectedly used fallback_reason=%s" % str(launch_payload.get("fallback_reason", ""))):
		return {}
	print("[CombatV2E2E] replay payload resolved data_source=%s battle_uuid=%s" % [
		str(launch_payload.get("data_source", "")),
		str(launch_payload.get("battle_uuid", "")),
	])
	return launch_payload


func _load_replay_package_from_launch(launch_payload: Dictionary) -> Dictionary:
	var replay_inputs: Dictionary = launch_payload.get("replay_inputs", {}) as Dictionary
	var loader = CombatReplayLoaderScript.new()
	var replay_package: Dictionary = loader.load_replay_package(
		replay_inputs.get("manifest", {}),
		replay_inputs.get("events", {}),
		replay_inputs.get("checkpoints", null),
	)
	if not _require(_as_array(replay_package.get("events", [])).size() > 0, "replay package has no events"):
		return {}
	return replay_package


func _validate_replay_events_and_animation_resolution(replay_package: Dictionary) -> void:
	var events: Array = _as_array(replay_package.get("events", []))
	var event_counts: Dictionary = {}
	var attack_hints: Dictionary = {}
	var counter_count: int = 0
	for raw_event: Variant in events:
		if not (raw_event is Dictionary):
			continue
		var event: Dictionary = raw_event as Dictionary
		var event_type: String = str(event.get("event_type", "")).to_upper()
		event_counts[event_type] = int(event_counts.get(event_type, 0)) + 1
		if event_type.begins_with("COUNTER"):
			counter_count += 1
		if event_type in ["ATTACK_START", "ATTACK"]:
			var payload: Dictionary = event.get("payload", {}) as Dictionary
			var hint: String = str(payload.get("animation_hint", payload.get("attack_variant", ""))).strip_edges().to_lower()
			if hint != "":
				attack_hints[hint] = true

	var arena_surface: Control = Control.new()
	arena_surface.size = Vector2(1440.0, 900.0)
	var combatant_container: Control = Control.new()
	arena_surface.add_child(combatant_container)
	get_tree().root.add_child(arena_surface)
	var applier = CombatEventApplierScript.new()
	applier.configure(arena_surface, combatant_container)
	applier.reset_replay(replay_package.get("initial_state", {}) as Dictionary, replay_package.get("world_bounds_cm", {}) as Dictionary)
	await get_tree().process_frame
	for child: Node in combatant_container.get_children():
		if child.has_method("bind_3d_visual"):
			var combatant_id: String = str(child.get("combatant_id"))
			var fake_visual: FakeVisual = FakeVisual.new(combatant_id, _played_actions)
			_fake_visuals.append(fake_visual)
			child.call("bind_3d_visual", fake_visual)

	var unsupported_counter_probe: Array[Dictionary] = [
		{"event_type": "COUNTER_WINDOW_OPENED", "payload": {}},
		{"event_type": "COUNTER_ATTACK_START", "payload": {"animation_hint": "counter_punch"}},
		{"event_type": "COUNTER_ATTACK", "payload": {"animation_hint": "counter_punch"}},
		{"event_type": "COUNTER_MISS", "payload": {}},
		{"event_type": "COUNTER_DODGE", "payload": {}},
		{"event_type": "COUNTER_DAMAGE", "payload": {"amount": 1}},
	]
	for raw_event: Variant in events:
		if raw_event is Dictionary:
			applier.apply_event(raw_event as Dictionary)
	for probe: Dictionary in unsupported_counter_probe:
		probe["tick"] = 99999
		probe["time_ms"] = 9999900
		probe["phase"] = "ENGAGEMENT"
		probe["actor_combatant_id"] = _first_combatant_id(replay_package)
		probe["target_ids"] = []
		applier.apply_event(probe)
	if not _verify_attack_resolution_priority(applier):
		_exit_code = 1
	print("[CombatV2E2E] replay events ok event_count=%d counter_events=%d event_counts=%s" % [
		events.size(),
		counter_count,
		JSON.stringify(event_counts),
	])
	print("[CombatV2E2E] attack animation hints observed=%s" % JSON.stringify(attack_hints))
	print("[CombatV2E2E] animation resolution priority verified: animation_hint > attack_variant > fallback")

	applier = null
	for visual: Node in _fake_visuals:
		if is_instance_valid(visual):
			visual.free()
	_fake_visuals.clear()
	_played_actions.clear()
	arena_surface.queue_free()
	await _frames(3)


func _verify_attack_resolution_priority(applier) -> bool:
	var actor_id: String = _first_bound_actor_id()
	if actor_id == "":
		actor_id = "a-0-probe"
	var cases: Array[Dictionary] = [
		{
			"name": "animation_hint_first",
			"payload": {"animation_hint": "basic_hook", "attack_variant": "basic_jab"},
			"expected": "basic_hook",
		},
		{
			"name": "attack_variant_second",
			"payload": {"attack_variant": "basic_cross"},
			"expected": "basic_cross",
		},
		{
			"name": "default_fallback",
			"payload": {},
			"expected": "basic_attack",
		},
	]
	var ok: bool = true
	for test_case: Dictionary in cases:
		var before_count: int = _played_actions.size()
		applier.apply_event({
			"event_type": "ATTACK",
			"tick": 100000,
			"time_ms": 10000000,
			"phase": "ENGAGEMENT",
			"actor_combatant_id": actor_id,
			"target_ids": [],
			"payload": test_case.get("payload", {}),
			"presentation_hints": {},
		})
		if not _action_played_since(before_count, str(test_case.get("expected", ""))):
			_fail("%s expected action %s payload=%s" % [
				str(test_case.get("name", "")),
				str(test_case.get("expected", "")),
				JSON.stringify(test_case.get("payload", {})),
			])
			ok = false
	return ok


func _open_play_replay_and_return_to_hub(arena: Control, room_id: int, battle_uuid: String) -> bool:
	var open_result: Variant = await arena.call("_on_open_replay_pressed")
	open_result = open_result
	if not await _wait_until(func() -> bool:
		return str(UIManager.get("_current_scene_name")) == "CombatReplay"
	, 8.0, "CombatReplay scene navigation"):
		return false
	var replay_scene: Node = UIManager.get("_current_scene") as Node
	if not _require(replay_scene != null, "CombatReplay scene missing after navigation"):
		return false
	if not await _wait_until(func() -> bool:
		var controller: Node = replay_scene.find_child("ReplayController", true, false)
		return controller != null and _as_array(controller.get("_events")).size() > 0
	, 8.0, "CombatReplay scene replay load"):
		return false
	var controller: Node = replay_scene.find_child("ReplayController", true, false)
	controller.call("set_replay_speed", 8.0)
	controller.call("play")
	await _frames(20)
	var events: Array = _as_array(controller.get("_events"))
	controller.call("seek_to_event_index", events.size() - 1)
	await _frames(6)
	if not _require(int(controller.get("_applied_event_count")) >= events.size(), "CombatReplay controller did not apply all events"):
		return false
	print("[CombatV2E2E] Godot replay played room_id=%d battle_uuid=%s events=%d" % [
		room_id,
		battle_uuid,
		events.size(),
	])
	var exit_result: Variant = await replay_scene.call("_on_exit_replay_pressed")
	exit_result = exit_result
	if not await _wait_until(func() -> bool:
		return str(UIManager.get("_current_scene_name")) == "PlayerHub"
	, 8.0, "PlayerHub after replay exit"):
		return false
	if not _require(AppState.consume_replay_launch_payload().is_empty(), "replay launch payload was not consumed"):
		return false
	print("[CombatV2E2E] returned to hub after replay room_id=%d" % room_id)
	return true


func _reenter_arena_without_stale_state() -> bool:
	UIManager.navigate_to("Arena")
	if not await _wait_until(func() -> bool:
		return str(UIManager.get("_current_scene_name")) == "Arena"
	, 8.0, "Arena re-entry"):
		return false
	var arena: Node = UIManager.get("_current_scene") as Node
	if not _require(arena != null, "Arena scene missing after re-entry"):
		return false
	await _frames(8)
	var state_name: String = str(arena.call("_state_name", int(arena.get("_current_state"))))
	if not _require(int(arena.get("_selected_room_id")) == 0, "re-entered Arena retained stale room_id=%d" % int(arena.get("_selected_room_id"))):
		return false
	if not _require((arena.get("_last_result_payload") as Dictionary).is_empty(), "re-entered Arena retained stale result payload"):
		return false
	if not _require(state_name != "MATCH_IN_PROGRESS", "re-entered Arena stuck in MATCH_IN_PROGRESS"):
		return false
	print("[CombatV2E2E] re-enter Arena stale state ok state=%s room_id=%d" % [
		state_name,
		int(arena.get("_selected_room_id")),
	])
	return true


func _stop_arena_background_polling(arena: Control) -> void:
	arena.set_process(false)
	for timer_name: String in ["_room_list_refresh_timer", "_room_refresh_timer", "_match_check_timer"]:
		var timer: Timer = arena.get(timer_name) as Timer
		if timer != null:
			timer.stop()
	if arena.has_method("_disconnect_room_ws"):
		arena.call("_disconnect_room_ws")


func _viewer_team_hero_ids(arena: Control) -> Array:
	return arena.call("_viewer_team_hero_ids", arena.get("_current_room") as Dictionary) as Array


func _label_text(root: Node, node_name: String) -> String:
	var label: Label = root.find_child(node_name, true, false) as Label
	if label == null:
		return ""
	return label.text


func _wait_until(check: Callable, timeout_seconds: float, label: String) -> bool:
	var started: int = Time.get_ticks_msec()
	while Time.get_ticks_msec() - started <= int(timeout_seconds * 1000.0):
		if bool(check.call()):
			return true
		await get_tree().create_timer(0.1).timeout
	_fail("timeout waiting for %s" % label)
	return false


func _frames(count: int) -> void:
	for _index in range(max(1, count)):
		await get_tree().process_frame


func _require(condition: bool, message: String) -> bool:
	if condition:
		return true
	_fail(message)
	return false


func _fail(message: String) -> void:
	_exit_code = 1
	push_error("[CombatV2E2E] %s" % message)


func _as_array(value: Variant) -> Array:
	if value is Array:
		return value as Array
	return []


func _array_has_int(values: Array, expected: int) -> bool:
	for value: Variant in values:
		if int(value) == expected:
			return true
	return false


func _coerce_bool(value: Variant) -> bool:
	if value is bool:
		return bool(value)
	if value is int:
		return int(value) != 0
	if value is float:
		return float(value) != 0.0
	var text: String = str(value).strip_edges().to_lower()
	if text in ["false", "no", "0", "unavailable"]:
		return false
	return true


func _first_combatant_id(replay_package: Dictionary) -> String:
	var initial_state: Dictionary = replay_package.get("initial_state", {}) as Dictionary
	for raw_participant: Variant in _as_array(initial_state.get("participants", [])):
		if raw_participant is Dictionary:
			var combatant_id: String = str((raw_participant as Dictionary).get("combatant_id", "")).strip_edges()
			if combatant_id != "":
				return combatant_id
	return ""


func _first_bound_actor_id() -> String:
	for row: Variant in _played_actions:
		if row is Dictionary:
			var combatant_id: String = str((row as Dictionary).get("combatant_id", "")).strip_edges()
			if combatant_id != "":
				return combatant_id
	return ""


func _action_played_since(start_index: int, expected_action: String) -> bool:
	for index in range(start_index, _played_actions.size()):
		var row: Dictionary = _played_actions[index] as Dictionary
		if str(row.get("action", "")) == expected_action:
			return true
	return false


func _finish() -> void:
	if _viewport != null and is_instance_valid(_viewport):
		_viewport.queue_free()
	await _frames(6)
	get_tree().quit(_exit_code)
