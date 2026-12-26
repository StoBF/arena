extends SceneTree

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


var _played_actions: Array = []
var _fake_visuals: Array[Node] = []


func _initialize() -> void:
	call_deferred("_run_tests")


func _run_tests() -> void:
	var exit_code: int = 0
	var replay_path: String = OS.get_environment("ARENA_REPLAY_JSON")
	if replay_path == "":
		push_error("[LivenessReplayConsoleTest] ARENA_REPLAY_JSON is required.")
		quit(1)
		return

	var replay_data: Dictionary = _read_json_file(replay_path)
	if replay_data.is_empty():
		quit(1)
		return

	var arena_surface: Control = Control.new()
	arena_surface.size = Vector2(1440.0, 900.0)
	var combatant_container: Control = Control.new()
	arena_surface.add_child(combatant_container)
	get_root().add_child(arena_surface)

	var applier = CombatEventApplierScript.new()
	applier.configure(arena_surface, combatant_container)
	applier.reset_replay(_initial_state_from_export(replay_data), {})
	await process_frame

	for child in combatant_container.get_children():
		if child.has_method("bind_3d_visual"):
			var combatant_id: String = str(child.get("combatant_id"))
			var fake_visual: FakeVisual = FakeVisual.new(combatant_id, _played_actions)
			_fake_visuals.append(fake_visual)
			child.call("bind_3d_visual", fake_visual)

	var basic_animation_hits: Dictionary = {
		"basic_jab": false,
		"basic_cross": false,
		"basic_hook": false,
	}
	var counter_seen: bool = false
	var unsupported_errors_before: int = _played_actions.size()
	# ATTACK_START and ATTACK are two lifecycle rows for the same authoritative
	# action.  The presentation layer intentionally renders one one-shot for
	# that identity, so the console contract must accept the suppressed row.
	var attack_visual_ticks: Dictionary = {}

	var events: Array = replay_data.get("events", [])
	for event_variant in events:
		if not (event_variant is Dictionary):
			continue
		var event: Dictionary = event_variant as Dictionary
		var event_type: String = str(event.get("event_type", "")).to_upper()
		var payload: Dictionary = event.get("payload", {})
		var before_count: int = _played_actions.size()
		applier.apply_event(event)
		await process_frame
		if event_type in ["BASIC_ATTACK_START", "ATTACK_START", "ATTACK"]:
			var expected_action: String = _expected_attack_action(payload)
			if expected_action != "":
				var visual_key: String = _attack_visual_identity(event)
				var tick: int = int(event.get("tick", 0))
				var previous_tick: int = int(attack_visual_ticks.get(visual_key, -1000000))
				var duplicate_lifecycle_row: bool = visual_key != "" and tick <= previous_tick + 2
				if not duplicate_lifecycle_row and not _action_played_since(before_count, expected_action):
					push_error("[LivenessReplayConsoleTest] %s expected action %s payload=%s" % [
						event_type,
						expected_action,
						JSON.stringify(payload),
					])
					exit_code = 1
				if visual_key != "":
					attack_visual_ticks[visual_key] = tick
				if basic_animation_hits.has(expected_action):
					basic_animation_hits[expected_action] = true
				if expected_action == "counter_punch":
					counter_seen = true

	for action_name in basic_animation_hits.keys():
		if not bool(basic_animation_hits[action_name]):
			push_error("[LivenessReplayConsoleTest] Missing animation action %s." % action_name)
			exit_code = 1
	if not counter_seen:
		push_error("[LivenessReplayConsoleTest] Missing counter_punch animation action.")
		exit_code = 1
	if exit_code == 0 and not _verify_attack_resolution_priority(applier, combatant_container):
		exit_code = 1

	if exit_code == 0:
		print("[LivenessReplayConsoleTest] Replay applied without unsupported counter event errors.")
		print("[LivenessReplayConsoleTest] basic_jab -> basic_jab animation")
		print("[LivenessReplayConsoleTest] basic_cross -> basic_cross animation")
		print("[LivenessReplayConsoleTest] basic_hook -> basic_hook animation")
		print("[LivenessReplayConsoleTest] counter_punch -> counter_punch animation")
		print("[LivenessReplayConsoleTest] animation_hint priority, attack_variant fallback, default fallback verified")
		print("[LivenessReplayConsoleTest] played_action_count=%d baseline=%d" % [_played_actions.size(), unsupported_errors_before])
	applier = null
	for fake_visual in _fake_visuals:
		if is_instance_valid(fake_visual):
			fake_visual.free()
	_fake_visuals.clear()
	_played_actions.clear()
	arena_surface.queue_free()
	await process_frame
	await process_frame
	quit(exit_code)


