extends SceneTree

const LoaderScript := preload("res://scripts/combat_replay/CombatReplayLoader.gd")
const ControllerScript := preload("res://scripts/combat_replay/CombatReplayController.gd")

var _unsupported: Array[String] = []


func _initialize() -> void:
	call_deferred("_run")


func _run() -> void:
	var path := OS.get_environment("ARENA_REPLAY_PACKAGE_JSON")
	if path.is_empty() or not FileAccess.file_exists(path):
		push_error("[Phase1Replay] missing ARENA_REPLAY_PACKAGE_JSON")
		quit(1)
		return
	var raw = JSON.parse_string(FileAccess.get_file_as_string(path))
	if not (raw is Dictionary):
		push_error("[Phase1Replay] fixture is not a dictionary")
		quit(1)
		return
	var source: Dictionary = raw
	var package: Dictionary = LoaderScript.new().load_replay_package(
		source.get("manifest", {}), source.get("events", []), source.get("checkpoints", [])
	)
	var expected_events: int = int(source.get("manifest", {}).get("event_count", -1))
	if package.get("events", []).size() != expected_events or expected_events <= 0:
		push_error("[Phase1Replay] event count mismatch")
		quit(1)
		return
	if package.get("initial_state", {}).get("participants", []).size() != 2:
		push_error("[Phase1Replay] expected two participants")
		quit(1)
		return

	var arena := Control.new()
	arena.size = Vector2(1440, 900)
	var combatants := Control.new()
	arena.add_child(combatants)
	get_root().add_child(arena)
	var controller = ControllerScript.new()
	controller.log_message.connect(_on_log)
	get_root().add_child(controller)
	controller.setup(arena, combatants)
	controller.load_replay_package(package)
	for _index in range(expected_events):
		controller.step_event()
	var state: Dictionary = controller.call("_build_state_snapshot")
	var server_winner := str(package.get("summary", {}).get("winner_team", ""))
	var client_winner := str(state.get("battle_state", {}).get("winner_team", ""))
	if int(state.get("next_event_index", -1)) != expected_events:
		push_error("[Phase1Replay] timeline did not consume all events")
		quit(1)
		return
	if client_winner != server_winner:
		push_error("[Phase1Replay] winner mismatch server=%s client=%s" % [server_winner, client_winner])
		quit(1)
		return
	if not _unsupported.is_empty():
		push_error("[Phase1Replay] unsupported events: %s" % ", ".join(_unsupported))
		quit(1)
		return
	print("[Phase1Replay] PASS battle_uuid=%s events=%d checkpoints=%d winner=%s" % [
		str(package.get("manifest", {}).get("battle_uuid", "")),
		expected_events,
		package.get("checkpoints", []).size(),
		server_winner,
	])
	controller.queue_free()
	arena.queue_free()
	await process_frame
	await process_frame
	quit(0)


func _on_log(message: String) -> void:
	if message.contains("Unsupported event type"):
		_unsupported.append(message)
