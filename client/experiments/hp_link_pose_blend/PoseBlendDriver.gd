extends RefCounted
## Isolated full-body local-pose composition. Original action/gait clocks and
## the A1.6 sampler are unchanged. No world transform is interpolated.

const Sampler = preload("res://LocomotionActionDriver.gd")
const Mapper = preload("res://scripts/combat_replay/CombatAnimationMapper.gd")
const BlendPolicy = preload("res://PoseBlendPolicy.gd")
const POLICY_VERSION := "pose_blend_visual_policy_v1"
const MAX_RECIPE_DEPTH := 32
const EXPECTED_BONE_COUNT := 66
const REQUIRED_BONES := ["root", "pelvis", "thigh_l", "calf_l", "foot_l", "ball_l", "ball_leaf_l", "thigh_r", "calf_r", "foot_r", "ball_r", "ball_leaf_r"]

var _sampler = Sampler.new()
var _mapper = Mapper.new()
var _combatant: Node3D
var _player: AnimationPlayer
var _skeleton: Skeleton3D
var _bound_signature := ""
var _rig: Dictionary = {}
var _action: Dictionary = {}
var _blend: Dictionary = {}
var _source_pose: Array = []
var _destination_pose: Array = []
var _last_error := ""
var _owner := ""
var _start_count := 0
var _sample_count := 0


func bind(combatant: Node3D) -> Dictionary:
	_combatant = combatant
	_action = {}
	_blend = {}
	_source_pose = []
	_destination_pose = []
	_last_error = ""
	_owner = ""
	_start_count = 0
	_sample_count = 0
	var result: Dictionary = _sampler.bind(combatant)
	var hero: Node = combatant.get("_hero_visual")
	_player = _mapper.find_animation_player(hero) if hero != null else null
	_skeleton = _find_skeleton(hero) if hero != null else null
	_rig = _inspect_rig()
	_bound_signature = str(_rig.rest_fingerprint)
	result.blend_compatible = _rig.compatible
	result.blend_reason = _rig.reason
	return result


func _find_skeleton(node: Node) -> Skeleton3D:
	if node is Skeleton3D:
		return node as Skeleton3D
	for child in node.get_children():
		var found: Skeleton3D = _find_skeleton(child)
		if found != null:
			return found
	return null


func _inspect_rig() -> Dictionary:
	var names: Array = []
	var parents: Array = []
	var rests: Array = []
	var reason := ""
	if _player == null or _skeleton == null:
		reason = "missing_animation_player_or_skeleton"
	else:
		for index in _skeleton.get_bone_count():
			names.append(str(_skeleton.get_bone_name(index)))
			parents.append(_skeleton.get_bone_parent(index))
			rests.append(_skeleton.get_bone_rest(index))
		if names.size() != EXPECTED_BONE_COUNT:
			reason = "unsupported_bone_count"
		elif names.size() != _unique_count(names):
			reason = "duplicate_bone_identity"
		else:
			for name in REQUIRED_BONES:
				if not names.has(name):
					reason = "missing_required_bone:" + name
					break
	var digest := HashingContext.new()
	digest.start(HashingContext.HASH_SHA256)
	digest.update(var_to_bytes([names, parents, rests]))
	return {"compatible": reason.is_empty(), "reason": reason, "bone_count": names.size(),
		"bone_names": names, "bone_parents": parents, "rest_fingerprint": digest.finish().hex_encode(), "clip_checks": {}}


func _unique_count(values: Array) -> int:
	var seen := {}
	for value in values:
		seen[value] = true
	return seen.size()


func _number(value: Variant) -> bool:
	return (typeof(value) == TYPE_INT or typeof(value) == TYPE_FLOAT) and is_finite(float(value))


func _same_value(left: Variant, right: Variant) -> bool:
	if _number(left) and _number(right):
		return left == right
	if typeof(left) != typeof(right):
		return false
	if left is Dictionary:
		if left.size() != right.size(): return false
		for key in left:
			if not right.has(key) or not _same_value(left[key], right[key]): return false
		return true
	if left is Array:
		if left.size() != right.size(): return false
		for index in left.size():
			if not _same_value(left[index], right[index]): return false
		return true
	return left == right


