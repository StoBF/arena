extends SceneTree

const LoaderScript := preload("res://scripts/combat_replay/CombatReplayLoader.gd")
const RegistryScript := preload("res://scripts/combat_replay/CombatArenaRegistry.gd")


func _initialize() -> void:
	call_deferred("_run")


func _run() -> void:
	var local: Dictionary = RegistryScript.new().load_local_arena_definition("arena_skirmish_v2")
	if not bool(local.get("ok", false)):
		push_error("[ArenaReplayContract] local arena invalid: %s" % str(local.get("error", "")))
		quit(1)
		return
	var manifest: Dictionary = {
		"battle_uuid": "arena-contract-replay", "mode": "one_v_one",
		"arena_id": "arena_skirmish_v2", "arena_version": 1,
		"arena_checksum": str(local.get("checksum", "")), "tick_rate": 10,
		"sim_version": "contract", "seed_fingerprint": "seed",
		"snapshot_checksum": "snapshot", "event_count": 0,
		"initial_state": {"battle_uuid": "arena-contract-replay", "mode": "one_v_one", "arena_id": "arena_skirmish_v2", "arena_version": 1, "arena_checksum": str(local.get("checksum", "")), "tick_rate": 10, "participants": []},
		"summary": {"battle_uuid": "arena-contract-replay", "status": "completed", "total_ticks": 0, "total_events": 0},
	}
	var accepted: Dictionary = LoaderScript.new().load_replay_package(manifest, [])
	if not bool(accepted.get("ok", false)):
		push_error("[ArenaReplayContract] matching contract rejected")
		quit(1)
		return
	var mismatch: Dictionary = manifest.duplicate(true)
	mismatch["arena_checksum"] = "sha256:%s" % "f".repeat(64)
	var rejected: Dictionary = LoaderScript.new().load_replay_package(mismatch, [])
	if bool(rejected.get("ok", true)) or not str(rejected.get("error", "")).contains("expected_checksum"):
		push_error("[ArenaReplayContract] checksum mismatch was not rejected clearly")
		quit(1)
		return
	var unknown: Dictionary = manifest.duplicate(true)
	unknown["arena_id"] = "missing_arena"
	var unknown_result: Dictionary = LoaderScript.new().load_replay_package(unknown, [])
	if bool(unknown_result.get("ok", true)):
		push_error("[ArenaReplayContract] unknown arena was accepted")
		quit(1)
		return
	print("[ArenaReplayContract] PASS checksum=%s mismatch_rejected=true unknown_rejected=true" % str(local.get("checksum", "")))
	quit(0)
