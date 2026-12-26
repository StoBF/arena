extends SceneTree

func _initialize() -> void:
	call_deferred("_run")

func _run() -> void:
	var scene: PackedScene = load("res://tests/presentation/ReplayPresentationValidation.tscn") as PackedScene
	if scene == null:
		push_error("validation scene missing")
		quit(1)
		return
	var node: Node = scene.instantiate()
	get_root().add_child(node)
	await process_frame
	await process_frame
	var diagnostic: Label = node.get_node_or_null("Diagnostic") as Label
	if diagnostic == null or diagnostic.text.is_empty():
		push_error("validation diagnostic missing")
		quit(1)
		return
	print("[ReplayPresentationValidation] PASS\n%s" % diagnostic.text)
	node.free()
	quit(0)
