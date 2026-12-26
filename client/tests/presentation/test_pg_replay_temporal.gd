extends SceneTree
## Temporal presentation inspection of a persisted PG replay, no DB access.
## 90 consecutive rendered frames plus sampled full-resolution PNGs and raw
## frame/camera/actor data. It does not establish subjective absence of flicker.
var failures: Array[String] = []
func check(ok: bool, label: String) -> void:
	if not ok:
		failures.append(label)
		push_error(label)
func _initialize() -> void:
	call_deferred("_run")
func _run() -> void:
	var input_path := OS.get_environment("ARENA_REPLAY_PACKAGE_JSON")
	var out_dir := OS.get_environment("ARENA_REPLAY_TEMPORAL_DIR")
	if input_path.is_empty() or out_dir.is_empty() or not FileAccess.file_exists(input_path):
		push_error("Missing replay input or temporal output directory")
		quit(2)
		return
	var raw: Variant = JSON.parse_string(FileAccess.get_file_as_string(input_path))
	if not raw is Dictionary:
		quit(2)
		return
	var size := Vector2i(1920,1080) if "large" in OS.get_cmdline_user_args() else Vector2i(1366,768)
	root.size = size
	DirAccess.make_dir_recursive_absolute(out_dir)
	root.get_node("AppState").set_replay_launch_payload({"data_source":"backend.replay_endpoints", "replay_inputs":raw})
	var scene = load("res://scenes/debug/CombatReplayScene.tscn").instantiate()
	root.add_child(scene)
	for i in range(12):
		await process_frame
		await RenderingServer.frame_post_draw
		if not scene.get("_controller").get("_replay_package").is_empty(): break
	var controller: Variant = scene.get("_controller")
	var package: Dictionary = controller._replay_package
	check(not package.is_empty(), "persisted production replay loaded")
	if package.is_empty():
		quit(1)
		return
	# The replay package can be populated before the deferred loading-overlay
	# handoff finishes and installs the final scene camera.
	for i in range(3):
		await process_frame
		await RenderingServer.frame_post_draw
	var selected := -1
	for i in range(package.events.size()):
		if package.events[i].get("event_type") == "MOVE" and int(package.events[i].get("tick", 0)) > 0:
			selected = i
			break
	check(selected >= 0, "persisted replay includes motion")
	if selected < 0:
		quit(1)
		return
	controller.seek_to_event_index(selected)
	var speed_text := OS.get_environment("ARENA_REPLAY_TEMPORAL_SPEED")
	var replay_speed := float(speed_text) if speed_text.is_valid_float() else 1.0
	controller.set_replay_speed(replay_speed)
	controller.play()
	var arena: Variant = scene.get("_arena_3d")
	var viewport: SubViewport = scene.get("_arena_viewport")
	var camera := viewport.get_camera_3d()
	check(camera != null, "camera available")
	if camera == null:
		quit(1)
		return
	var camera_id := camera.get_instance_id()
	var previous_camera: Transform3D = camera.global_transform
	var viewport_id := viewport.get_instance_id()
	var root_size := root.size
	var actor_count: int = controller._applier._combatants_by_id.size()
	var frames: Array[Dictionary] = []
	var start_us := Time.get_ticks_usec()
	var last_us := start_us
	var first_draw: int = Engine.get_frames_drawn()
	var actor_positions: Dictionary = {}
	var max_speed_m_per_ms: Dictionary = {}
	for event: Dictionary in package.events:
		if event.get("event_type") != "MOVE": continue
		var payload: Dictionary = event.get("payload", {})
		if not payload.has("from") or not payload.has("to"): continue
		var a := Vector2(float(payload.from.get("x", 0)), float(payload.from.get("z", 0)))
		var b := Vector2(float(payload.to.get("x", 0)), float(payload.to.get("z", 0)))
		var event_duration := maxf(50.0, float(payload.get("movement_duration_ms", 100.0)))
		var identifier := str(event.get("actor_combatant_id", ""))
		max_speed_m_per_ms[identifier] = maxf(float(max_speed_m_per_ms.get(identifier, 0.0)), a.distance_to(b) / 100.0 / event_duration)
	var previous_replay_ms := float(controller._playback_time_ms)
	var actor_motion_samples := 0
	var action_movement_samples := 0
	var png_samples: Array[int] = [0,15,30,45,60,75,89]
	for i in range(90):
		await process_frame
		await RenderingServer.frame_post_draw
		var now_us := Time.get_ticks_usec()
		var active_camera := viewport.get_camera_3d()
		var current_actor_count: int = controller._applier._combatants_by_id.size()
		check(is_instance_valid(viewport) and viewport.get_instance_id() == viewport_id and root.size == root_size, "stable viewport frame %d" % i)
		check(active_camera != null and active_camera.get_instance_id() == camera_id, "stable camera identity frame %d" % i)
		check(current_actor_count == actor_count, "stable actor count frame %d" % i)
		var actors: Array[Dictionary] = []
		for id: Variant in controller._applier._combatants_by_id.keys():
			var entity: Variant = controller._applier._combatants_by_id[id]
			var view: Variant = entity.get_3d_visual()
			if view == null: continue
			var position_value: Vector3 = view.global_position
			var displacement := 0.0
			var permitted := 0.0
			if actor_positions.has(id):
				displacement = position_value.distance_to(actor_positions[id])
				if displacement > 0.0001: actor_motion_samples += 1
				var elapsed_replay_ms := maxf(0.0, float(controller._playback_time_ms) - previous_replay_ms)
				# Upper bound comes from fastest persisted authoritative MOVE; the
				# 8 cm tolerance covers centimetre rounding across tick boundaries.
				permitted = float(max_speed_m_per_ms.get(str(id), 0.0)) * elapsed_replay_ms + 0.08
				check(displacement <= permitted, "actor discontinuity frame %d id %s (%.3fm > %.3fm)" % [i, str(id), displacement, permitted])
			if view._current_logical_action in ["move", "run"]: action_movement_samples += 1
			actor_positions[id] = position_value
			actors.append({"id":str(id),"position":[position_value.x,position_value.y,position_value.z],"action":str(view._current_logical_action),"displacement_m":displacement,"permitted_m":permitted})
		var transform: Transform3D = camera.global_transform
		var elapsed_real_seconds := float(now_us - last_us) / 1000000.0
		var camera_displacement := previous_camera.origin.distance_to(transform.origin)
		var camera_rotation := rad_to_deg(previous_camera.basis.get_rotation_quaternion().angle_to(transform.basis.get_rotation_quaternion()))
		# The scene clamps automatic travel to 14m/s and 45deg/s. Tolerances
		# account for frame/timestamp sampling and float precision.
		var camera_distance_limit := 14.0 * elapsed_real_seconds + 0.12
		var camera_rotation_limit := 45.0 * elapsed_real_seconds + 0.6
		check(camera_displacement <= camera_distance_limit, "camera translation discontinuity frame %d: %.2fm > %.2fm" % [i, camera_displacement, camera_distance_limit])
		check(camera_rotation <= camera_rotation_limit, "camera rotation discontinuity frame %d: %.2fdeg > %.2fdeg" % [i, camera_rotation, camera_rotation_limit])
		check(transform.origin.y >= 6.25, "camera remains above authored perimeter frame %d" % i)
		frames.append({"index":i,"draw":Engine.get_frames_drawn(),"elapsed_us":now_us-start_us,"interval_us":now_us-last_us,"replay_ms":float(controller._playback_time_ms),"event_count":int(controller._applied_event_count),"root_size":[root.size.x,root.size.y],"arena_viewport_size":[viewport.size.x,viewport.size.y],"camera_id":camera_id,"camera_origin":[transform.origin.x,transform.origin.y,transform.origin.z],"camera_basis":[transform.basis.x.x,transform.basis.x.y,transform.basis.x.z,transform.basis.y.x,transform.basis.y.y,transform.basis.y.z,transform.basis.z.x,transform.basis.z.y,transform.basis.z.z],"camera_displacement_m":camera_displacement,"camera_limit_m":camera_distance_limit,"camera_rotation_deg":camera_rotation,"camera_rotation_limit_deg":camera_rotation_limit,"actor_count":current_actor_count,"actors":actors})
		if i in png_samples:
			var image := root.get_texture().get_image()
			check(image.save_png(out_dir.path_join("frame-%03d.png" % i)) == OK, "frame image saved %d" % i)
		last_us = now_us
		previous_camera = transform
		previous_replay_ms = float(controller._playback_time_ms)
	controller.pause()
	check(Engine.get_frames_drawn() - first_draw >= 90, "90 distinct rendered frames")
	check(actor_motion_samples > 0 and action_movement_samples > 0, "recorded actors move during sampled frames")
	# Seven chronological full-resolution samples remain alongside a compact
	# contact sheet for human review; the sheet is not a video.
	var sheet := Image.create(1278, 720, false, Image.FORMAT_RGBA8)
	sheet.fill(Color(0.03, 0.03, 0.03))
	for j in range(png_samples.size()):
		var frame_image := Image.load_from_file(out_dir.path_join("frame-%03d.png" % png_samples[j]))
		if frame_image == null:
			check(false, "contact-sheet source frame %d" % j)
			continue
		frame_image.convert(Image.FORMAT_RGBA8)
		frame_image.resize(426, 240, Image.INTERPOLATE_LANCZOS)
		sheet.blit_rect(frame_image, Rect2i(0, 0, 426, 240), Vector2i((j % 3) * 426, int(j / 3) * 240))
	check(sheet.save_png(out_dir.path_join("contact-sheet.png")) == OK, "contact sheet saved")
	var report := {"scope":"persisted PostgreSQL replay, production scene; sampled 90 rendered frames, not OS video", "arena_id":str(package.manifest.arena_id),"resolution":[size.x,size.y],"replay_speed":replay_speed,"frames":frames,"actor_motion_samples":actor_motion_samples,"movement_action_samples":action_movement_samples,"failures":failures}
	var file := FileAccess.open(out_dir.path_join("temporal-frames.json"), FileAccess.WRITE)
	if file == null:
		push_error("Cannot write temporal report")
		quit(2)
		return
	file.store_string(JSON.stringify(report,"\t"))
	file.close()
	print("PG_TEMPORAL_TEST map=",package.manifest.arena_id," size=",size," speed=",replay_speed," frames=",frames.size()," moving_samples=",actor_motion_samples," failures=",failures)
	quit(0 if failures.is_empty() else 1)
