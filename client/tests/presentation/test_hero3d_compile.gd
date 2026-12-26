extends SceneTree

func _initialize() -> void:
	call_deferred("_run")

func _run() -> void:
	var scene: PackedScene = load("res://scenes/presentation/Hero3D.tscn") as PackedScene
	if scene == null:
		push_error("Hero3D scene missing")
		quit(1)
		return
	var node: Node = scene.instantiate()
	get_root().add_child(node)
	await process_frame
	var status: Dictionary = node.call("get_presentation_status")
	if float(status.get("effective_scale", 0.0)) <= 0.0:
		push_error("invalid presentation scale")
		quit(1)
		return
	print("[Hero3DCompile] PASS status=%s" % JSON.stringify(status))
	node.free()
	quit(0)
