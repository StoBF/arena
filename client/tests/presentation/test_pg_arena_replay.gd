extends SceneTree
## Production ReplayLoader -> CombatReplayScene -> Controller, using an actual
## persisted PostgreSQL replay supplied by ARENA_REPLAY_PACKAGE_JSON.
## No synthetic battle data and no server or DB writes.
var failures: Array[String] = []
var checks := 0
func check(condition: bool, description: String) -> void:
	checks += 1
	if not condition:
		failures.append(description)
		push_error(description)
func _initialize() -> void:
	call_deferred("_run")
func _run() -> void:
	var path := OS.get_environment("ARENA_REPLAY_PACKAGE_JSON")
	if path.is_empty() or not FileAccess.file_exists(path):
		push_error("Missing ARENA_REPLAY_PACKAGE_JSON")
		quit(2)
		return
	var raw: Variant = JSON.parse_string(FileAccess.get_file_as_string(path))
	if not raw is Dictionary:
		push_error("Invalid replay JSON")
		quit(2)
		return
	var input: Dictionary = raw
	var size := Vector2i(1920, 1080) if "large" in OS.get_cmdline_user_args() else Vector2i(1366, 768)
	root.size = size
	root.get_node("AppState").set_replay_launch_payload({"data_source":"backend.replay_endpoints", "replay_inputs":input})
	var scene = load("res://scenes/debug/CombatReplayScene.tscn").instantiate()
	root.add_child(scene)
	for i in range(12):
		await process_frame
		await RenderingServer.frame_post_draw
		if not scene.get("_controller").get("_replay_package").is_empty(): break
	var controller: Variant = scene.get("_controller")
	controller.set_process(false)
	var package: Dictionary = controller._replay_package
	check(not package.is_empty(), "production replay loaded")
	if package.is_empty():
		print("PG_ARENA_REPLAY_TEST checks=", checks, " failures=", failures)
		quit(1)
		return
	var manifest: Dictionary = package.manifest
	var initial: Dictionary = package.initial_state
	var arena: Variant = scene.get("_arena_3d")
	check(manifest.arena_id == initial.arena_id and manifest.arena_version == initial.arena_version and manifest.arena_checksum == initial.arena_checksum, "frozen identity matches initial state")
	check(arena.get_arena_id() == str(manifest.arena_id) and arena.validate_against_manifest(manifest), "production scene matches frozen arena")
	var registry := preload("res://scripts/combat_replay/CombatArenaRegistry.gd").new()
	var definition: Dictionary = registry.load_local_arena_definition(manifest.arena_id).definition
	check(arena.get_node("Visuals/CanonicalSolidVisuals").get_child_count() == definition.obstacles.size() * 2, "all solids and in-footprint trim present")
	for item: Dictionary in definition.obstacles:
		var solid := arena.get_node("Visuals/CanonicalSolidVisuals").get_node_or_null(NodePath(str(item.id))) as MeshInstance3D
		check(solid != null, "solid exists %s" % str(item.id))
		if solid != null:
			var box: BoxMesh = solid.mesh
			check(is_equal_approx(solid.position.x, (float(item.min_x) + float(item.max_x)) / 200.0) and is_equal_approx(solid.position.z, (float(item.min_z) + float(item.max_z)) / 200.0) and is_equal_approx(box.size.x, (float(item.max_x) - float(item.min_x)) / 100.0) and is_equal_approx(box.size.z, (float(item.max_z) - float(item.min_z)) / 100.0), "solid geometry aligned %s" % str(item.id))
	var event_index := -1
	for i in range(package.events.size()):
		var event: Dictionary = package.events[i]
		if event.get("event_type") == "MOVE" and int(event.get("tick", 0)) > 0 and event.get("payload", {}).has("from") and event.get("payload", {}).has("to"):
			event_index = i
			break
	check(event_index >= 0, "persisted replay contains MOVE")
	if event_index >= 0:
		var event: Dictionary = package.events[event_index]
		var payload: Dictionary = event.payload
		var actor_id := str(event.actor_combatant_id)
		var src := Vector2(float(payload.from.x), float(payload.from.z))
		var dst := Vector2(float(payload.to.x), float(payload.to.z))
		var duration := float(payload.get("movement_duration_ms", 100.0))
		controller.seek_to_event_index(event_index)
		var applier: Variant = controller._applier
		var view: Variant = applier._combatants_by_id[actor_id].get_3d_visual()
		var start: Vector2 = view.get_render_position_cm(float(event.time_ms))
		check(start.distance_to(src) < 0.01, "MOVE starts at authoritative segment origin")
		controller.set_replay_speed(0.5)
		controller.play()
		controller._process(duration / 1000.0)
		controller.pause()
		var halfway: Vector2 = view.get_render_position_cm(float(controller._playback_time_ms))
		check(halfway.distance_to(src.lerp(dst, 0.5)) < 0.05, "0.5x midpoint follows exact authoritative segment")
		var paused_at: float = controller._playback_time_ms
		controller._process(0.25)
		check(is_equal_approx(controller._playback_time_ms, paused_at) and view.get_render_position_cm(paused_at).distance_to(halfway) < 0.01, "paused replay time and position stay still")
		controller.seek_to_event_index(event_index + mini(30, package.events.size() - event_index - 1))
		controller.seek_to_event_index(event_index)
		applier = controller._applier
		view = applier._combatants_by_id[actor_id].get_3d_visual()
		check(view.get_render_position_cm(float(event.time_ms)).distance_to(src) < 0.01, "backwards seek restores MOVE origin")
		controller.set_replay_speed(2.0)
		controller.play()
		controller._process(duration / 4000.0)
		controller.pause()
		view = controller._applier._combatants_by_id[actor_id].get_3d_visual()
		check(view.get_render_position_cm(float(controller._playback_time_ms)).distance_to(halfway) < 0.05, "2x and 0.5x agree at equal replay time")
		var camera := arena.get_node("CameraRig/Pivot/SpringArm3D/Camera3D") as Camera3D
		var camera_transform := camera.global_transform
		var actor_transform: Transform3D = view.global_transform
		for i in range(6):
			await process_frame
			await physics_frame
			await RenderingServer.frame_post_draw
			check(camera.global_transform.is_equal_approx(camera_transform), "paused camera stable frame %d" % i)
			check(view.global_transform.is_equal_approx(actor_transform), "paused actor stable frame %d" % i)
		var out_dir := OS.get_environment("ARENA_REPLAY_OUT_DIR")
		if not out_dir.is_empty():
			DirAccess.make_dir_recursive_absolute(out_dir)
			var image := root.get_texture().get_image()
			check(image.save_png(out_dir.path_join("pg-replay-%s-%dx%d.png" % [manifest.arena_id,size.x,size.y])) == OK, "persisted replay screenshot saved")
		print("PG_REPLAY_MOVE actor=",actor_id," event_index=",event_index," tick=",event.tick," from=",src," to=",dst," midpoint=",halfway)
	print("PG_ARENA_REPLAY_TEST map=",manifest.arena_id," events=",package.events.size()," checkpoints=",package.checkpoints.size()," checks=",checks," failures=",failures)
	quit(0 if failures.is_empty() else 1)