func _validate_leaf(recipe: Dictionary, actor_id: String) -> String:
	if not recipe.get("action") is Dictionary or not _number(recipe.get("time_ms")):
		return "Malformed pose sample"
	var action: Dictionary = recipe.action
	if action.get("actor_id", "") != actor_id or not action.get("instance_id") is String or action.instance_id.is_empty() or not action.get("logical_action") is String:
		return "Pose sample action identity differs from its actor"
	if action.has("pose_blend"):
		return "A pose leaf cannot contain a nested transition descriptor"
	for field in ["start_tick", "end_tick", "tick_rate"]:
		if not _number(action.get(field)):
			return "Invalid pose sample clock"
	if action.tick_rate <= 0 or action.end_tick < action.start_tick:
		return "Invalid pose sample duration"
	var gait_error: String = _sampler._validate_gait(action.get("gait", {}), action)
	return gait_error


func _validate_recipe(value: Variant, actor_id: String, depth: int = 0) -> String:
	if depth >= MAX_RECIPE_DEPTH or not value is Dictionary:
		return "Invalid or excessive pose recipe depth"
	if value.get("kind", "") == "sample":
		return _validate_leaf(value, actor_id)
	if value.get("kind", "") != "blend" or not _number(value.get("weight")) or value.weight < 0.0 or value.weight > 1.0:
		return "Malformed recursive pose blend"
	var source_error := _validate_recipe(value.get("source"), actor_id, depth + 1)
	return source_error if not source_error.is_empty() else _validate_recipe(value.get("target"), actor_id, depth + 1)


func _validate_descriptor(value: Variant, action: Dictionary, time_ms: float) -> String:
	if not value is Dictionary:
		return "Malformed pose blend descriptor"
	if value.is_empty():
		return ""
	if value.get("policy_version", "") != POLICY_VERSION:
		return "Unsupported pose blend policy"
	if value.get("actor_id", "") != action.get("actor_id", "") or not value.get("destination_action_id") is String or value.destination_action_id.is_empty():
		return "Pose blend destination identity differs from its actor"
	# The transition retains its original destination MOVE ID while later raw
	# MOVE rows can continue that same gait owner. The current target leaf below
	# must still retain the current selected original action ID and clock.
	if value.get("easing", "") != "smoothstep" or not value.get("mode", "") in ["blend", "direct"]:
		return "Unsupported pose blend interpolation policy"
	if value.get("source_sampling_policy", "") != "frozen_visible_boundary_v1" or value.get("destination_sampling_policy", "") != "original_absolute_phase_v1":
		return "Unsupported pose source or destination sampling policy"
	for key in ["start_tick", "start_time_ms", "sample_tick", "duration_ms", "weight"]:
		if not _number(value.get(key)):
			return "Invalid pose blend clock or weight"
	if not _number(action.get("tick_rate")) or action.tick_rate <= 0:
		return "Invalid selected action tick rate"
	if value.start_time_ms != float(value.start_tick) * 1000.0 / float(action.tick_rate) or time_ms != float(value.sample_tick) * 1000.0 / float(action.tick_rate):
		return "Pose blend clock differs from its exact tick projection"
	if value.sample_tick < value.start_tick:
		return "Pose transition cannot start after its sampled clock"
	var maximum_duration: float = maxf(BlendPolicy.LOCOMOTION_DURATION_MS, maxf(BlendPolicy.ACTION_DURATION_MS, BlendPolicy.HIT_DURATION_MS))
	if value.duration_ms < 0.0 or value.duration_ms > maximum_duration or value.weight < 0.0 or value.weight > 1.0:
		return "Pose blend exceeds its bounded policy"
	var target_error := _validate_recipe(value.get("target_sample"), str(action.actor_id))
	if not target_error.is_empty():
		return target_error
	if value.target_sample.get("kind", "") != "sample" or value.target_sample.action.instance_id != action.instance_id or value.target_sample.time_ms != time_ms:
		return "Pose blend destination must use the selected original absolute clock"
	var original: Dictionary = action.duplicate(true)
	original.erase("pose_blend")
	if not _same_value(value.target_sample.action, original):
		return "Pose blend target differs from the complete original selected action"
	if value.mode == "blend":
		if value.duration_ms <= 0.0:
			return "A blend requires a positive bounded duration"
		var end_tick: float = float(value.start_tick) + float(value.duration_ms) * float(action.tick_rate) / 1000.0
		var expected_weight := 0.0
		if value.sample_tick >= end_tick:
			expected_weight = 1.0
		elif value.sample_tick > value.start_tick:
			var u: float = clampf((float(value.sample_tick) - float(value.start_tick)) * 1000.0 / float(action.tick_rate) / float(value.duration_ms), 0.0, 1.0)
			expected_weight = u * u * (3.0 - 2.0 * u)
		if value.weight != expected_weight:
			return "Pose blend weight differs from its deterministic absolute clock"
		return _validate_recipe(value.get("source_recipe"), str(action.actor_id))
	return "" if value.duration_ms == 0.0 and value.weight == 1.0 else "Direct pose policy must have zero duration and full destination weight"


