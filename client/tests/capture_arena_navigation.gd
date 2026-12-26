extends SceneTree
const OUT = "res://../artifacts/arena-distinct/rendered/"
func _initialize() -> void:
	call_deferred("_run")
func _run() -> void:
	var size := Vector2i(1920, 1080) if "large" in OS.get_cmdline_user_args() else Vector2i(1366, 768)
	root.size = size
	preload("res://scripts/arena/ArenaText.gd").locale = "uk"
	var scene = load("res://scenes/arena/ArenaScene.tscn").instantiate()
	root.add_child(scene)
	await process_frame
	await process_frame
	await RenderingServer.frame_post_draw
	var path := OUT + "mode-navigation-%dx%d.png" % [size.x, size.y]
	var error := root.get_texture().get_image().save_png(path)
	assert(error == OK)
	print("UI_CAPTURE_OK %s" % path)
	quit()
