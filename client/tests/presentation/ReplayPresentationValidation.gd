extends Node3D

const Hero3DScene := preload("res://scenes/presentation/Hero3D.tscn")
const GeometryScript := preload("res://scripts/presentation/ReplayPresentationGeometry.gd")

const REPRESENTATIVE_MODELS: Array[String] = [
	"res://3d_models/Character/Fight_idle/exported-model (1).glb",
	"res://3d_models/Character/Idle_fwd_Loop/exported-model.glb",
	"res://3d_models/Character/Punch_Cross/exported-model.glb",
	"res://3d_models/Character/Speel_simple_enter/exported-model.glb",
	"res://3d_models/Character/Hitt_Chast/exported-model.glb",
	"res://3d_models/Character/Hit_Knockback_RM/exported-model.glb",
	"res://3d_models/Character/Stand/Character_Entry.fbx",
	"res://3d_models/Character/idle_stun_loop/exported-model.glb",
]
const ACTIONS: Array[String] = ["idle", "move", "basic_attack", "cast", "hit_body", "dodge", "death"]

var _model_index := 0
var _action_index := 0
var _facing_deg := 0.0
var _camera_mode := "preview"
var _hero: Node3D
var _extra_heroes: Array[Node3D] = []
var _diagnostic: Label
var _camera: Camera3D
var _camera_distance_m: float = 0.0


func _ready() -> void:
	_camera = get_node_or_null("Camera") as Camera3D
	_diagnostic = get_node_or_null("Diagnostic") as Label
	_show_representative()


func _unhandled_key_input(event: InputEvent) -> void:
	var key: InputEventKey = event as InputEventKey
	if key == null or not key.pressed or key.echo:
		return
	match key.keycode:
		KEY_LEFT:
			_model_index = posmod(_model_index - 1, REPRESENTATIVE_MODELS.size())
			_show_representative()
		KEY_RIGHT:
			_model_index = posmod(_model_index + 1, REPRESENTATIVE_MODELS.size())
			_show_representative()
		KEY_F:
			_facing_deg = fmod(_facing_deg + 45.0, 360.0)
			_apply_pose()
		KEY_C:
			_camera_mode = "preview" if _camera_mode == "group" else "group"
			_apply_camera()
		KEY_R:
			_action_index = 0
			_apply_pose()
		KEY_1, KEY_2, KEY_3, KEY_4, KEY_5, KEY_6, KEY_7:
			_action_index = key.keycode - KEY_1
			_apply_pose()


func _show_representative() -> void:
	await _clear_heroes()
	_hero = Hero3DScene.instantiate() as Node3D
	add_child(_hero)
	# Hero3D builds its imported scene and presentation AABB during its first
	# frame. Wait before deriving camera distance so the initial visible frame
	# cannot use the unit fallback AABB and clip the model.
	await get_tree().process_frame
	_hero.set("base_model_scene_path", REPRESENTATIVE_MODELS[_model_index])
	_hero.set("preview_idle_model_path", REPRESENTATIVE_MODELS[_model_index])
	_hero.set("model_scale", 1.0)
	_hero.set("normalize_model_scale", true)
	_hero.set("allow_preview_source_without_idle", true)
	_hero.call("set_preview_pose")
	_apply_pose()


func _apply_pose() -> void:
	if _hero == null or not is_instance_valid(_hero):
		return
	# Preview mode intentionally owns the native idle pose, but it also blocks
	# combat actions. Leave preview mode for the non-idle inspection states so
	# this validation scene exercises the same mapped action library as Replay.
	if _action_index == 0:
		_hero.call("set_preview_pose")
	else:
		_hero.set("_preview_mode", false)
		_hero.call("_install_action_libraries")
	# set_preview_pose resets imported orientation, so facing must be applied
	# after selecting the preview/native pose.
	_hero.call("set_facing_deg", int(round(_facing_deg)))
	_hero.call("play_action", ACTIONS[_action_index], {"duration_ms": 750.0})
	_apply_camera()
	_refresh_diagnostic()


func _apply_camera() -> void:
	if _camera == null or _hero == null:
		return
	var bounds: Array = []
	if _hero.has_method("get_presentation_bounds"):
		var local: AABB = _hero.call("get_presentation_bounds")
		bounds.append(local)
	if _camera_mode == "group":
		for index: int in range(4):
			var clone_bounds := AABB(Vector3(-1.0 + index * 0.6, 0.0, -0.3 + (index % 2) * 0.5), Vector3(1.0, 1.8, 0.6))
			bounds.append(clone_bounds)
	var frame: Dictionary = GeometryScript.calculate_camera_frame(bounds, 42.0, 16.0 / 9.0, 2.05)
	if not GeometryScript.is_valid_camera_frame(frame):
		return
	_camera_distance_m = float(frame.get("distance", 0.0))
	var target: Vector3 = frame.get("target", Vector3(0.0, 0.9, 0.0))
	_camera.look_at(target, Vector3.UP)
	_camera.global_position = target + Vector3(0.0, 1.0, float(frame.get("distance", 5.0)))
	_camera.near = float(frame.get("near", 0.05))
	_camera.far = float(frame.get("far", 100.0))


func _refresh_diagnostic() -> void:
	if _diagnostic == null or _hero == null:
		return
	var status: Dictionary = _hero.call("get_presentation_status") as Dictionary
	var policy: Dictionary = status.get("animation_policy", {}) as Dictionary
	_diagnostic.text = "Replay Presentation Validation\n" + \
		"←/→ model  F facing  1-7 action  C camera  R reset\n" + \
		"model: %s\nsemantic: %s loop=%s\nforward correction: %.1f°\nscale: %.4f (native %.3fm)\nground offset: %.4fm\nAABB: %s\ncamera: %s" % [
			str(status.get("model_path", REPRESENTATIVE_MODELS[_model_index])),
			str(policy.get("semantic", ACTIONS[_action_index])),
			str(policy.get("loop", false)),
			float(status.get("forward_correction_deg", 0.0)),
			float(status.get("effective_scale", 1.0)),
			float(status.get("native_height_m", 0.0)),
			float(status.get("ground_offset_m", 0.0)),
			str(status.get("aabb", AABB())),
			_camera_mode,
		]
	_diagnostic.text += "\ncamera distance: %.3fm" % _camera_distance_m


func _clear_heroes() -> void:
	for child: Node in get_children():
		if child == _diagnostic or child == _camera or child.name == "Ground" or child.name == "Light":
			continue
		if child is Node3D:
			child.queue_free()
	await get_tree().process_frame
