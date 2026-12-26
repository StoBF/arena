extends RefCounted
## Post-A1.7 visual contact layer; no gameplay transform or clock is owned here.
const BaseDriver = preload("res://PoseBlendDriver.gd")
const Solver = preload("res://BoundedLegSolver.gd")
const ContactPolicy = preload("res://FootContactPolicy.gd")
const Orientation = preload("res://scripts/presentation/HeroModelOrientation.gd")
const MODES := ["baseline", "inference", "correction"]
const MAX_CACHED_ANCHORS := 128
const HIGH_SUPPORT_FADE_MARGIN_M := 0.06
const LOW_SUPPORT_FADE_MARGIN_M := 0.04
const LOW_SUPPORT_FULL_MARGIN_M := 0.01

var _base = BaseDriver.new()
var _solver = Solver.new()
var _policy = ContactPolicy.new()
var _skeleton: Skeleton3D
var _combatant: Node3D
var _calibration: Dictionary = {}
var _compatible := false
var _rig_reason := "not_bound"
var _mode := "correction"
var _anchors: Dictionary = {}
var _contacts: Dictionary = {}
var _baseline: Dictionary = {}
var _last_error := ""
var _contact_error := ""
var _owner := ""
var _start_count := 0
var _performance: Dictionary = {}
var _contact_validator: Callable


func _active_modifier(node: Node) -> bool:
	if node is SkeletonModifier3D and node.active:
		return true
	if node.get_class() == "SkeletonIK3D" and node.has_method("is_running") and node.call("is_running"):
		return true
	for child in node.get_children():
		if _active_modifier(child): return true
	return false


func bind(combatant: Node3D) -> Dictionary:
	_combatant = combatant
	_anchors.clear()
	_contacts.clear()
	_baseline.clear()
	_last_error = ""
	_contact_error = ""
	_owner = ""
	_start_count = 0
	_contact_validator = Callable()
	var bound: Dictionary = _base.bind(combatant)
	_skeleton = _base._skeleton
	var rig: Dictionary = _solver.bind(_skeleton)
	var loaded: Dictionary = _policy.load_calibration()
	_calibration = _policy.get_calibration() if loaded.ok else {}
	_rig_reason = "" if rig.compatible else str(rig.reason)
	if not loaded.ok:
		_rig_reason = "invalid_contact_calibration:" + str(loaded.error)
	elif _base._rig.rest_fingerprint != _calibration.rig_rest_fingerprint:
		_rig_reason = "calibration_rig_fingerprint_mismatch"
	elif _base._player == null or not _base._player.has_animation(StringName(_calibration.clip_name)):
		_rig_reason = "calibrated_movement_clip_missing"
	elif _base._player.get_animation(StringName(_calibration.clip_name)).length != float(_calibration.period_seconds):
		_rig_reason = "calibrated_movement_period_mismatch"
	else:
		# Hash only once at bind; no file IO or asset discovery in per-frame sync.
		var relative: String = str(_calibration.source_asset.path).trim_prefix("client/")
		if FileAccess.get_sha256("res://" + relative) != str(_calibration.source_asset.sha256):
			_rig_reason = "calibrated_movement_asset_hash_mismatch"
	if _active_modifier(combatant):
		_rig_reason = "active_external_skeleton_modifier"
	_compatible = _rig_reason.is_empty()
	bound.foot_contact_compatible = _compatible
	bound.foot_contact_reason = _rig_reason
	return bound


func set_contact_mode(value: String) -> bool:
	if not value in MODES:
		return false
	_mode = value
	return true


func set_contact_validator(validator: Callable) -> void:
	_contact_validator = validator


func _anchor_key(descriptor: Dictionary, foot: Dictionary) -> String:
	var digest := HashingContext.new()
	digest.start(HashingContext.HASH_SHA256)
	digest.update(var_to_bytes([descriptor.calibration_binding, _base._rig.rest_fingerprint,
		descriptor.actor_id, foot.foot_id, foot.episode_id, foot.anchor_sample]))
	return digest.finish().hex_encode()


func _anchor_skeleton_world(position_cm: Vector3, facing_deg: float) -> Transform3D:
	# Rebuild the historical hierarchy as values. Never assign a historical
	# actor position or facing to the live actor just to sample an anchor.
	var holder: Node3D = _combatant.get("_model_holder") as Node3D
	var relative := Transform3D.IDENTITY
	var cursor: Node3D = _skeleton
	while cursor != _combatant and cursor != null:
		var local: Transform3D = cursor.transform
		if cursor == holder:
			var angle := deg_to_rad(facing_deg)
			var yaw: float = Orientation.yaw_for_world_direction(Vector3(cos(angle), 0.0, sin(angle)))
			var euler: Vector3 = cursor.rotation
			euler.y = yaw
			var basis := Basis.from_euler(euler, cursor.rotation_order)
			var scale: Vector3 = cursor.scale
			basis.x *= scale.x
			basis.y *= scale.y
			basis.z *= scale.z
			local = Transform3D(basis, local.origin)
		relative = local * relative
		cursor = cursor.get_parent_node_3d()
	var historical_root: Transform3D = _combatant.global_transform
	var parent: Node3D = _combatant.get_parent_node_3d()
	historical_root.origin = parent.global_transform * (position_cm / 100.0) if parent != null else position_cm / 100.0
	return historical_root * relative


