extends SceneTree
## Actual offline viewport capture. Output paths must be explicit and unused.

func _initialize() -> void:
	call_deferred("_run")

func _argument(args: PackedStringArray, key: String, fallback: String) -> String:
	var index := args.find(key)
	return args[index + 1] if index >= 0 and index + 1 < args.size() else fallback

func _run() -> void:
	var args := OS.get_cmdline_user_args()
	var output := _argument(args, "--output", "")
	var case_id := _argument(args, "--case", "standard_20_60_5")
	var tick := float(_argument(args, "--tick", "20.5"))
	if output.is_empty() or FileAccess.file_exists(output) or FileAccess.file_exists(output + ".json") or DisplayServer.get_name() == "headless":
		push_error("Capture requires graphical driver and an unused explicit --output path")
		quit(2)
		return
	root.size = Vector2i(1440, 900)
	var scene: PackedScene = load("res://main.tscn")
	var viewer := scene.instantiate()
	root.add_child(viewer)
	await process_frame
	var loaded: Dictionary = viewer.call("load_case", case_id, _argument(args, "--fallback", ""))
	if not loaded.get("ok", false):
		push_error("Capture fixture load failed: " + str(loaded))
		quit(3)
		return
	viewer.call("set_playing", false)
	viewer.call("seek_tick", tick)
	viewer.call("set_overlay_enabled", _argument(args, "--overlay", "on") != "off")
	for frame in range(5):
		await process_frame
	await RenderingServer.frame_post_draw
	var picture := root.get_texture().get_image()
	if picture.is_empty() or picture.save_png(output) != OK:
		push_error("Capture image write failed")
		quit(4)
		return
	var snapshot: Dictionary = viewer.call("get_visual_snapshot")
	var file := FileAccess.open(output + ".json", FileAccess.WRITE)
	file.store_string(JSON.stringify(snapshot, "  "))
	file.close()
	var action_summary := {}
	for actor_id in snapshot.actions:
		var row: Dictionary = snapshot.actions[actor_id]
		action_summary[actor_id] = {"instance": row.instance_id, "clip": row.clip, "phase": row.phase, "fallback": row.fallback}
	print("HERO3D_CAPTURE " + JSON.stringify({"output": output, "case": case_id, "tick": tick,
		"size": [picture.get_width(), picture.get_height()], "error": snapshot.error,
		"actions": action_summary, "overlay": snapshot.overlay}))
	viewer.queue_free()
	await process_frame
	quit(0)
