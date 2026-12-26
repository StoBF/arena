extends SceneTree

const ValidationScene := preload("res://tests/presentation/ReplayPresentationValidation.tscn")
const GeometryScript := preload("res://scripts/presentation/ReplayPresentationGeometry.gd")

var _validation: Node


func _initialize() -> void:
	call_deferred("_run")


func _run() -> void:
	_validation = ValidationScene.instantiate()
	get_root().add_child(_validation)
	for _index: int in range(8):
		await process_frame
	_validation.call("_apply_camera")
	await process_frame
	var hero: Node = _validation.get("_hero") as Node
	var camera: Camera3D = _validation.get("_camera") as Camera3D
	var bounds: AABB = hero.call("get_presentation_bounds") as AABB
	var status: Dictionary = hero.call("get_presentation_status") as Dictionary
	var frame: Dictionary = GeometryScript.calculate_camera_frame([bounds])
	print("[InteractiveVisualCapture] model=%s bounds=%s status=%s" % [str(status.get("model_path", "")), str(bounds), str(status)])
	print("[InteractiveVisualCapture] camera_position=%s camera_target_frame=%s camera_fov=%.2f" % [str(camera.global_position), str(frame), camera.fov])
	var model_instance: Node3D = hero.get_node_or_null("ModelPivot/ModelHolder/Model") as Node3D
	var player: AnimationPlayer = model_instance.get_node_or_null("AnimationPlayer") as AnimationPlayer
	if player != null and player.has_animation("Fighting Idle"):
		var animation: Animation = player.get_animation("Fighting Idle")
		for track_index: int in animation.get_track_count():
			var path: NodePath = animation.track_get_path(track_index)
			if str(path).to_lower().contains("position") or str(path).to_lower().contains("root"):
				print("[InteractiveVisualCapture] track=%s path=%s" % [track_index, str(path)])
	for sample: int in range(0, 31, 5):
		if sample > 0:
			for _wait: int in range(5):
				await process_frame
		var skeleton_position: Vector3 = Vector3.ZERO
		for child: Node in model_instance.find_children("*", "Skeleton3D", true, false):
			var skeleton: Skeleton3D = child as Skeleton3D
			if skeleton != null:
				skeleton_position = skeleton.global_position
				break
		print("[InteractiveVisualCapture] sample=%d animation_position=%.3f model_position=%s global_position=%s model_scale=%s skeleton_position=%s" % [sample, player.current_animation_position if player != null else -1.0, str(model_instance.position), str(model_instance.global_position), str(model_instance.scale), str(skeleton_position)])
	var output_path: String = OS.get_environment("INTERACTIVE_CAPTURE_PATH")
	if output_path != "":
		get_root().get_viewport().get_texture().get_image().save_png(output_path)
		get_root().get_viewport().get_texture().get_image().save_png(output_path.get_basename() + "-late.png")
	await create_timer(1.0).timeout
	if output_path != "":
		get_root().get_viewport().get_texture().get_image().save_png(output_path.get_basename() + "-one-second.png")
	_validation.queue_free()
	await process_frame
	quit(0)
