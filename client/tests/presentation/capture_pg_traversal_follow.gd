extends SceneTree
## Presentation evidence from the same authenticated PG replay fixture.
## Uses only production scene, actor selection, follow and zoom controls.
func _initialize() -> void:
	call_deferred("_run")

func _run() -> void:
	var path := OS.get_environment("ARENA_TRAVERSAL_PACKAGE")
	var output_dir := OS.get_environment("ARENA_TRAVERSAL_CAPTURE_DIR")
	if path == "" or output_dir == "" or not FileAccess.file_exists(path):
		push_error("Missing persisted package or output directory")
		quit(2)
		return
	var raw: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(path))
	var size := Vector2i(1920, 1080) if "large" in OS.get_cmdline_user_args() else Vector2i(1366, 768)
	root.size = size
	root.get_node("AppState").set_replay_launch_payload({"data_source":"backend.replay_endpoints", "replay_inputs":raw})
	var scene: Node = load("res://scenes/debug/CombatReplayScene.tscn").instantiate()
	root.add_child(scene)
	for i in range(15):
		await process_frame
		await RenderingServer.frame_post_draw
		if not scene.get("_controller").get("_replay_package").is_empty(): break
	var controller: Variant = scene.get("_controller")
	controller.set_process(false)
	var package: Dictionary = controller._replay_package
	if package.is_empty():
		push_error("Production loader rejected persisted package")
		quit(1)
		return
	var start: Dictionary = {}
	var landed: Dictionary = {}
	for event: Dictionary in package.events:
		if event.event_type == "TRAVERSAL_START" and start.is_empty():
			start = event
		elif event.event_type == "TRAVERSAL_LANDED" and not start.is_empty() and event.actor_combatant_id == start.actor_combatant_id:
			landed = event
			break
	if start.is_empty() or landed.is_empty():
		push_error("Replay has no completed autonomous traversal")
		quit(1)
		return
	var actor_id := str(start.actor_combatant_id)
	var tick_ms: float = 1000.0 / float(package.manifest.tick_rate)
	var start_ms: float = float(start.tick) * tick_ms
	var landing_ms: float = float(landed.tick) * tick_ms
	var frames := {"takeoff": start_ms + 0.5 * tick_ms, "airborne": (start_ms + landing_ms) * 0.5, "landing": landing_ms}
	var label := Label.new()
	label.text = "SYNTHETIC FIXTURE  •  persisted server replay"
	label.position = Vector2(18, 12)
	label.add_theme_font_size_override("font_size", 18)
	label.add_theme_color_override("font_color", Color.WHITE)
	label.add_theme_color_override("font_shadow_color", Color.BLACK)
	label.add_theme_constant_override("shadow_offset_x", 2)
	label.add_theme_constant_override("shadow_offset_y", 2)
	root.add_child(label)
	DirAccess.make_dir_recursive_absolute(output_dir)
	var previous_ms := 0.0
	for name: String in ["takeoff", "airborne", "landing"]:
		var target_ms: float = frames[name]
		controller.set_replay_speed(1.0)
		controller.play()
		controller._process(maxf(0.0, target_ms - previous_ms) / 1000.0)
		controller.pause()
		previous_ms = target_ms
		controller._applier.select_combatant(actor_id)
		scene._on_combatant_selected(controller._applier.get_selected_combatant_snapshot())
		scene._on_camera_preset("follow")
		for i in range(40):
			scene._on_camera_zoom_in_pressed()
		for i in range(3):
			await process_frame
			await RenderingServer.frame_post_draw
		var view: Variant = controller._applier._combatants_by_id[actor_id].get_3d_visual()
		if view._hero_visual == null:
			push_error("Hero model unavailable")
			quit(1)
			return
		var target := output_dir.path_join("synthetic-follow-%s-%dx%d.png" % [name, size.x, size.y])
		var error := root.get_texture().get_image().save_png(target)
		if error != OK:
			push_error("Failed to save frame")
			quit(1)
			return
		print("[TraversalFollowFrame] phase=", name, " time_ms=", target_ms, " height_m=", view._model_holder.position.y, " path=", target)
	scene.free()
	label.free()
	quit(0)
