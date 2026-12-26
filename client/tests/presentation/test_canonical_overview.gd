extends SceneTree
## Production replay load and overview, with a synthetic or persisted package.
var failures: Array[String] = []
func check(ok: bool, message: String) -> void:
	if not ok:
		failures.append(message)
		push_error(message)
func _initialize() -> void:
	call_deferred("_run")
func _run() -> void:
	var path := OS.get_environment("ARENA_REPLAY_PACKAGE_JSON")
	var raw: Variant = JSON.parse_string(FileAccess.get_file_as_string(path))
	if not raw is Dictionary:
		quit(2)
		return
	root.size = Vector2i(1920, 1080) if "large" in OS.get_cmdline_user_args() else Vector2i(1366, 768)
	root.get_node("AppState").set_replay_launch_payload({"data_source":"backend.replay_endpoints", "replay_inputs":raw})
	var scene = load("res://scenes/debug/CombatReplayScene.tscn").instantiate()
	root.add_child(scene)
	for i in range(12):
		await process_frame
		await RenderingServer.frame_post_draw
		if not scene.get("_controller").get("_replay_package").is_empty(): break
	var controller: Variant = scene.get("_controller")
	var package: Dictionary = controller._replay_package
	check(not package.is_empty(), "replay loaded")
	if package.is_empty():
		quit(1)
		return
	# The package becomes available a frame before the loading overlay clears.
	for i in range(3):
		await process_frame
		await RenderingServer.frame_post_draw
	var arena: Variant = scene.get("_arena_3d")
	var definition: Dictionary = preload("res://scripts/combat_replay/CombatArenaRegistry.gd").new().load_local_arena_definition(package.manifest.arena_id).definition
	var camera := arena.get_node("CameraRig/Pivot/SpringArm3D/Camera3D") as Camera3D
	for stage in ["initial", "overview"]:
		if stage == "overview":
			var before_zoom: float = arena.camera_distance
			arena.zoom_camera(-5.0)
			check(is_equal_approx(arena.camera_distance, maxf(before_zoom - 5.0, arena.min_distance)), "zoom remains continuous from overview")
			scene._on_camera_reset_pressed()
			await process_frame
			await RenderingServer.frame_post_draw
		var viewport_size: Vector2 = camera.get_viewport().size
		var viewport_container := camera.get_viewport().get_parent() as Control
		var surface: Control = scene.get("_arena_surface")
		var panel_a := surface.get_node("TeamAHealthPanel") as Control
		var panel_b := surface.get_node("TeamBHealthPanel") as Control
		var left_edge: float = panel_a.get_global_rect().end.x - viewport_container.global_position.x
		var right_edge: float = panel_b.get_global_rect().position.x - viewport_container.global_position.x
		var safe := Rect2(Vector2(maxf(viewport_size.x * 0.075, left_edge), viewport_size.y * 0.075), Vector2(minf(viewport_size.x * 0.925, right_edge) - maxf(viewport_size.x * 0.075, left_edge), viewport_size.y * 0.85))
		for x in [float(definition.bounds.min_x) / 100.0, float(definition.bounds.max_x) / 100.0]:
			for z in [float(definition.bounds.min_z) / 100.0, float(definition.bounds.max_z) / 100.0]:
				for y in [0.0, 4.0]:
					var point := Vector3(x, y, z)
					check(not camera.is_position_behind(point) and safe.has_point(camera.unproject_position(point)), "%s camera crops %s" % [stage, point])
		for id: Variant in controller._applier._combatants_by_id:
			var view: Variant = controller._applier._combatants_by_id[id].get_3d_visual()
			if view == null: continue
			for height in [0.0, 4.0]:
				var screen_point: Vector2 = camera.unproject_position(view.global_position + Vector3(0, height, 0)) + viewport_container.global_position
				check(not panel_a.get_global_rect().has_point(screen_point) and not panel_b.get_global_rect().has_point(screen_point), "%s actor %s occluded by HUD" % [stage, str(id)])
		var out_dir := OS.get_environment("ARENA_REPLAY_OUT_DIR")
		if not out_dir.is_empty():
			DirAccess.make_dir_recursive_absolute(out_dir)
			check(root.get_texture().get_image().save_png(out_dir.path_join("overview-%s-%s-%dx%d.png" % [package.manifest.arena_id, stage, root.size.x, root.size.y])) == OK, "screenshot saved")
		print("OVERVIEW_STAGE stage=", stage, " map=", package.manifest.arena_id, " viewport=", viewport_size, " camera=", camera.global_position, " distance=", arena.camera_distance)
	print("CANONICAL_OVERVIEW_TEST map=", package.manifest.arena_id, " checks=16 failures=", failures)
	quit(0 if failures.is_empty() else 1)
