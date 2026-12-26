extends RefCounted
## Visual-only adapter around the unchanged A1.4 actual-rig sampler.
## Server action identity is retained externally. A stable gait identity owns
## only the internal locomotion pose sample, never movement or gameplay state.

const BaseDriver = preload("res://HeroActionDriver.gd")
const Mapper = preload("res://scripts/combat_replay/CombatAnimationMapper.gd")
const Timing = preload("res://scripts/combat_replay/AnimationTimingPolicy.gd")
const POLICY_VERSION := "locomotion_visual_policy_v1"

var _base = BaseDriver.new()
var _mapper = Mapper.new()
var _player: AnimationPlayer
var _original_action: Dictionary = {}
var _gait: Dictionary = {}
var _gait_clip: StringName = &""
var _gait_clip_length_seconds := 0.0
var _last_error := ""
var _using_gait := false


func bind(combatant: Node3D) -> Dictionary:
	_original_action = {}
	_gait = {}
	_gait_clip = &""
	_gait_clip_length_seconds = 0.0
	_last_error = ""
	_using_gait = false
	var result: Dictionary = _base.bind(combatant)
	var hero: Node = combatant.get("_hero_visual")
	_player = _mapper.find_animation_player(hero) if hero != null else null
	return result


func sync(action: Dictionary, time_ms: float, position_cm: Vector3, facing_deg: float = 0.0) -> bool:
	if action.is_empty():
		_last_error = "An original selected action is required"
		return false
	var candidate: Variant = action.get("gait", {})
	var validation_error := _validate_gait(candidate, action)
	if not validation_error.is_empty():
		_last_error = validation_error
		return false
	_last_error = ""
	_original_action = action.duplicate(true)
	_gait = candidate.duplicate(true)
	_update_gait_clip()
	_using_gait = action.get("action_type", "") == "move" and bool(_gait.get("active", false))
	if _using_gait:
		# This temporary copy is presentation input only. The original recording,
		# selected action, IDs, clocks and provenance are never rewritten.
		var visual_action: Dictionary = action.duplicate(true)
		visual_action.instance_id = "@gait-pose/" + str(_gait.gait_session_id)
		visual_action.start_tick = 0.0
		# The old driver reads a duration for every clip, but loops explicitly use
		# native rate 1 and are manually sampled by the integrated clock below.
		# Use the actual imported period rather than an arbitrary duration.
		visual_action.end_tick = _gait_clip_length_seconds * float(action.tick_rate)
		visual_action.logical_action = str(_gait.logical_hint)
		_base.sync(visual_action, float(_gait.phase_clock_seconds) * 1000.0, position_cm, facing_deg)
	elif action.get("action_type", "") == "move" and _mapper.canonical_action(str(action.get("logical_action", ""))) == "move" and not _gait.is_empty():
		# STOP and zero-distance policy boundaries can occur while the original
		# MOVE remains selected. Sample idle without rewriting that server row.
		# The private owner is stable across later inactive MOVE descriptors.
		var idle_action: Dictionary = action.duplicate(true)
		var idle_origin_tick: float = maxf(0.0, float(_gait.get("session_end_tick", 0.0)))
		var idle_clip: StringName = _mapper.selected_animation_name(_player, "idle") if _player != null else &""
		var idle_length: float = _player.get_animation(idle_clip).length if _player != null and idle_clip != &"" and _player.has_animation(idle_clip) else 0.0
		idle_action.instance_id = "@gait-idle/" + JSON.stringify([str(_gait.actor_id), str(_gait.gait_session_id), idle_origin_tick])
		idle_action.logical_action = "idle"
		idle_action.start_tick = idle_origin_tick
		idle_action.end_tick = idle_origin_tick + idle_length * float(action.tick_rate)
		_base.sync(idle_action, time_ms, position_cm, facing_deg)
	else:
		# Existing full-body priority and timing are preserved exactly. Logical
		# gait time can still progress underneath an attack/hit without blending.
		_base.sync(action, time_ms, position_cm, facing_deg)
	return true


