extends SceneTree

const LoaderScript := preload("res://scripts/combat_replay/CombatReplayLoader.gd")
const RegistryScript := preload("res://scripts/combat_replay/CombatArenaRegistry.gd")


func _initialize() -> void:
	call_deferred("_run")


func _run() -> void:
	var local: Dictionary = RegistryScript.new().load_local_arena_definition("arena_skirmish_v2")
	if not bool(local.get("ok", false)):
		_fail("local arena unavailable")
		return
	var manifest := _manifest(str(local.get("checksum", "")))
	var accepted: Dictionary = LoaderScript.new().load_replay_package(manifest, [])
	if not _expect(bool(accepted.get("ok", false)), "current replay rejected"):
		return

	var future := manifest.duplicate(true)
	future["replay_schema_version"] = 99
	if not _expect_code(LoaderScript.new().load_replay_package(future, []), "REPLAY_SCHEMA_UNSUPPORTED"):
		return
	var future_event := manifest.duplicate(true)
	future_event["event_schema_version"] = 99
	if not _expect_code(LoaderScript.new().load_replay_package(future_event, []), "EVENT_SCHEMA_UNSUPPORTED"):
		return
	var critical := manifest.duplicate(true)
	var critical_result := LoaderScript.new().load_replay_package(critical, [{"event_type": "FUTURE_DAMAGE", "importance": 100, "critical": true, "payload": {}}])
	if not _expect_code(critical_result, "UNKNOWN_CRITICAL_EVENT"):
		return
	var debug_result := LoaderScript.new().load_replay_package(critical, [{"event_type": "DEBUG_FUTURE", "importance": 0, "payload": {}}])
	if not _expect(bool(debug_result.get("ok", false)), "unknown debug event was not safe no-op"):
		return
	# Payload keys cannot promote an unknown gameplay/debug event to protocol-critical.
	for payload in [{"critical": true}, {"importance": 100}, {"critical": true, "importance": 100}, {"optional_telemetry": true}]:
		var isolated := LoaderScript.new().load_replay_package(manifest, [{"event_type": "DEBUG_FUTURE", "importance": 49, "payload": payload}])
		if not _expect(bool(isolated.get("ok", false)), "gameplay payload affected protocol criticality"):
			return
	# Exercise both envelope signals separately, including the exact threshold.
	for envelope in [{"critical": true, "importance": 0}, {"critical": false, "importance": 50}]:
		var unsupported: Dictionary = envelope.duplicate(true)
		unsupported.merge({"event_type": "FUTURE_DAMAGE", "payload": {"critical": false, "optional_telemetry": true}})
		if not _expect_code(LoaderScript.new().load_replay_package(manifest, [unsupported]), "UNKNOWN_CRITICAL_EVENT"):
			return
	for event_type in ["TRAUMA_CHANGED", "INJURY_APPLIED", "INJURY_WORSENED"]:
		if not _expect(preload("res://scripts/combat_replay/ReplayCompatibility.gd").new().event_policy(event_type) == "state", "missing explicit trauma state policy"):
			return
		for gameplay_critical in [false, true]:
			var trauma := LoaderScript.new().load_replay_package(manifest, [{"event_type": event_type, "payload": {"target_id": "b0", "critical": gameplay_critical}}])
			if not _expect(bool(trauma.get("ok", false)), "supported trauma rejected"):
				return
	var malformed := LoaderScript.new().load_replay_package(critical, [{"event_type": "DAMAGE", "target_ids": ["b0"], "payload": {"target_id": "b0"}}])
	if not _expect_code(malformed, "MALFORMED_EVENT_PAYLOAD"):
		return
	var checkpoint_future := manifest.duplicate(true)
	checkpoint_future["checkpoint_schema_version"] = 99
	var degraded := LoaderScript.new().load_replay_package(checkpoint_future, [], [{"tick": 0, "seq_after": 0}])
	if not _expect(bool(degraded.get("ok", false)), "unsupported checkpoints did not degrade to sequential playback"):
		return
	var arena_mismatch := manifest.duplicate(true)
	arena_mismatch["arena_checksum"] = "sha256:%s" % "f".repeat(64)
	if not _expect_code(LoaderScript.new().load_replay_package(arena_mismatch, []), "ARENA_CHECKSUM_MISMATCH"):
		return
	print("[ReplayCompatibility] PASS current/future/event/checkpoint/unknown/debug/malformed/arena")
	quit(0)


func _manifest(checksum: String) -> Dictionary:
	return {
		"schema_version": 1, "replay_schema_version": 1,
		"event_schema_version": 1, "checkpoint_schema_version": 1,
		"engine_version": "combat-v2", "arena_schema_version": 1,
		"battle_uuid": "compatibility-fixture", "mode": "one_v_one",
		"arena_id": "arena_skirmish_v2", "arena_version": 1,
		"arena_checksum": checksum, "sim_version": "fixture",
		"tick_rate": 10, "seed_fingerprint": "seed", "snapshot_checksum": "snapshot",
		"event_count": 0, "checkpoint_ticks": [],
		"initial_state": {"battle_uuid": "compatibility-fixture", "mode": "one_v_one", "arena_id": "arena_skirmish_v2", "arena_version": 1, "arena_checksum": checksum, "tick_rate": 10, "participants": []},
		"summary": {"battle_uuid": "compatibility-fixture", "status": "completed", "total_ticks": 0, "total_events": 0},
	}


func _expect_code(result: Dictionary, expected: String) -> bool:
	return _expect(not bool(result.get("ok", true)) and str(result.get("code", "")) == expected, "expected %s got %s" % [expected, str(result)])


func _expect(condition: bool, message: String) -> bool:
	if condition:
		return true
	_fail(message)
	return false


func _fail(message: String) -> void:
	push_error("[ReplayCompatibility] %s" % message)
	quit(1)
