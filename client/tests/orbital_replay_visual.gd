extends SceneTree
## Rendered, sampled saved replay check. Does not connect to a database.
var errors: Array[String] = []
var notes: Array[Dictionary] = []

func _initialize() -> void:
	_run.call_deferred()

func _check(value: bool, label: String) -> void:
	if not value:
		errors.append(label)
		push_error(label)

func _frames(count: int = 3) -> void:
	for i in range(count):
		await process_frame
		await RenderingServer.frame_post_draw

func _capture(path: String, label: String, controller: Node) -> void:
	await _frames()
	var img := root.get_texture().get_image()
	_check(img != null and img.save_png(path.path_join(label + ".png")) == OK, "capture " + label)
	notes.append({"label": label, "window": [root.size.x, root.size.y], "time_ms": controller._playback_time_ms, "applied_events": controller._applied_event_count, "playing": controller._is_playing, "speed": controller._replay_speed})

func _run() -> void:
	var input_path := OS.get_environment("ORBITAL_REPLAY_INPUT")
	var output_dir := OS.get_environment("ORBITAL_REPLAY_OUTPUT")
	if input_path.is_empty() or output_dir.is_empty() or not FileAccess.file_exists(input_path):
		push_error("Missing saved replay input/output")
		quit(2)
		return
	DirAccess.make_dir_recursive_absolute(output_dir)
	var raw: Variant = JSON.parse_string(FileAccess.get_file_as_string(input_path))
	if not raw is Dictionary:
		push_error("Saved replay input is not a dictionary")
		quit(2)
		return
	root.size = Vector2i(1366, 768)
	root.get_node("AppState").set_replay_launch_payload({"data_source":"backend.replay_endpoints", "replay_inputs":raw})
	var scene: Node = load("res://scenes/debug/CombatReplayScene.tscn").instantiate()
	root.add_child(scene)
	await _frames(15)
	var controller: Node = scene.get("_controller")
	var package: Dictionary = controller._replay_package
	_check(not package.is_empty(), "production replay loaded")
	if package.is_empty():
		quit(1)
		return
	var count: int = package.events.size()
	_check(count > 20, "representative saved events present")
	var viewport: SubViewport = scene.get("_arena_viewport")
	var view_id := viewport.get_instance_id()
	await _capture(output_dir, "01-initial-1366", controller)
	controller.seek_to_event_index(int(count * 0.25))
	await _capture(output_dir, "02-quarter-1366", controller)
	for speed: float in [0.5, 1.0, 2.0, 4.0]:
		controller.set_replay_speed(speed)
		var before: float = controller._playback_time_ms
		controller.play()
		await create_timer(0.6).timeout
		controller.pause()
		var paused: float = controller._playback_time_ms
		_check(paused > before, "play advances at %s" % speed)
		await create_timer(0.2).timeout
		_check(is_equal_approx(paused, controller._playback_time_ms), "pause holds at %s" % speed)
		_check(viewport.get_instance_id() == view_id, "viewport retained at %s" % speed)
		await _capture(output_dir, "03-speed-%s-paused" % str(speed).replace(".", "_"), controller)
	controller.seek_to_event_index(int(count * 0.75))
	await _capture(output_dir, "04-three-quarter", controller)
	var later: int = controller._applied_event_count
	controller.seek_to_event_index(int(count * 0.1))
	_check(controller._applied_event_count < later, "backward seek rewinds events")
	await _capture(output_dir, "05-rewound", controller)
	root.size = Vector2i(1920, 1080)
	await _frames(8)
	_check(root.size == Vector2i(1920, 1080), "resized to 1920x1080")
	_check(viewport.get_instance_id() == view_id, "resize preserves 3D viewport")
	await _capture(output_dir, "06-resized-1920", controller)
	controller.reset_replay()
	_check(controller._applied_event_count == 0 and controller._playback_time_ms == 0.0, "reset rewinds")
	await _capture(output_dir, "07-reset-1920", controller)
	var file := FileAccess.open(output_dir.path_join("result.json"), FileAccess.WRITE)
	file.store_string(JSON.stringify({"scope":"Saved production-worker replay, production scene; sampled short intervals, not full-duration or manual authenticated route", "events":count, "participants":package.initial_state.participants.size(), "samples":notes, "errors":errors}, "  "))
	file.close()
	print("ORBITAL_REPLAY_SAMPLED events=", count, " errors=", errors)
	scene.queue_free()
	await process_frame
	quit(0 if errors.is_empty() else 1)
