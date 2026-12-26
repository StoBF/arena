extends RefCounted
## Visual-only two-bone solution. The input is the reconstructed A1.7 pose.
## Only thigh/calf/foot rotations may change; all bone origins/scales remain.
const VERSION := "bounded_leg_placement_v1"
const SOFT_CORRECTION_LEG_FRACTION := 0.20
const MAX_CORRECTION_LEG_FRACTION := 0.30
const ANCHOR_FADE_START_LEG_FRACTION := 0.65
const ANCHOR_FADE_END_LEG_FRACTION := 0.90
const MAX_HIP_DEVIATION_DEG := 35.0
const MAX_KNEE_DEVIATION_DEG := 50.0
const MAX_ANKLE_DEVIATION_DEG := 60.0
const MIN_KNEE_BEND_DEG := 1.0
const FULL_KNEE_BEND_DEG := 5.0
const MIN_TARGET_KNEE_BEND_DEG := 2.0
const REACH_FADE_LEG_FRACTION := 0.04
const MAX_LENGTH_ERROR_M := 0.00002
const MAX_VERTICAL_ERROR_M := 0.00002
const ANGLE_SEARCH_STEPS := 16
const MAX_WORLD_SCALE_ANISOTROPY := 0.0001
const MAX_WORLD_AXIS_DOT := 0.0001

var _names: Array = []
var _parents: Array = []
var _chains: Dictionary = {}
var _compatible := false
var _reason := "not_bound"


func bind(skeleton: Skeleton3D) -> Dictionary:
	_names.clear()
	_parents.clear()
	_chains.clear()
	_compatible = false
	_reason = "missing_skeleton"
	if skeleton == null:
		return get_rig_info()
	for index in skeleton.get_bone_count():
		_names.append(str(skeleton.get_bone_name(index)))
		_parents.append(skeleton.get_bone_parent(index))
	if _names.size() != 66:
		_reason = "unsupported_bone_count"
		return get_rig_info()
	for index in _parents.size():
		if int(_parents[index]) >= index:
			_reason = "unsupported_parent_order"
			return get_rig_info()
	for foot in ["left", "right"]:
		var suffix: String = "l" if foot == "left" else "r"
		var chain: Array = []
		for name in ["thigh_", "calf_", "foot_", "ball_", "ball_leaf_"]:
			var index: int = _names.find(name + suffix)
			if index < 0:
				_reason = "missing_leg_bone:" + name + suffix
				return get_rig_info()
			chain.append(index)
		for index in range(1, chain.size()):
			if _parents[chain[index]] != chain[index - 1]:
				_reason = "incompatible_leg_hierarchy"
				return get_rig_info()
		if _names[_parents[chain[0]]] != "pelvis":
			_reason = "unsupported_thigh_parent"
			return get_rig_info()
		_chains[foot] = chain
	_compatible = true
	_reason = ""
	return get_rig_info()


func get_rig_info() -> Dictionary:
	return {"compatible": _compatible, "reason": _reason, "bone_count": _names.size(),
		"chains": _chains.duplicate(true), "solver_version": VERSION, "bounds": get_bounds()}


static func get_bounds() -> Dictionary:
	return {"soft_correction_leg_fraction": SOFT_CORRECTION_LEG_FRACTION,
		"max_correction_leg_fraction": MAX_CORRECTION_LEG_FRACTION,
		"anchor_fade_start_leg_fraction": ANCHOR_FADE_START_LEG_FRACTION,
		"anchor_fade_end_leg_fraction": ANCHOR_FADE_END_LEG_FRACTION,
		"max_hip_deviation_deg": MAX_HIP_DEVIATION_DEG, "max_knee_deviation_deg": MAX_KNEE_DEVIATION_DEG,
		"max_ankle_deviation_deg": MAX_ANKLE_DEVIATION_DEG, "min_knee_bend_deg": MIN_KNEE_BEND_DEG,
		"full_knee_bend_deg": FULL_KNEE_BEND_DEG, "min_target_knee_bend_deg": MIN_TARGET_KNEE_BEND_DEG,
		"reach_fade_leg_fraction": REACH_FADE_LEG_FRACTION,
		"max_length_error_m": MAX_LENGTH_ERROR_M, "max_vertical_error_m": MAX_VERTICAL_ERROR_M}