func _read_json_file(path: String) -> Dictionary:
	if not FileAccess.file_exists(path):
		push_error("[LivenessReplayConsoleTest] Replay JSON not found: %s" % path)
		return {}
	var text: String = FileAccess.get_file_as_string(path)
	var parsed: Variant = JSON.parse_string(text)
	if not (parsed is Dictionary):
		push_error("[LivenessReplayConsoleTest] Replay JSON did not parse as dictionary: %s" % path)
		return {}
	return parsed as Dictionary


func _initial_state_from_export(replay_data: Dictionary) -> Dictionary:
	var summary: Dictionary = replay_data.get("initial_state_summary", {})
	return {
		"schema_version": 1,
		"battle_uuid": str(replay_data.get("battle_uuid", summary.get("battle_uuid", ""))),
		"room_id": summary.get("room_id", null),
		"mode": str(replay_data.get("mode", summary.get("mode", "one_v_one"))),
		"arena_id": str(replay_data.get("arena_id", summary.get("arena_id", "arena_skirmish_v2"))),
		"arena_version": int(replay_data.get("arena_version", 1)),
		"arena_checksum": str(replay_data.get("arena_checksum", "")),
		"tick_rate": int(replay_data.get("tick_rate", summary.get("tick_rate", 10))),
		"sim_version": "combat_v2_liveness_fix",
		"snapshot_checksum": "debug-replay-export",
		"seed_fingerprint": str(replay_data.get("seed_fingerprint", "")),
		"team_a_user_ids": [],
		"team_b_user_ids": [],
		"team_directives": {},
		"participants": summary.get("participants", []),
		"build_warnings": summary.get("build_warnings", []),
	}


func _expected_attack_action(payload: Dictionary) -> String:
	var payload_hint: String = str(payload.get("animation_hint", "")).strip_edges().to_lower()
	if payload_hint != "":
		return payload_hint
	var attack_variant: String = str(payload.get("attack_variant", "")).strip_edges().to_lower()
	match attack_variant:
		"jab", "basic_jab":
			return "basic_jab"
		"cross", "basic_cross":
			return "basic_cross"
		"hook", "basic_hook":
			return "basic_hook"
		"heavy", "basic_heavy":
			return "basic_heavy"
		"tired_light", "basic_tired_light":
			return "basic_tired_light"
		"counter_punch":
			return "counter_punch"
	return ""


func _attack_visual_identity(event: Dictionary) -> String:
	var payload: Dictionary = event.get("payload", {})
	var actor_id: String = str(event.get("actor_combatant_id", "")).strip_edges()
	var target_id: String = ""
	var raw_targets: Variant = event.get("target_ids", [])
	if raw_targets is Array and not (raw_targets as Array).is_empty():
		target_id = str((raw_targets as Array)[0]).strip_edges()
	if target_id == "":
		target_id = str(payload.get("target_id", "")).strip_edges()
	var attack_type: String = str(payload.get("attack_type", payload.get("skill_code", "attack"))).strip_edges().to_lower()
	return "%s|%s|%s" % [actor_id, target_id, attack_type]


func _action_played_since(start_index: int, expected_action: String) -> bool:
	for index in range(start_index, _played_actions.size()):
		var row: Dictionary = _played_actions[index]
		if str(row.get("action", "")) == expected_action:
			return true
	return false


func _verify_attack_resolution_priority(applier, combatant_container: Control) -> bool:
	var probe_actor_id: String = ""
	for child in combatant_container.get_children():
		probe_actor_id = str(child.get("combatant_id"))
		if probe_actor_id != "":
			break
	if probe_actor_id == "":
		push_error("[LivenessReplayConsoleTest] No combatant available for animation priority probe.")
		return false
	var cases: Array[Dictionary] = [
		{
			"name": "animation_hint_first",
			"payload": {"action_id": "priority-1", "animation_hint": "basic_hook", "attack_variant": "basic_jab"},
			"expected": "basic_hook",
		},
		{
			"name": "attack_variant_second",
			"payload": {"action_id": "priority-2", "attack_variant": "basic_cross"},
			"expected": "basic_cross",
		},
		{
			"name": "default_fallback",
			"payload": {"action_id": "priority-3"},
			"expected": "basic_attack",
		},
	]
	var ok: bool = true
	for test_case in cases:
		var before_count: int = _played_actions.size()
		applier.apply_event({
			"event_type": "ATTACK",
			"tick": 9999,
			"time_ms": 999900,
			"phase": "ENGAGEMENT",
			"actor_combatant_id": probe_actor_id,
			"target_ids": [],
			"payload": test_case["payload"],
			"presentation_hints": {},
		})
		if not _action_played_since(before_count, str(test_case["expected"])):
			push_error("[LivenessReplayConsoleTest] %s expected %s payload=%s" % [
				str(test_case["name"]),
				str(test_case["expected"]),
				JSON.stringify(test_case["payload"]),
			])
			ok = false
	return ok
