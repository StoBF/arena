extends SceneTree

const LoaderScript := preload("res://scripts/combat_replay/CombatReplayLoader.gd")
const ControllerScript := preload("res://scripts/combat_replay/CombatReplayController.gd")

var _unsupported: Array[String] = []


func _initialize() -> void:
	call_deferred("_run")


func _run() -> void:
	var path := OS.get_environment("ARENA_REPLAY_PACKAGE_JSON")
	if path.is_empty() or not FileAccess.file_exists(path):
		_fail("missing ARENA_REPLAY_PACKAGE_JSON")
		return
	var source = JSON.parse_string(FileAccess.get_file_as_string(path))
	if not (source is Dictionary):
		_fail("package is not a dictionary")
		return
	var package: Dictionary = LoaderScript.new().load_replay_package(
		source.get("manifest", {}), source.get("events", []), source.get("checkpoints", [])
	)
	if not bool(package.get("ok", false)):
		_fail("arena contract rejected package: %s" % package.get("error", "unknown"))
		return
	var expected_events := int(source.get("manifest", {}).get("event_count", -1))
	var participant_count: int = package.get("initial_state", {}).get("participants", []).size()
	if package.get("events", []).size() != expected_events or expected_events <= 0:
		_fail("event count mismatch")
		return
	if participant_count not in [2, 10]:
		_fail("expected 2 or 10 participants, got %d" % participant_count)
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
	var snapshot: Dictionary = controller.call("_build_state_snapshot")
	var server_winner := str(package.get("summary", {}).get("winner_team", ""))
	var client_winner := str(snapshot.get("battle_state", {}).get("winner_team", ""))
	if int(snapshot.get("next_event_index", -1)) != expected_events:
		_fail("timeline did not consume all events")
		return
	if client_winner != server_winner:
		_fail("winner mismatch server=%s client=%s" % [server_winner, client_winner])
		return
	if not _unsupported.is_empty():
		_fail("unsupported events: %s" % ", ".join(_unsupported))
		return
	print("[Phase2ArenaReplay] PASS participants=%d events=%d checkpoints=%d winner=%s checksum=%s" % [
		participant_count, expected_events, package.get("checkpoints", []).size(), server_winner,
		package.get("manifest", {}).get("arena_checksum", ""),
	])
	controller.queue_free()
	arena.queue_free()
	await process_frame
	await process_frame
	quit(0)


func _on_log(message: String) -> void:
	if message.contains("Unsupported event type"):
		_unsupported.append(message)


func _fail(message: String) -> void:
	push_error("[Phase2ArenaReplay] %s" % message)
	quit(1)