func _update_gait_clip() -> void:
	_gait_clip = &""
	_gait_clip_length_seconds = 0.0
	if _player == null or str(_gait.get("gait_session_id", "")).is_empty():
		return
	_gait_clip = _mapper.selected_animation_name(_player, str(_gait.get("logical_hint", "move")))
	if _gait_clip != &"" and _player.has_animation(_gait_clip):
		_gait_clip_length_seconds = _player.get_animation(_gait_clip).length


func _validate_gait(value: Variant, action: Dictionary) -> String:
	if not value is Dictionary:
		return "Malformed locomotion presentation descriptor"
	# No gait metadata is a supported legacy sampling mode for this adapter.
	# The A1.6 timeline always supplies its independently versioned descriptor.
	if value.is_empty():
		return ""
	if value.get("policy_version", "") != POLICY_VERSION:
		return "Unsupported locomotion presentation policy"
	for field in ["gait_session_id", "actor_id", "logical_hint", "active_move_instance_id"]:
		if not value.has(field) or not value[field] is String:
			return "Invalid locomotion identity field: " + field
	if typeof(value.get("active")) != TYPE_BOOL:
		return "Invalid locomotion active flag"
	for field in ["phase_clock_seconds", "playback_rate", "reference_speed_cm_s", "current_speed_cm_s"]:
		if not value.has(field) or not _finite_nonnegative(value[field]):
			return "Invalid locomotion numeric field: " + field
	if value.actor_id != action.get("actor_id", ""):
		return "Locomotion descriptor belongs to another actor"
	if value.active:
		if value.gait_session_id.is_empty() or value.active_move_instance_id.is_empty() or value.reference_speed_cm_s <= 0.0:
			return "Active gait lacks a source movement or speed reference"
		if value.playback_rate < Timing.MIN_SPEED or value.playback_rate > Timing.MAX_SPEED:
			return "Locomotion rate exceeds the supported visual policy"
		if _mapper.canonical_action(value.logical_hint) != "move":
			return "Active gait requires a compatible locomotion clip family"
		if action.get("action_type", "") == "move" and value.active_move_instance_id != action.instance_id:
			return "Selected MOVE identity differs from the active gait provenance"
	return ""


func _finite_nonnegative(value: Variant) -> bool:
	return (typeof(value) == TYPE_INT or typeof(value) == TYPE_FLOAT) and is_finite(float(value)) and float(value) >= 0.0


func get_anchor_world() -> Vector3:
	return _base.get_anchor_world()


func get_snapshot() -> Dictionary:
	var result: Dictionary = _base.get_snapshot()
	result.presentation_pose_action = str(result.get("logical_action", ""))
	# External identity always means the selected original action, not the
	# stable internal gait pose owner passed to the unchanged base sampler.
	if not _original_action.is_empty():
		result.instance_id = str(_original_action.instance_id)
		result.logical_action = str(_original_action.logical_action)
	var clock: float = float(_gait.get("phase_clock_seconds", 0.0))
	var gait_clip_time: float = fposmod(clock, _gait_clip_length_seconds) if _gait_clip_length_seconds > 0.0 else 0.0
	var gait_phase: float = gait_clip_time / _gait_clip_length_seconds if _gait_clip_length_seconds > 0.0 else 0.0
	var gait: Dictionary = _gait.duplicate(true)
	gait.clip = str(_gait_clip)
	gait.clip_length_seconds = _gait_clip_length_seconds
	gait.clip_time = gait_clip_time
	gait.logical_phase = gait_phase
	gait.pose_is_selected = _using_gait
	result.gait = gait
	result.gait_session_id = str(_gait.get("gait_session_id", ""))
	result.gait_phase = gait_phase
	result.gait_pose_is_selected = _using_gait
	result.clip_length_seconds = _player.current_animation_length if _player != null and not str(result.clip).is_empty() else 0.0
	result.presentation_error = _last_error
	return result