func _sample_anchor(descriptor: Dictionary, foot: Dictionary, current_position_cm: Vector3, current_facing_deg: float) -> Dictionary:
	var key := _anchor_key(descriptor, foot)
	if _anchors.has(key):
		_performance.anchor_cache_hits += 1
		return _anchors[key]
	var sample: Dictionary = foot.anchor_sample
	var coordinates: Array = sample.position_cm
	var position := Vector3(float(coordinates[0]), float(coordinates[1]), float(coordinates[2]))
	var start: int = Time.get_ticks_usec()
	var accepted: bool = _base.sync(sample.action, float(sample.time_ms), current_position_cm, current_facing_deg)
	_performance.anchor_sampling_us += Time.get_ticks_usec() - start
	if not accepted:
		return {"ok": false, "reason": "anchor_sample_rejected"}
	var source: Dictionary = _base.get_snapshot()
	if source.fallback or source.blend_fallback:
		return {"ok": false, "reason": "anchor_sample_fallback"}
	var historical_skeleton: Transform3D = _anchor_skeleton_world(position, float(sample.facing_deg))
	var support: Vector3 = _solver.support_world(source.pose, historical_skeleton, str(foot.foot_id))
	var result := {"ok": true, "anchor_world": support, "anchor_tick": foot.anchor_tick,
		"anchor_time_ms": sample.time_ms, "episode_id": foot.episode_id, "foot_id": foot.foot_id,
		"source_action_id": sample.action.instance_id, "source_pose_blend_id": sample.action.get("pose_blend", {}).get("transition_id", ""),
		"height_policy": "baseline_support_height_v1", "floor_height_m": descriptor.floor_height_m,
		"sampling_policy": "historical_bones_current_root_then_pure_hierarchy_projection_v1"}
	if _anchors.size() >= MAX_CACHED_ANCHORS:
		_anchors.erase(_anchors.keys()[0])
	_anchors[key] = result
	return result


func sync(action: Dictionary, time_ms: float, position_cm: Vector3, facing_deg: float = 0.0) -> bool:
	var validation_start: int = Time.get_ticks_usec()
	var original: Dictionary = action.duplicate(true)
	original.erase("foot_contact")
	if original.is_empty() or not is_finite(time_ms) or not position_cm.is_finite() or not is_finite(facing_deg):
		_last_error = "Original A1.7 action and finite clock/world transform are required"
		return false
	# Validate the current original before a cache miss can privately sample an
	# anchor. Bad A1.7 input must leave the currently displayed pose untouched.
	var original_error: String = _base._validate_descriptor(original.get("pose_blend", {}), original, time_ms)
	var original_leaf: Dictionary = original.duplicate(true)
	original_leaf.erase("pose_blend")
	if original_error.is_empty():
		original_error = _base._validate_leaf({"kind": "sample", "action": original_leaf, "time_ms": time_ms}, str(original.get("actor_id", "")))
	if not original_error.is_empty():
		_last_error = original_error
		return false
	var descriptor: Variant = action.get("foot_contact", {})
	_contact_error = ""
	if not descriptor is Dictionary:
		_contact_error = "Malformed foot-contact descriptor"
		descriptor = {}
	elif not descriptor.is_empty():
		var error: String = _policy.validate_contact_descriptor(descriptor, original, time_ms)
		if error.is_empty() and _contact_validator.is_valid():
			error = str(_contact_validator.call(descriptor, original, time_ms))
		if not error.is_empty():
			_contact_error = error
			descriptor = {}
	_performance = {"base_sampling_us": 0, "anchor_sampling_us": 0, "solver_us": 0, "anchor_cache_hits": 0,
		"validation_us": Time.get_ticks_usec() - validation_start}
	_contacts = {}
	var anchors: Dictionary = {}
	if _compatible and not descriptor.is_empty() and _mode != "baseline":
		for foot_id in ["left", "right"]:
			var foot: Dictionary = descriptor[foot_id]
			if foot.eligible and not foot.anchor_sample.is_empty() and foot.state in ["stance", "release"]:
				anchors[foot_id] = _sample_anchor(descriptor, foot, position_cm, facing_deg)
	# Always restore/sample the current unchanged A1.7 destination after private
	# anchor samples. Corrections never become input to a later animation sample.
	var start: int = Time.get_ticks_usec()
	if not _base.sync(original, time_ms, position_cm, facing_deg):
		_last_error = str(_base.get_snapshot().presentation_error)
		return false
	_performance.base_sampling_us = Time.get_ticks_usec() - start
	_baseline = _base.get_snapshot()
	var owner: String = _base._owner
	if owner != _owner:
		_owner = owner
		_start_count += 1
	var pose: Array = _baseline.pose.duplicate()
	var rig_reason: String = _rig_reason
	if not _baseline.rig_compatibility.compatible or _baseline.blend_fallback:
		rig_reason = "a17_rig_or_blend_fallback"
	if not _contact_error.is_empty():
		# A rejected contact input must not leave the previous corrected pose.
		# Valid original A1.7 input was sampled above; report contact rejection
		# separately from an error in the unchanged action sampler.
		for foot_id in ["left", "right"]:
			_contacts[foot_id] = {"foot_id": foot_id, "state": "swing", "eligible": false,
				"weight": 0.0, "applied": false, "has_anchor": false,
				"fallback_reason": "invalid_contact_descriptor:" + _contact_error}
	if not descriptor.is_empty():
		for foot_id in ["left", "right"]:
			var foot: Dictionary = descriptor[foot_id]
			var state: Dictionary = foot.duplicate(true)
			state.contact_id = foot.episode_id
			state.applied = false
			state.unreachable = false
			state.fallback_reason = rig_reason
			state.applied_displacement_world = Vector3.ZERO
			state.hip_deviation_degrees = 0.0
			state.knee_deviation_degrees = 0.0
			state.ankle_deviation_degrees = 0.0
			state.anchor_world = Vector3.ZERO
			state.has_anchor = false
			if _skeleton != null and _solver._compatible:
				state.baseline_support_world = _solver.support_world(_baseline.pose, _skeleton.global_transform, foot_id)
				state.support_world = state.baseline_support_world
			if anchors.has(foot_id):
				var sampled_anchor: Dictionary = anchors[foot_id]
				if sampled_anchor.ok:
					state.anchor_world = sampled_anchor.anchor_world
					state.has_anchor = true
					state.anchor_diagnostics = sampled_anchor.duplicate(true)
				else:
					state.fallback_reason = sampled_anchor.reason
			if _mode == "correction" and rig_reason.is_empty() and state.has_anchor and foot.eligible and foot.weight > 0.0 and descriptor.floor_mode == "flat":
				var height_weight: float = _height_weight(state.baseline_support_world.y - float(descriptor.floor_height_m), foot_id)
				state.support_height_weight = height_weight
				start = Time.get_ticks_usec()
				var solved: Dictionary = _solver.solve(pose, _skeleton.global_transform, foot_id, state.anchor_world, float(foot.weight) * height_weight)
				_performance.solver_us += Time.get_ticks_usec() - start
				pose = solved.pose
				for key in solved:
					if key not in ["pose", "ok"]: state[key] = solved[key]
				if height_weight == 0.0: state.fallback_reason = "unsupported_actual_support_height"
			_contacts[foot_id] = state
	if _skeleton != null:
		for index in pose.size():
			if pose[index] != _baseline.pose[index]:
				_skeleton.set_bone_pose(index, pose[index])
		_skeleton.force_update_all_bone_transforms()
	_last_error = ""
	return true