func _clip_check(action: Dictionary) -> Dictionary:
	if _player == null:
		return {"compatible": false, "reason": "missing_animation_player", "clip": ""}
	var hint: String = str(action.logical_action)
	var gait: Dictionary = action.get("gait", {})
	if action.get("action_type", "") == "move" and not gait.is_empty():
		if gait.get("active", false): hint = str(gait.logical_hint)
		elif _mapper.canonical_action(hint) == "move": hint = "idle"
	var name: StringName = _mapper.selected_animation_name(_player, hint)
	var key := str(name)
	if _rig.clip_checks.has(key):
		return _rig.clip_checks[key]
	var result := {"compatible": true, "reason": "", "clip": key, "bone_tracks": 0, "root_bone_tracks": 0, "non_bone_transform_tracks": []}
	if name == &"" or not _player.has_animation(name):
		result.compatible = false
		result.reason = "missing_selected_clip"
	else:
		var animation: Animation = _player.get_animation(name)
		var animation_root: Node = _player.get_node_or_null(_player.root_node)
		for index in animation.get_track_count():
			if not animation.track_is_enabled(index) or animation.track_get_key_count(index) == 0:
				continue
			var type: int = animation.track_get_type(index)
			if not type in [Animation.TYPE_POSITION_3D, Animation.TYPE_ROTATION_3D, Animation.TYPE_SCALE_3D]:
				result.compatible = false
				result.reason = "unsupported_non_transform_animation_track"
				continue
			var path: NodePath = animation.track_get_path(index)
			var target: Node = animation_root.get_node_or_null(NodePath(path.get_concatenated_names())) if animation_root != null else null
			if target != _skeleton or path.get_subname_count() != 1 or _skeleton.find_bone(str(path.get_subname(0))) < 0:
				result.compatible = false
				result.reason = "incompatible_bone_mapping_or_non_bone_transform_track"
				result.non_bone_transform_tracks.append(str(path))
			else:
				result.bone_tracks += 1
				if str(path.get_subname(0)) == "root": result.root_bone_tracks += 1
	_rig.clip_checks[key] = result
	return result


func _recipe_compatibility(recipe: Dictionary) -> String:
	if recipe.kind == "sample":
		var result: Dictionary = _clip_check(recipe.action)
		return "" if result.compatible else str(result.reason)
	var source_error := _recipe_compatibility(recipe.source)
	return source_error if not source_error.is_empty() else _recipe_compatibility(recipe.target)


