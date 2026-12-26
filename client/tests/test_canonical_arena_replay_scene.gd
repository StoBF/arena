extends SceneTree
const Loader = preload("res://scripts/combat_replay/CombatReplayLoader.gd")
const Registry = preload("res://scripts/combat_replay/CombatArenaRegistry.gd")
var failures := 0
func _initialize() -> void:
	call_deferred("_run")
func check(condition: bool, what: String) -> void:
	if not condition:
		failures += 1
		push_error(what)
func _run() -> void:
	var scene = load("res://scenes/debug/CombatReplayScene.tscn").instantiate()
	root.add_child(scene)
	await process_frame
	var last_valid: Dictionary = {}
	for id in ["signal_ring_v1", "relay_station_v1", "vault_warden_lair_v1", "arena_skirmish_v2"]:
		var d: Dictionary = Registry.new().load_local_arena_definition(id).definition
		var manifest := {"battle_uuid": "test-" + id, "mode": "one_v_one", "arena_id": id, "arena_version": 1, "arena_checksum": d.checksum, "tick_rate": 10, "sim_version": "test", "seed_fingerprint": "seed", "snapshot_checksum": "snapshot", "event_count": 0, "initial_state": {"battle_uuid": "test-" + id, "mode": "one_v_one", "arena_id": id, "arena_version": 1, "arena_checksum": d.checksum, "tick_rate": 10, "participants": []}, "summary": {"battle_uuid": "test-" + id, "status": "completed", "total_ticks": 0, "total_events": 0}}
		var package: Dictionary = Loader.new().load_replay_package(manifest, [])
		check(bool(package.ok), "valid replay package %s" % id)
		scene.inject_replay_package(package)
		var arena = scene.get("_arena_3d")
		check(arena.get_arena_id() == id, "replay scene selection %s" % id)
		check(not scene.get("_controller").get("_replay_package").is_empty(), "replay controller accepts %s" % id)
		last_valid = package.duplicate(true)
		print("REPLAY_SCENE_OK %s" % id)
	var forged := {"ok": true, "manifest": {"arena_id": "signal_ring_v1", "arena_version": 99, "arena_checksum": "sha256:" + "0".repeat(64)}}
	scene.inject_replay_package(forged)
	check(scene.get("_controller").get("_replay_package").is_empty(), "forged version rejected before playback")
	for field in ["arena_id", "arena_version", "arena_checksum"]:
		var raw_manifest: Dictionary = last_valid.manifest.duplicate(true)
		raw_manifest.initial_state[field] = {"arena_id": "signal_ring_v1", "arena_version": 99, "arena_checksum": "sha256:" + "0".repeat(64)}[field]
		var rejected: Dictionary = Loader.new().load_replay_package(raw_manifest, [])
		check(not bool(rejected.ok), "loader rejects mismatched initial %s" % field)
		scene.inject_replay_package(last_valid)
		check(not scene.get("_controller").get("_replay_package").is_empty(), "valid legacy replay installed before rejection %s" % field)
		var bad_package: Dictionary = last_valid.duplicate(true)
		bad_package.initial_state[field] = raw_manifest.initial_state[field]
		scene.inject_replay_package(bad_package)
		check(scene.get("_controller").get("_replay_package").is_empty(), "injected mismatch %s clears prior replay" % field)
		var bad_nested: Dictionary = last_valid.duplicate(true)
		bad_nested.manifest.initial_state[field] = raw_manifest.initial_state[field]
		scene.inject_replay_package(bad_nested)
		check(scene.get("_controller").get("_replay_package").is_empty(), "injected nested mismatch %s rejected" % field)
	var debug_check: Dictionary = Registry.new().validate_manifest_initial_identity({"arena_id":"debug_arena", "arena_checksum":""}, {"arena_id":"debug_arena"})
	check(bool(debug_check.ok) and bool(debug_check.legacy_debug_policy), "legacy debug fallback remains bounded")
	var debug_manifest: Dictionary = last_valid.manifest.duplicate(true)
	debug_manifest.arena_id = "debug_arena"
	debug_manifest.arena_checksum = ""
	debug_manifest.initial_state.arena_id = "debug_arena"
	debug_manifest.initial_state.arena_checksum = ""
	var debug_package: Dictionary = Loader.new().load_replay_package(debug_manifest, [])
	check(bool(debug_package.ok), "legacy debug package accepted")
	scene.inject_replay_package(debug_package)
	check(not scene.get("_controller").get("_replay_package").is_empty(), "legacy debug fallback still plays")
	print("REPLAY_SCENE_TEST failures=%d" % failures)
	quit(0 if failures == 0 else 1)
