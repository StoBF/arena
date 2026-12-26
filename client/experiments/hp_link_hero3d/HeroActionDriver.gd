extends RefCounted
## Isolated action owner. No HP-link event is accepted by this API. Production
## Hero3D selects existing clips; this adapter samples their absolute phase.
const Mapper = preload("res://scripts/combat_replay/CombatAnimationMapper.gd")
const Timing = preload("res://scripts/combat_replay/AnimationTimingPolicy.gd")
const Orientation = preload("res://scripts/presentation/HeroModelOrientation.gd")
var _mapper = Mapper.new()
var _combatant: Node3D
var _hero: Node3D
var _player: AnimationPlayer
var _skeleton: Skeleton3D
var _instance_id: String = ""
var _logical_action: String = ""
var _clip: StringName = &""
var _speed: float = 1.0
var _clip_time: float = 0.0
var _phase: float = 0.0
var _start_count: int = 0
var _rest_transforms: Dictionary = {}

func bind(combatant: Node3D) -> Dictionary:
	_combatant = combatant
	_hero = combatant.get("_hero_visual") as Node3D
	if _hero == null or not _hero.has_method("play_action"):
		return {"ok": false, "error": "Actual Hero3D presentation is required"}
	_player = _mapper.find_animation_player(_hero)
	_skeleton = _find_skeleton(_hero)
	_instance_id = ""
	_start_count = 0
	_rest_transforms.clear()
	_capture_transforms(_hero)
	if _player != null:
		_player.callback_mode_process = AnimationMixer.ANIMATION_CALLBACK_MODE_PROCESS_MANUAL
	return {"ok": true, "error": "", "fallback": _player == null or _skeleton == null}

func _find_skeleton(node: Node) -> Skeleton3D:
	if node is Skeleton3D:
		return node as Skeleton3D
	for child in node.get_children():
		var found: Skeleton3D = _find_skeleton(child)
		if found != null:
			return found
	return null

func _capture_transforms(node: Node) -> void:
	if node is Node3D:
		_rest_transforms[node] = (node as Node3D).transform
	for child in node.get_children():
		_capture_transforms(child)

func sync(action: Dictionary, time_ms: float, position_cm: Vector3, facing_deg: float = 0.0) -> void:
	if _combatant == null or not is_instance_valid(_combatant) or action.is_empty():
		return
	# Presentation transforms are deliberately independent of production MOVE
	# handlers, which also own locomotion selection and can replace an action.
	_combatant.position = position_cm / 100.0
	var model_holder: Node3D = _combatant.get("_model_holder") as Node3D
	if model_holder != null:
		var angle: float = deg_to_rad(facing_deg)
		Orientation.face_world_direction(model_holder, Vector3(cos(angle), 0.0, sin(angle)))
	var new_instance: bool = str(action.instance_id) != _instance_id
	var start_ms: float = float(action.start_tick) * 1000.0 / float(action.tick_rate)
	var duration_ms: float = maxf(1.0, float(action.end_tick - action.start_tick) * 1000.0 / float(action.tick_rate))
	if new_instance:
		_instance_id = str(action.instance_id)
		_logical_action = str(action.logical_action)
		_start_count += 1
		_hero.call("play_action", _logical_action, {"event_time_ms": start_ms, "duration_ms": duration_ms})
		if _player != null:
			_clip = _mapper.selected_animation_name(_player, _logical_action)
			if _clip != &"":
				var length_ms: float = _player.get_animation(_clip).length * 1000.0
				_speed = 1.0 if _mapper.action_loops(_logical_action) else float(Timing.timing(length_ms, duration_ms).speed)
				# A distinct instance restarts even when it selects the same clip.
				_player.speed_scale = 1.0
				_player.play(_clip, 0.0, _speed)
	if _player == null or _clip == &"":
		return
	var clip_length: float = _player.get_animation(_clip).length
	var elapsed: float = maxf(0.0, time_ms - start_ms) / 1000.0
	_clip_time = fposmod(elapsed * _speed, clip_length) if _mapper.action_loops(_logical_action) and clip_length > 0.0 else minf(elapsed * _speed, clip_length)
	_phase = _clip_time / clip_length if clip_length > 0.0 else 0.0
	# Reset unkeyed tracks to the captured presentation bind transform so the
	# exact same sample cannot depend on which other clip was viewed beforehand.
	for node in _rest_transforms:
		if is_instance_valid(node):
			(node as Node3D).transform = _rest_transforms[node]
	if _skeleton != null:
		_skeleton.reset_bone_poses()
	_player.callback_mode_process = AnimationMixer.ANIMATION_CALLBACK_MODE_PROCESS_MANUAL
	_player.seek(_clip_time, true)

func get_anchor_world() -> Vector3:
	if _combatant == null or not is_instance_valid(_combatant):
		return Vector3.ZERO
	return _combatant.global_position + Vector3(0, 1.15, 0)

func get_snapshot() -> Dictionary:
	var pose: Array = []
	if _skeleton != null:
		for index in _skeleton.get_bone_count():
			pose.append(_skeleton.get_bone_pose(index))
	var visual: Dictionary = _hero.call("get_visual_status") if _hero != null and _hero.has_method("get_visual_status") else {}
	var actual_time: float = _player.current_animation_position if _player != null and _clip != &"" else 0.0
	var actual_clip: String = str(_player.assigned_animation) if _player != null else ""
	var actual_phase: float = actual_time / _player.current_animation_length if _player != null and _player.current_animation_length > 0.0 else 0.0
	return {"instance_id": _instance_id, "logical_action": _logical_action, "clip": actual_clip, "clip_time": actual_time, "requested_clip_time": _clip_time, "phase": actual_phase, "speed": _speed, "pose": pose, "world_position": _combatant.global_position if _combatant != null else Vector3.ZERO, "anchor_world": get_anchor_world(), "action_start_count": _start_count, "visual": visual, "fallback": _player == null or _skeleton == null}