func _sample(recipe: Dictionary, position_cm: Vector3, facing_deg: float) -> Dictionary:
	_sample_count += 1
	if not _sampler.sync(recipe.action, float(recipe.time_ms), position_cm, facing_deg):
		return {"ok": false, "error": str(_sampler.get_snapshot().presentation_error)}
	var sampled: Dictionary = _sampler.get_snapshot()
	var native_length: float = _player.get_animation(StringName(sampled.clip)).length if _player != null and _player.has_animation(StringName(sampled.clip)) else 0.0
	var requested_time: float = float(sampled.get("requested_clip_time", 0.0))
	return {"ok": true, "pose": sampled.pose.duplicate(), "clip": sampled.clip,
		"clip_time": sampled.clip_time, "phase": sampled.phase, "sample_time_ms": recipe.time_ms,
		"requested_clip_time": requested_time, "native_clip_length_seconds": native_length,
		"requested_phase": requested_time / native_length if native_length > 0.0 else 0.0,
		"instance_id": recipe.action.instance_id}


func _evaluate(recipe: Dictionary, position_cm: Vector3, facing_deg: float) -> Dictionary:
	if recipe.kind == "sample":
		return _sample(recipe, position_cm, facing_deg)
	var source: Dictionary = _evaluate(recipe.source, position_cm, facing_deg)
	if not source.ok: return source
	var target: Dictionary = _evaluate(recipe.target, position_cm, facing_deg)
	if not target.ok: return target
	var mixed: Dictionary = _mix(source.pose, target.pose, float(recipe.weight))
	if not mixed.ok: return mixed
	target.pose = mixed.pose
	return target


func _mix(source: Array, target: Array, weight: float) -> Dictionary:
	if source.size() != EXPECTED_BONE_COUNT or target.size() != source.size():
		return {"ok": false, "error": "incompatible_pose_bone_count"}
	if weight == 0.0: return {"ok": true, "pose": source.duplicate()}
	if weight == 1.0: return {"ok": true, "pose": target.duplicate()}
	var result: Array = []
	for index in source.size():
		var from_pose: Transform3D = source[index]
		var to_pose: Transform3D = target[index]
		if from_pose.basis.determinant() <= 0.0 or to_pose.basis.determinant() <= 0.0:
			return {"ok": false, "error": "unsupported_reflected_or_singular_bone_basis"}
		var from_rotation: Quaternion = from_pose.basis.orthonormalized().get_rotation_quaternion().normalized()
		var to_rotation: Quaternion = to_pose.basis.orthonormalized().get_rotation_quaternion().normalized()
		var rotation: Quaternion = from_rotation.slerp(to_rotation, weight).normalized()
		var scale: Vector3 = from_pose.basis.get_scale().lerp(to_pose.basis.get_scale(), weight)
		var position: Vector3 = from_pose.origin.lerp(to_pose.origin, weight)
		var basis := Basis(rotation)
		basis.x *= scale.x
		basis.y *= scale.y
		basis.z *= scale.z
		result.append(Transform3D(basis, position))
	return {"ok": true, "pose": result}


func _destination_owner(action: Dictionary, sampled: Dictionary) -> String:
	var gait: Dictionary = action.get("gait", {})
	if sampled.get("gait_pose_is_selected", false):
		return "@gait-pose/" + str(gait.gait_session_id)
	if action.get("action_type", "") == "move" and not gait.is_empty() and _mapper.canonical_action(str(action.logical_action)) == "move" and not gait.active:
		return "@gait-idle/" + JSON.stringify([str(gait.actor_id), str(gait.gait_session_id), maxf(0.0, float(gait.get("session_end_tick", 0.0)))])
	return str(action.instance_id)


