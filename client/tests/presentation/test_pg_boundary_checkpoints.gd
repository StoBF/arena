extends SceneTree
## Persisted 5v5 replay with checkpoints at the beginning and end only.
var failures: Array[String] = []
func check(ok: bool, description: String) -> void:
	if not ok:
		failures.append(description)
		push_error(description)
func _initialize() -> void:
	call_deferred("_run")
func _run() -> void:
	var raw: Variant = JSON.parse_string(FileAccess.get_file_as_string(OS.get_environment("ARENA_REPLAY_PACKAGE_JSON")))
	if not raw is Dictionary:
		quit(2)
		return
	root.get_node("AppState").set_replay_launch_payload({"data_source":"backend.replay_endpoints", "replay_inputs":raw})
	var scene = load("res://scenes/debug/CombatReplayScene.tscn").instantiate()
	root.add_child(scene)
	# Headless frames may run much faster than deferred package preparation.
	for i in range(10000):
		await process_frame
		if not scene.get("_controller").get("_replay_package").is_empty(): break
	var controller: Variant = scene.get("_controller")
	controller.set_process(false)
	var package: Dictionary = controller._replay_package
	check(not package.is_empty(), "production replay loaded")
	if package.is_empty():
		quit(1)
		return
	var checkpoints: Array = package.checkpoints
	check(checkpoints.size() == 2, "two boundary checkpoints")
	if checkpoints.size() != 2:
		quit(1)
		return
	var terminal: Dictionary = checkpoints[1]
	check(int(checkpoints[0].seq_after) == 0 and int(terminal.seq_after) == package.events.size(), "checkpoints occur at start and end")
	controller.seek_to_event_index(42)
	var snapshot: Dictionary = {}
	for id: Variant in controller._applier._combatants_by_id:
		var entity: Variant = controller._applier._combatants_by_id[id]
		snapshot[id] = {"hp":entity.hp, "position":entity.position_cm}
	check(snapshot.size() == 10, "all ten participants present")
	# Public backward seek cannot select the final checkpoint because no later
	# event exists. Exercise the same production restore helper directly.
	controller._restore_to_applied_count(package.events.size())
	check(controller._applied_event_count == package.events.size(), "terminal checkpoint restored")
	for saved: Dictionary in terminal.combatant_states:
		var entity: Variant = controller._applier._combatants_by_id.get(str(saved.combatant_id))
		check(entity != null, "terminal actor exists")
		if entity != null:
			check(entity.hp == int(saved.hp) and entity.position_cm == Vector2(float(saved.position_x_cm), float(saved.position_z_cm)), "terminal checkpoint actor HP and position")
	controller.seek_to_event_index(42)
	check(controller._applied_event_count == 43, "backward seek restored start checkpoint and events")
	for id: Variant in snapshot:
		var entity: Variant = controller._applier._combatants_by_id.get(id)
		check(entity != null and entity.hp == snapshot[id].hp and entity.position_cm == snapshot[id].position, "backward seek reproduces actor state")
	print("PG_BOUNDARY_CHECKPOINT_TEST events=", package.events.size(), " checkpoints=", checkpoints.size(), " failures=", failures)
	quit(0 if failures.is_empty() else 1)
