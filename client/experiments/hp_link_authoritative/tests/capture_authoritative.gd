extends SceneTree
## Capture the actual isolated viewport and its corresponding read-only state.

func _initialize() -> void:
	_run.call_deferred()

func _argument(args: PackedStringArray, key: String, fallback: String) -> String:
	var index := args.find(key)
	return args[index + 1] if index >= 0 and index + 1 < args.size() else fallback

func _has_rendered_content(picture: Image) -> bool:
	if picture.is_empty():
		return false
	# A hidden GL window can expose a cleared viewport before its first real
	# draw. Check actual pixels, then wait for another draw; never manufacture one.
	var reference := picture.get_pixel(0, 0)
	var different := 0
	for y in range(12):
		for x in range(16):
			var pixel := picture.get_pixel(x * (picture.get_width() - 1) / 15, y * (picture.get_height() - 1) / 11)
			if absf(pixel.r - reference.r) + absf(pixel.g - reference.g) + absf(pixel.b - reference.b) > 0.08:
				different += 1
	return different >= 16

func _run() -> void:
	var args := OS.get_cmdline_user_args()
	var output := _argument(args, "--output", "")
	var recording := _argument(args, "--recording", "res://fixtures/authoritative_encounter.json")
	var tick := float(_argument(args, "--tick", "10.5"))
	if output.is_empty() or FileAccess.file_exists(output) or FileAccess.file_exists(output + ".json") or DisplayServer.get_name() == "headless":
		push_error("Capture requires graphical driver and unused explicit --output path")
		quit(2)
		return
	root.size = Vector2i(1440, 900)
	var scene: PackedScene = load("res://main.tscn")
	var viewer := scene.instantiate()
	root.add_child(viewer)
	await process_frame
	var loaded: Dictionary = viewer.call("load_recording", recording)
	if not loaded.get("ok", false):
		push_error("Authoritative recording rejected: " + str(loaded))
		quit(3)
		return
	viewer.call("set_playing", false)
	viewer.call("seek_tick", tick)
	viewer.call("set_overlay_enabled", _argument(args, "--overlay", "on") != "off")
	for frame in range(5):
		await process_frame
	var picture: Image
	var capture_attempts := 0
	for attempt in range(120):
		await process_frame
		await RenderingServer.frame_post_draw
		picture = root.get_texture().get_image()
		capture_attempts += 1
		if _has_rendered_content(picture):
			break
	if picture == null or not _has_rendered_content(picture) or picture.save_png(output) != OK:
		push_error("Capture image write failed")
		quit(4)
		return
	var snapshot: Dictionary = viewer.call("get_visual_snapshot")
	var file := FileAccess.open(output + ".json", FileAccess.WRITE)
	file.store_string(JSON.stringify(snapshot, "  ", true, true))
	file.close()
	var actions := {}
	for actor_id in snapshot.actions:
		var row: Dictionary = snapshot.actions[actor_id]
		actions[actor_id] = {"instance": row.instance_id, "clip": row.clip, "phase": row.phase, "fallback": row.fallback}
	print("AUTHORITATIVE_CAPTURE " + JSON.stringify({"output": output, "tick": tick, "render_attempts": capture_attempts,
		"size": [picture.get_width(), picture.get_height()], "validated": snapshot.validated,
		"battle_uuid": snapshot.battle_uuid, "actions": actions, "overlay": snapshot.overlay}))
	viewer.queue_free()
	await process_frame
	quit(0)