func _height_weight(height_m: float, foot_id: String) -> float:
	if not is_finite(height_m) or not _calibration.get("feet", {}).has(foot_id): return 0.0
	var minimum: float = float(_calibration.feet[foot_id].native_min_support_height_m)
	var full_high: float = minimum + float(_calibration.thresholds.retain_height_above_native_min_m)
	var high_u: float = clampf((height_m - full_high) / HIGH_SUPPORT_FADE_MARGIN_M, 0.0, 1.0)
	var low_u: float = clampf((height_m - (minimum - LOW_SUPPORT_FADE_MARGIN_M)) / (LOW_SUPPORT_FADE_MARGIN_M - LOW_SUPPORT_FULL_MARGIN_M), 0.0, 1.0)
	return (1.0 - high_u * high_u * (3.0 - 2.0 * high_u)) * low_u * low_u * (3.0 - 2.0 * low_u)


func get_anchor_world() -> Vector3:
	return _base.get_anchor_world()


func get_snapshot() -> Dictionary:
	var result: Dictionary = _baseline.duplicate(true) if not _baseline.is_empty() else _base.get_snapshot()
	var visible: Array = []
	if _skeleton != null:
		for index in _skeleton.get_bone_count():
			visible.append(_skeleton.get_bone_pose(index))
	result.a17_visible_pose = result.get("pose", []).duplicate()
	result.pose = visible
	result.visible_pose = visible.duplicate()
	result.contact_private_destination_start_count = result.get("action_start_count", 0)
	result.action_start_count = _start_count
	result.foot_contact_policy_version = ContactPolicy.VERSION
	result.foot_contact_mode = _mode
	result.foot_contacts = _contacts.duplicate(true)
	result.foot_contact_rig = _solver.get_rig_info()
	result.foot_contact_rig.compatible = _compatible
	result.foot_contact_rig.reason = _rig_reason
	result.foot_contact_calibration_binding = _policy.get_calibration_binding()
	result.foot_contact_performance = _performance.duplicate(true)
	result.foot_contact_rejected = not _contact_error.is_empty()
	result.foot_contact_error = _contact_error
	result.foot_contact_height_bounds = {"high_support_fade_margin_m": HIGH_SUPPORT_FADE_MARGIN_M,
		"low_support_fade_margin_m": LOW_SUPPORT_FADE_MARGIN_M, "low_support_full_margin_m": LOW_SUPPORT_FULL_MARGIN_M}
	result.presentation_error = _last_error
	return result
