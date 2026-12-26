extends RefCounted
class_name HeroModelOrientation

const GODOT_FORWARD := Vector3(0.0, 0.0, -1.0)
const DEFAULT_MODEL_FORWARD_CORRECTION_DEG := 180.0
const DEFAULT_PREVIEW_YAW_DEG := 180.0
const _FLAT_DIRECTION_EPSILON := 0.000001


static func normalize_flat_direction(direction: Vector3) -> Vector3:
	var flat := Vector3(direction.x, 0.0, direction.z)
	if flat.length_squared() <= _FLAT_DIRECTION_EPSILON:
		return Vector3.ZERO
	return flat.normalized()


static func yaw_for_world_direction(direction: Vector3) -> float:
	var flat := normalize_flat_direction(direction)
	if flat == Vector3.ZERO:
		return 0.0

	# Godot 3D convention: a Node3D with yaw 0 faces -Z.
	return atan2(-flat.x, -flat.z)


static func face_world_direction(actor_root: Node3D, direction: Vector3) -> void:
	if actor_root == null:
		return
	var flat := normalize_flat_direction(direction)
	if flat == Vector3.ZERO:
		return
	actor_root.rotation.y = yaw_for_world_direction(flat)


static func face_world_position(actor_root: Node3D, target_position: Vector3) -> void:
	if actor_root == null:
		return
	var origin: Vector3 = actor_root.global_position if actor_root.is_inside_tree() else actor_root.position
	face_world_direction(actor_root, target_position - origin)


static func apply_model_forward_correction(
	model_pivot: Node3D,
	correction_deg: float = DEFAULT_MODEL_FORWARD_CORRECTION_DEG
) -> void:
	if model_pivot == null:
		return
	model_pivot.position = Vector3.ZERO
	model_pivot.rotation_degrees = Vector3(0.0, correction_deg, 0.0)
	model_pivot.scale = Vector3.ONE


static func set_preview_pose(
	actor_root: Node3D,
	preview_yaw_deg: float = DEFAULT_PREVIEW_YAW_DEG
) -> void:
	if actor_root == null:
		return
	actor_root.scale = Vector3.ONE
	actor_root.rotation_degrees = Vector3(0.0, preview_yaw_deg, 0.0)
