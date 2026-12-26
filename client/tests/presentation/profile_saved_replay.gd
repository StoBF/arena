extends SceneTree
## Render the same retained canonical raid package; never submit gameplay.
const Language := preload("res://scripts/arena/ArenaText.gd")
var failures: Array[String] = []

func check(value: bool, message: String) -> void:
	if not value:
		failures.append(message)
		push_error(message)

func _initialize() -> void:
	call_deferred("_run")

func _run() -> void:
	var config: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(OS.get_environment("ARENA_REPLAY_PROFILE_CONFIG")))
	Language.set_locale(config.locale)
	var legacy_script: Script
	if config.get("baseline", false):
		legacy_script = load(str(config.legacy_script)) as Script
		check(legacy_script != null, "baseline source loads")
		legacy_script.take_over_path("res://scripts/presentation/Hero3D.gd")
	var package: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(config.package))
	root.get_node("AppState").set_replay_launch_payload({"data_source": "raid-v2-canonical", "replay_package": package})
	await process_frame
	await RenderingServer.frame_post_draw
	var started := Time.get_ticks_usec()
	var scene := load("res://scenes/debug/CombatReplayScene.tscn") as PackedScene
	var loaded := Time.get_ticks_usec()
	var replay := scene.instantiate()
	var instantiated := Time.get_ticks_usec()
	root.add_child(replay)
	var added := Time.get_ticks_usec()
	await process_frame
	await RenderingServer.frame_post_draw
	var loading_notice_ms := (Time.get_ticks_usec() - started) / 1000.0
	check(replay.has_node("ReplayLoadingCover"), "loading notice is drawn before 3D preparation")
	root.get_texture().get_image().save_png(str(config.output) + "/loading.png")
	var setup_frames: Array[float] = []
	var render_waits: Array[float] = []
	for frame in range(2):
		var frame_started := Time.get_ticks_usec()
		await process_frame
		setup_frames.append((Time.get_ticks_usec() - frame_started) / 1000.0)
		var render_started := Time.get_ticks_usec()
		await RenderingServer.frame_post_draw
		render_waits.append((Time.get_ticks_usec() - render_started) / 1000.0)
	while replay.has_node("ReplayLoadingCover"):
		await process_frame
	await RenderingServer.frame_post_draw
	var first_draw_ms := (Time.get_ticks_usec() - started) / 1000.0
	var controller: Node = replay._controller
	controller.pause()
	for frame in range(5):
		await process_frame
	var actors: Node = controller._applier._combatant_root_3d
	check(actors.get_child_count() == 3, "exactly three canonical participants")
	var viewport: SubViewport = replay._arena_viewport
	var size_before := viewport.size
	var camera := viewport.get_camera_3d()
	var pose_before := camera.global_transform
	var frames: Array[float] = []
	for frame in range(90):
		var start := Time.get_ticks_usec()
		await process_frame
		frames.append((Time.get_ticks_usec() - start) / 1000.0)
		check(viewport.size == size_before and camera.global_transform.is_equal_approx(pose_before), "stable paused camera/viewport")
	var timeline: HSlider = replay._debug_panel._timeline
	for seconds in [8.0, 1.0, 0.0, 8.0]:
		timeline.drag_started.emit()
		timeline.set_value_no_signal(seconds)
		timeline.drag_ended.emit(true)
		await process_frame
		check(actors.get_child_count() == 3, "seek retains exactly three actors")
	await RenderingServer.frame_post_draw
	root.get_texture().get_image().save_png(str(config.output) + "/replay.png")
	replay._debug_panel._reset_btn.pressed.emit()
	await process_frame
	check(controller._playback_time_ms == 0.0 and actors.get_child_count() == 3, "normal Restart resets replay")
	frames.sort()
	var result := {"locale": config.locale, "resolution": config.resolution, "baseline": config.get("baseline", false),
		"scene_load_ms": (loaded - started) / 1000.0, "instantiate_ms": (instantiated - loaded) / 1000.0,
		"ready_ms": (added - instantiated) / 1000.0, "setup_frames_ms": setup_frames,
		"render_waits_ms": render_waits,
		"loading_notice_ms": loading_notice_ms,
		"first_presented_ms": first_draw_ms, "p50_ms": frames[45], "p95_ms": frames[85],
		"frames": 90, "actors": actors.get_child_count(), "failures": failures,
		"video_bytes": Performance.get_monitor(Performance.RENDER_VIDEO_MEM_USED),
		"texture_bytes": Performance.get_monitor(Performance.RENDER_TEXTURE_MEM_USED)}
	var file := FileAccess.open(str(config.output) + "/result.json", FileAccess.WRITE)
	file.store_string(JSON.stringify(result, "\t"))
	file.close()
	print("[SavedReplayProfile] ", JSON.stringify(result))
	replay.free()
	await process_frame
	quit(0 if failures.is_empty() else 1)