func world_pose(pose: Array, skeleton_world: Transform3D) -> Array:
	var result: Array = []
	for index in pose.size():
		var parent: int = int(_parents[index])
		result.append((skeleton_world if parent < 0 else result[parent]) * pose[index])
	return result


func support_world(pose: Array, skeleton_world: Transform3D, foot: String) -> Vector3:
	if not _compatible or not _chains.has(foot) or pose.size() != 66:
		return Vector3.ZERO
	var world: Array = world_pose(pose, skeleton_world)
	var chain: Array = _chains[foot]
	return (world[chain[3]].origin + world[chain[4]].origin) * 0.5


func _smooth(low: float, high: float, value: float) -> float:
	var u: float = clampf((value - low) / (high - low), 0.0, 1.0)
	return u * u * (3.0 - 2.0 * u)


func _angle(a: Vector3, b: Vector3) -> float:
	return rad_to_deg(acos(clampf(a.normalized().dot(b.normalized()), -1.0, 1.0)))


func _joint_angle(a: Transform3D, b: Transform3D) -> float:
	return rad_to_deg(a.basis.orthonormalized().get_rotation_quaternion().normalized().angle_to(b.basis.orthonormalized().get_rotation_quaternion().normalized()))


func _rotation_pose(original: Transform3D, desired_basis: Basis) -> Transform3D:
	var rotation: Quaternion = desired_basis.orthonormalized().get_rotation_quaternion().normalized()
	var scale: Vector3 = original.basis.get_scale()
	var basis := Basis(rotation)
	basis.x *= scale.x
	basis.y *= scale.y
	basis.z *= scale.z
	return Transform3D(basis, original.origin)


func _candidate(pose: Array, world: Array, skeleton_world: Transform3D, chain: Array, target: Vector3) -> Dictionary:
	var hip: Vector3 = world[chain[0]].origin
	var knee: Vector3 = world[chain[1]].origin
	var ankle: Vector3 = world[chain[2]].origin
	var upper: float = hip.distance_to(knee)
	var lower: float = knee.distance_to(ankle)
	var displacement: Vector3 = target - hip
	var distance: float = displacement.length()
	if distance <= absf(upper - lower) + 0.000001 or distance >= upper + lower - 0.000001:
		return {"ok": false, "reason": "unreachable_target"}
	var axis := displacement / distance
	var current_axis: Vector3 = (ankle - hip).normalized()
	var original_bend: Vector3 = (knee - hip) - current_axis * (knee - hip).dot(current_axis)
	var bend: Vector3 = (knee - hip) - axis * (knee - hip).dot(axis)
	if original_bend.length() < 0.00001 or bend.length() < 0.00001 or bend.normalized().dot(original_bend.normalized()) <= 0.0:
		return {"ok": false, "reason": "ambiguous_or_inverted_knee_plane"}
	var along: float = (upper * upper - lower * lower + distance * distance) / (2.0 * distance)
	var height_sq: float = upper * upper - along * along
	if height_sq <= 0.0:
		return {"ok": false, "reason": "hyperextension"}
	var knee_target: Vector3 = hip + axis * along + bend.normalized() * sqrt(height_sq)
	var hip_rotation := Quaternion((knee - hip).normalized(), (knee_target - hip).normalized()).normalized()
	var new_hip := Transform3D(Basis(hip_rotation) * world[chain[0]].basis, hip)
	var moved_calf: Transform3D = new_hip * pose[chain[1]]
	var moved_ankle: Vector3 = (moved_calf * pose[chain[2]]).origin
	var calf_rotation := Quaternion((moved_ankle - moved_calf.origin).normalized(), (target - moved_calf.origin).normalized()).normalized()
	var new_calf := Transform3D(Basis(calf_rotation) * moved_calf.basis, moved_calf.origin)
	var parent_index: int = int(_parents[chain[0]])
	var parent_world: Transform3D = skeleton_world if parent_index < 0 else world[parent_index]
	var result: Array = pose.duplicate()
	result[chain[0]] = _rotation_pose(pose[chain[0]], parent_world.basis.inverse() * new_hip.basis)
	result[chain[1]] = _rotation_pose(pose[chain[1]], new_hip.basis.inverse() * new_calf.basis)
	# Preserve the uncorrected global foot orientation; both toe origins then
	# follow the same horizontal ankle displacement, without a new toe solver.
	result[chain[2]] = _rotation_pose(pose[chain[2]], new_calf.basis.inverse() * world[chain[2]].basis)
	return {"ok": true, "pose": result,
		"hip_deviation_degrees": _joint_angle(pose[chain[0]], result[chain[0]]),
		"knee_deviation_degrees": _joint_angle(pose[chain[1]], result[chain[1]]),
		"ankle_deviation_degrees": _joint_angle(pose[chain[2]], result[chain[2]])}


