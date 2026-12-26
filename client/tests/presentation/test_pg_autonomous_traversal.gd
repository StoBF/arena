extends SceneTree
## Real participant-authorized persisted package only. This test deliberately
## enters through the production scene/loader and cannot enable capability.
var failures: Array[String] = []
var checks := 0

func check(value: bool, description: String) -> void:
	checks += 1
	if not value:
		failures.append(description)
		push_error(description)

func _initialize() -> void:
	call_deferred("_run")

func _run() -> void:
	var path := OS.get_environment("ARENA_TRAVERSAL_PACKAGE")
	if path == "" or not FileAccess.file_exists(path):
		push_error("Missing participant-authorized persisted replay package")
		quit(2)
		return
	var raw: Variant = JSON.parse_string(FileAccess.get_file_as_string(path))
	if not raw is Dictionary or not raw.get("manifest") is Dictionary or not raw.get("events") is Array or not raw.get("checkpoints") is Array:
		push_error("Malformed persisted replay package")
		quit(2)
		return
	var size := Vector2i(1920, 1080) if "large" in OS.get_cmdline_user_args() else Vector2i(1366, 768)
	root.size = size
	root.get_node("AppState").set_replay_launch_payload({"data_source": "backend.replay_endpoints", "replay_inputs": raw})
	var scene: Node = load("res://scenes/debug/CombatReplayScene.tscn").instantiate()
	root.add_child(scene)
	for index in range(15):
		await process_frame
		await RenderingServer.frame_post_draw
		if not scene.get("_controller").get("_replay_package").is_empty():
			break
	var controller: Variant = scene.get("_controller")
	controller.set_process(false)
	var package: Dictionary = controller._replay_package
	check(not package.is_empty(), "production replay loader accepted negotiated capability")
	if package.is_empty():
		print("[PersistedAutonomousTraversal] checks=", checks, " failures=", failures, " resolution=", size)
		quit(1)
		return
	check(package.manifest.get("required_capabilities") == ["arena_traversal_v1"] and package.initial_state.get("required_capabilities") == ["arena_traversal_v1"], "capability persisted on both manifest levels")
	check(package.manifest.get("mode") == "one_v_one" and package.manifest.get("arena_id") == "signal_ring_v1", "authorized arena and mode")
	var checkpoint: Dictionary = {}
	var actor_id := ""
	for candidate: Dictionary in package.checkpoints:
		for state: Dictionary in candidate.get("combatant_states", []):
			if state.get("active_traversal") is Dictionary and not state.active_traversal.is_empty():
				checkpoint = candidate
				actor_id = str(state.combatant_id)
				break
		if not checkpoint.is_empty():
			break
	check(not checkpoint.is_empty(), "persisted airborne checkpoint available")
	var landing_tick := -1
	for event: Dictionary in package.events:
		if event.get("event_type") == "TRAVERSAL_LANDED" and event.get("actor_combatant_id") == actor_id and int(event.tick) > int(checkpoint.get("tick", -1)):
			landing_tick = int(event.tick)
			break
	check(landing_tick > int(checkpoint.get("tick", -1)), "server landing follows airborne checkpoint")
	if checkpoint.is_empty() or landing_tick < 0:
		quit(1)
		return
	var tick_ms: float = 1000.0 / float(package.manifest.tick_rate)
	var sample_ms: float = (float(checkpoint.tick) + 0.5) * tick_ms
	controller.set_replay_speed(1.0)
	controller.play()
	controller._process(sample_ms / 1000.0)
	controller.pause()
	var actor: Variant = controller._applier._combatants_by_id[actor_id].get_3d_visual()
	check(actor._hero_visual != null, "real 3D hero model loaded")
	var original_position: Vector2 = actor.get_render_position_cm(sample_ms)
	var original_height: float = actor._model_holder.position.y
	check(original_height > 0.0, "actor rendered airborne")
	var paused_animation: float = controller._playback_time_ms
	for index in range(3):
		await process_frame
		await RenderingServer.frame_post_draw
	check(is_equal_approx(controller._playback_time_ms, paused_animation) and absf(actor._model_holder.position.y - original_height) < 0.0001, "paused time and airborne pose stable")
	var output_dir := OS.get_environment("ARENA_TRAVERSAL_CAPTURE_DIR")
	if output_dir != "":
		DirAccess.make_dir_recursive_absolute(output_dir)
		root.get_texture().get_image().save_png(output_dir.path_join("airborne-%dx%d.png" % [size.x, size.y]))
	controller.seek_to_event_index(controller._events.size() - 1)
	controller.seek_to_event_index(int(checkpoint.seq_after) - 1)
	controller.set_replay_speed(0.5)
	controller.play()
	controller._process(tick_ms / 1000.0)
	controller.pause()
	actor = controller._applier._combatants_by_id[actor_id].get_3d_visual()
	check(actor.get_render_position_cm(sample_ms).distance_to(original_position) < 0.01 and absf(actor._model_holder.position.y - original_height) < 0.0001, "backward checkpoint seek at 0.5x matches sequential XYZ")
	var after_landing_ms: float = (float(landing_tick) + 0.5) * tick_ms
	controller.set_replay_speed(2.0)
	controller.play()
	controller._process((after_landing_ms - sample_ms) / 2000.0)
	controller.pause()
	check(absf(actor._model_holder.position.y) < 0.0001, "2x playback reached server landing")
	await process_frame
	await RenderingServer.frame_post_draw
	if output_dir != "":
		root.get_texture().get_image().save_png(output_dir.path_join("landing-%dx%d.png" % [size.x, size.y]))
	print("[PersistedAutonomousTraversal] checks=", checks, " failures=", failures, " resolution=", size, " checkpoint_tick=", checkpoint.tick, " landing_tick=", landing_tick)
	scene.free()
	quit(0 if failures.is_empty() else 1)
