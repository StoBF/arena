extends SceneTree
## Explicit offline visual inspection helper; writes only a requested new PNG.

func _initialize() -> void:
	call_deferred("_run")


func _run() -> void:
	var args := OS.get_cmdline_user_args()
	var output := _argument(args, "--output", "")
	var case_id := _argument(args, "--case", "standard_20_60_5")
	var tick := float(_argument(args, "--tick", "25"))
	if output.is_empty() or FileAccess.file_exists(output):
		push_error("Capture requires an unused explicit --output PNG path")
		quit(2)
		return
	if DisplayServer.get_name() == "headless":
		push_error("Rendering capture requires the existing graphical driver")
		quit(2)
		return
	root.size = Vector2i(1440, 900)
	var scene: PackedScene = load("res://main.tscn")
	var viewer := scene.instantiate()
	root.add_child(viewer)
	await process_frame
	viewer.call("load_case", case_id)
	viewer.call("set_playing", false)
	viewer.call("seek_tick", tick)
	for frame in range(5):
		await process_frame
	await RenderingServer.frame_post_draw
	var picture := root.get_texture().get_image()
	if picture.is_empty() or picture.save_png(output) != OK:
		push_error("Viewport capture failed")
		quit(3)
		return
	var snapshot: Dictionary = viewer.call("get_visual_snapshot")
	var file := FileAccess.open(output + ".json", FileAccess.WRITE)
	file.store_string(JSON.stringify(snapshot, "  "))
	file.close()
	print("HP_LINK_CAPTURE " + JSON.stringify({"case": case_id, "tick": tick, "output": output,
		"size": [picture.get_width(), picture.get_height()], "snapshot": snapshot}))
	viewer.queue_free()
	await process_frame
	quit(0)


func _argument(args: PackedStringArray, key: String, fallback: String) -> String:
	var index := args.find(key)
	if index >= 0 and index + 1 < args.size():
		return args[index + 1]
	return fallback