func _angles_safe(candidate: Dictionary) -> bool:
	return candidate.get("ok", false) and candidate.hip_deviation_degrees <= MAX_HIP_DEVIATION_DEG and candidate.knee_deviation_degrees <= MAX_KNEE_DEVIATION_DEG and candidate.ankle_deviation_degrees <= MAX_ANKLE_DEVIATION_DEG


func solve(pose: Array, skeleton_world: Transform3D, foot: String, anchor_world: Vector3, weight: float) -> Dictionary:
	var result := {"ok": true, "pose": pose.duplicate(), "applied": false, "fallback_reason": "", "unreachable": false,
		"hip_deviation_degrees": 0.0, "knee_deviation_degrees": 0.0, "ankle_deviation_degrees": 0.0,
		"applied_displacement_world": Vector3.ZERO, "effective_weight": 0.0, "constraint_fraction": 1.0}
	if not _compatible or pose.size() != 66 or not _chains.has(foot):
		result.fallback_reason = "incompatible_leg_rig"
		return result
	if not is_finite(weight) or weight < 0.0 or weight > 1.0 or not anchor_world.is_finite():
		result.fallback_reason = "invalid_contact_target"
		return result
	if not skeleton_world.is_finite() or skeleton_world.basis.determinant() <= 0.00000001:
		result.fallback_reason = "invalid_skeleton_world_transform"
		return result
	var world_scale: Vector3 = skeleton_world.basis.get_scale()
	if world_scale.min_axis_index() < 0 or world_scale[world_scale.min_axis_index()] <= 0.00001 or world_scale[world_scale.max_axis_index()] / world_scale[world_scale.min_axis_index()] - 1.0 > MAX_WORLD_SCALE_ANISOTROPY:
		result.fallback_reason = "unsupported_nonuniform_skeleton_world_scale"
		return result
	if absf(skeleton_world.basis.x.normalized().dot(skeleton_world.basis.y.normalized())) > MAX_WORLD_AXIS_DOT or absf(skeleton_world.basis.x.normalized().dot(skeleton_world.basis.z.normalized())) > MAX_WORLD_AXIS_DOT or absf(skeleton_world.basis.y.normalized().dot(skeleton_world.basis.z.normalized())) > MAX_WORLD_AXIS_DOT:
		result.fallback_reason = "unsupported_sheared_skeleton_world_basis"
		return result
	for transform in pose:
		if not transform is Transform3D or not transform.is_finite() or transform.basis.determinant() <= 0.0:
			result.fallback_reason = "invalid_bone_transform"
			return result
	var chain: Array = _chains[foot]
	var world: Array = world_pose(pose, skeleton_world)
	var hip: Vector3 = world[chain[0]].origin
	var knee: Vector3 = world[chain[1]].origin
	var ankle: Vector3 = world[chain[2]].origin
	var support: Vector3 = (world[chain[3]].origin + world[chain[4]].origin) * 0.5
	var upper: float = hip.distance_to(knee)
	var lower: float = knee.distance_to(ankle)
	var length: float = upper + lower
	result.baseline_support_world = support
	result.support_world = support
	result.anchor_world = anchor_world
	result.desired_ankle_world = ankle
	result.upper_length_before_m = upper
	result.lower_length_before_m = lower
	result.upper_length_after_m = upper
	result.lower_length_after_m = lower
	result.knee_interior_before_degrees = _angle(hip - knee, ankle - knee)
	result.knee_interior_after_degrees = result.knee_interior_before_degrees
	result.max_correction_m = length * MAX_CORRECTION_LEG_FRACTION
	result.anchor_residual_m = Vector2(support.x - anchor_world.x, support.z - anchor_world.z).length()
	if upper < 0.001 or lower < 0.001:
		result.fallback_reason = "degenerate_limb_length"
		return result
	if weight == 0.0:
		return result
	var requested := Vector3(anchor_world.x - support.x, 0.0, anchor_world.z - support.z)
	var raw_distance: float = requested.length()
	result.requested_correction_m = raw_distance
	var bend_weight: float = _smooth(MIN_KNEE_BEND_DEG, FULL_KNEE_BEND_DEG, 180.0 - float(result.knee_interior_before_degrees))
	var excess_weight: float = 1.0 - _smooth(length * ANCHOR_FADE_START_LEG_FRACTION, length * ANCHOR_FADE_END_LEG_FRACTION, raw_distance)
	if bend_weight == 0.0 or excess_weight == 0.0:
		result.fallback_reason = "near_straight_knee" if bend_weight == 0.0 else "excessive_anchor_distance"
		return result
	var soft: float = length * SOFT_CORRECTION_LEG_FRACTION
	var maximum: float = length * MAX_CORRECTION_LEG_FRACTION
	var bounded: float = raw_distance if raw_distance <= soft else soft + (maximum - soft) * (1.0 - exp(-(raw_distance - soft) / (maximum - soft)))
	var delta: Vector3 = requested.normalized() * bounded * weight * bend_weight * excess_weight if raw_distance > 0.0 else Vector3.ZERO
	var requested_target: Vector3 = ankle + delta
	var reach: float = sqrt(upper * upper + lower * lower + 2.0 * upper * lower * cos(deg_to_rad(MIN_TARGET_KNEE_BEND_DEG)))
	var target_distance: float = hip.distance_to(requested_target)
	var reach_weight: float = 1.0 - _smooth(reach - length * REACH_FADE_LEG_FRACTION, reach, target_distance)
	var inner_reach: float = absf(upper - lower) + 0.001
	reach_weight *= _smooth(inner_reach, inner_reach + length * REACH_FADE_LEG_FRACTION, target_distance)
	result.unreachable = target_distance >= reach or target_distance <= inner_reach
	if reach_weight == 0.0:
		result.fallback_reason = "unreachable_target"
		return result
	delta *= reach_weight
	result.effective_weight = weight * bend_weight * excess_weight * reach_weight
	if delta.length() < 0.00000001:
		return result
	var candidate: Dictionary = _candidate(pose, world, skeleton_world, chain, ankle + delta)
	if not _angles_safe(candidate):
		# Deterministic bounded search, always re-solving a horizontal target.
		# This preserves ankle height unlike blending already-solved rotations.
		var low := 0.0
		var high := 1.0
		var best := {}
		for iteration in ANGLE_SEARCH_STEPS:
			var fraction: float = (low + high) * 0.5
			var tested: Dictionary = _candidate(pose, world, skeleton_world, chain, ankle + delta * fraction)
			if _angles_safe(tested):
				low = fraction
				best = tested
			else:
				high = fraction
		if best.is_empty():
			result.fallback_reason = str(candidate.get("reason", "joint_angle_bound"))
			return result
		candidate = best
		delta *= low
		result.constraint_fraction = low
	var final_world: Array = world_pose(candidate.pose, skeleton_world)
	var final_support: Vector3 = (final_world[chain[3]].origin + final_world[chain[4]].origin) * 0.5
	var upper_after: float = final_world[chain[0]].origin.distance_to(final_world[chain[1]].origin)
	var lower_after: float = final_world[chain[1]].origin.distance_to(final_world[chain[2]].origin)
	var interior: float = _angle(final_world[chain[0]].origin - final_world[chain[1]].origin, final_world[chain[2]].origin - final_world[chain[1]].origin)
	if absf(upper - upper_after) > MAX_LENGTH_ERROR_M or absf(lower - lower_after) > MAX_LENGTH_ERROR_M or absf(final_support.y - support.y) > MAX_VERTICAL_ERROR_M or interior > 180.0 - MIN_TARGET_KNEE_BEND_DEG + 0.001:
		result.fallback_reason = "postsolve_anatomical_or_height_guard"
		return result
	result.pose = candidate.pose
	result.applied = true
	for key in ["hip_deviation_degrees", "knee_deviation_degrees", "ankle_deviation_degrees"]:
		result[key] = candidate[key]
	result.support_world = final_support
	result.applied_displacement_world = final_support - support
	result.desired_ankle_world = ankle + delta
	result.upper_length_after_m = upper_after
	result.lower_length_after_m = lower_after
	result.knee_interior_after_degrees = interior
	result.anchor_residual_m = Vector2(final_support.x - anchor_world.x, final_support.z - anchor_world.z).length()
	return result
