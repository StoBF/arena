extends SceneTree

const ValidationScene := preload("res://tests/presentation/ReplayPresentationValidation.tscn")

func _initialize() -> void:
	call_deferred("_run")

func _run() -> void:
	var validation: Node = ValidationScene.instantiate()
	get_root().add_child(validation)
	for _index: int in range(30):
		await process_frame
	var hero: Node = validation.get("_hero") as Node
	var model: Node3D = hero.get_node_or_null("ModelPivot/ModelHolder/Model") as Node3D
	var player: AnimationPlayer = model.get_node_or_null("AnimationPlayer") as AnimationPlayer
	print("[InteractiveFrameCapture] animation_position=%.3f model_scale=%s" % [player.current_animation_position if player != null else -1.0, str(model.scale)])
	var output_path: String = OS.get_environment("INTERACTIVE_CAPTURE_PATH")
	if output_path != "":
		get_root().get_viewport().get_texture().get_image().save_png(output_path)
	validation.queue_free()
	await process_frame
	quit(0)
