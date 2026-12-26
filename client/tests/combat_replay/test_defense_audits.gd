extends SceneTree
const Loader := preload("res://scripts/combat_replay/CombatReplayLoader.gd")
const Policy := preload("res://scripts/combat_replay/AnimationTimingPolicy.gd")
func _initialize() -> void:
	var data: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(OS.get_environment("ARENA_REPLAY_JSON")))
	var manifest: Dictionary = data["initial_state"].duplicate(true)
	manifest["initial_state"] = data["initial_state"]
	var replay: Dictionary = Loader.new().load_replay_package(manifest, data["events"], [])
	assert(replay.get("ok", false))
	assert(int(replay["world_bounds_cm"]["max_x_cm"]) == 2520)
	for e in data["events"]:
		if e["event_type"] == "MOVE": assert(int(e["payload"]["to"]["x"]) <= 2400)
	assert(Policy.timing(460, 1000)["speed"] == 0.75)
	assert(Policy.timing(460, 1000)["hold_ms"] > 0)
	assert(Policy.timing(1500, 200)["speed"] == 2.0)
	assert(Policy.timing(1500, 200)["trim_at_deadline"])
	print("[DefenseAudits] PASS presentation bound 2520 = authoritative edge 2400 + padding 120; warp 0.75..2.0; hold/trim policy")
	quit(0)