func sync(action: Dictionary, time_ms: float, position_cm: Vector3, facing_deg: float = 0.0) -> bool:
	if action.is_empty() or not is_finite(time_ms):
		_last_error = "An original selected action and finite clock are required"
		return false
	var descriptor: Variant = action.get("pose_blend", {})
	var error := _validate_descriptor(descriptor, action, time_ms)
	if not error.is_empty():
		_last_error = error
		return false
	var destination: Dictionary = action.duplicate(true)
	destination.erase("pose_blend")
	var leaf := {"kind": "sample", "action": destination, "time_ms": time_ms}
	error = _validate_leaf(leaf, str(destination.get("actor_id", "")))
	if not error.is_empty():
		_last_error = error
		return false
	var fresh_rig: Dictionary = _inspect_rig()
	if fresh_rig.rest_fingerprint != _bound_signature:
		fresh_rig.compatible = false
		fresh_rig.reason = "bound_skeleton_mapping_or_rest_changed"
	_rig = fresh_rig
	var fallback_reason: String = str(_rig.reason)
	var should_blend: bool = not descriptor.is_empty() and descriptor.mode == "blend" and descriptor.weight < 1.0
	if should_blend and fallback_reason.is_empty():
		fallback_reason = _recipe_compatibility(descriptor.source_recipe)
		if fallback_reason.is_empty(): fallback_reason = _recipe_compatibility(descriptor.target_sample)
	var source: Dictionary = {}
	if should_blend and fallback_reason.is_empty():
		source = _evaluate(descriptor.source_recipe, position_cm, facing_deg)
		if not source.ok: fallback_reason = str(source.error)
	# Destination is always sampled last, even when a source is incompatible.
	# The live AnimationPlayer and non-bone transforms remain the destination.
	var target: Dictionary = _sample(leaf, position_cm, facing_deg)
	if not target.ok:
		_last_error = str(target.error)
		return false
	_action = destination
	_source_pose = source.get("pose", []).duplicate()
	_destination_pose = target.pose.duplicate()
	_blend = descriptor.duplicate(true)
	_blend.applied = false
	_blend.fallback_reason = fallback_reason
	_blend.source_clip = source.get("clip", "")
	_blend.source_clip_time = source.get("clip_time", 0.0)
	_blend.source_requested_clip_time = source.get("requested_clip_time", 0.0)
	_blend.source_native_clip_length_seconds = source.get("native_clip_length_seconds", 0.0)
	_blend.source_requested_phase = source.get("requested_phase", 0.0)
	_blend.destination_clip = target.clip
	_blend.destination_clip_time = target.clip_time
	_blend.destination_requested_clip_time = target.requested_clip_time
	_blend.destination_native_clip_length_seconds = target.native_clip_length_seconds
	_blend.destination_requested_phase = target.requested_phase
	if should_blend and fallback_reason.is_empty():
		var mixed: Dictionary = _mix(_source_pose, _destination_pose, float(descriptor.weight))
		if mixed.ok:
			for index in mixed.pose.size():
				_skeleton.set_bone_pose(index, mixed.pose[index])
			_skeleton.force_update_all_bone_transforms()
			_blend.applied = true
		else:
			_blend.fallback_reason = mixed.error
	var sampled: Dictionary = _sampler.get_snapshot()
	var owner := _destination_owner(destination, sampled)
	if owner != _owner:
		_owner = owner
		_start_count += 1
	_last_error = ""
	return true


func get_anchor_world() -> Vector3:
	return _sampler.get_anchor_world()


func get_snapshot() -> Dictionary:
	var result: Dictionary = _sampler.get_snapshot()
	if not _action.is_empty():
		result.instance_id = _action.instance_id
		result.logical_action = _action.logical_action
	result.private_sampler_start_count = result.action_start_count
	result.action_start_count = _start_count
	result.private_sample_count = _sample_count
	result.pose_blend_policy_version = POLICY_VERSION
	result.blend = _blend.duplicate(true)
	result.source_pose = _source_pose.duplicate()
	result.destination_pose = _destination_pose.duplicate()
	result.visible_pose = result.pose.duplicate()
	result.rig_compatibility = _rig.duplicate(true)
	result.blend_fallback = not str(_blend.get("fallback_reason", "")).is_empty()
	result.presentation_error = _last_error
	return result
