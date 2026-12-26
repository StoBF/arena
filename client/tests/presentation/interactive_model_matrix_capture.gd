extends SceneTree

const ValidationScene := preload("res://tests/presentation/ReplayPresentationValidation.tscn")
const ACTION_NAMES: Array[String] = ["idle", "move", "basic_attack", "cast", "hit_body", "dodge", "death"]

var _validation: Node
var _output_dir: String

func _initialize() -> void:
	call_deferred("_run")

func _run() -> void:
	_output_dir = OS.get_environment("INTERACTIVE_OUTPUT_DIR")
	if _output_dir == "":
		push_error("INTERACTIVE_OUTPUT_DIR is required")
		quit(1)
		return
	_validation = ValidationScene.instantiate()
	get_root().add_child(_validation)
	# Let the scene's initial deferred representative finish before driving the
	# matrix; otherwise its asynchronous first load can overlap the first case.
	await _wait_frames(12)
	for model_index: int in range(8):
		_validation.set("_model_index", model_index)
		_validation.set("_action_index", 0)
		_validation.set("_facing_deg", 0.0)
		await _validation.call("_show_representative")
		await _wait_frames(12)
		for action_index: int in range(ACTION_NAMES.size()):
			_validation.set("_action_index", action_index)
			_validation.call("_apply_pose")
			await _wait_frames(12 if action_index > 0 else 6)
			_capture("model-%02d-%s" % [model_index, ACTION_NAMES[action_index]])
		var hero: Node = _validation.get("_hero") as Node
		var status: Dictionary = hero.call("get_presentation_status") as Dictionary
		print("[InteractiveModelMatrix] model=%d path=%s scale=%.6f native=%.6f ground=%.6f" % [model_index, str(status.get("model_path", "")), float(status.get("effective_scale", 0.0)), float(status.get("native_height_m", 0.0)), float(status.get("ground_offset_m", 0.0))])
		for facing: int in range(0, 360, 45):
			_validation.set("_action_index", 0)
			_validation.set("_facing_deg", float(facing))
			_validation.call("_apply_pose")
			await _wait_frames(4)
			_capture("model-%02d-facing-%03d" % [model_index, facing])
	_validation.queue_free()
	await process_frame
	quit(0)

func _wait_frames(count: int) -> void:
	for _index: int in range(count):
		await process_frame

func _capture(name: String) -> void:
	get_root().get_viewport().get_texture().get_image().save_png("%s/%s.png" % [_output_dir, name])
