extends RefCounted
## Composition over the byte-preserved A1.6 timeline. Checkpoint v3 wraps its
## exact v2 stored state and adds only deterministic transition cursors/identity.

const BaseTimeline = preload("res://AuthoritativeTimeline.gd")
const Policy = preload("res://PoseBlendPolicy.gd")
const CHECKPOINT_VERSION := "hp_link_presentation_checkpoint_v3"
var _base = BaseTimeline.new()
var _policy = Policy.new()
var _pose_state: Dictionary = {}
var _snapshot: Dictionary = {}
var _restored_pose_cursors: Dictionary = {}

func load_recording(raw: Variant, policy_version: String = Policy.VERSION) -> Dictionary:
	_base = BaseTimeline.new()
	_policy = Policy.new()
	_pose_state = {}
	_snapshot = {}
	_restored_pose_cursors = {}
	var loaded: Dictionary = _base.load_recording(raw)
	if not loaded.ok: return loaded
	var configured: Dictionary = _policy.configure(raw, policy_version)
	if not configured.ok:
		_base = BaseTimeline.new()
		return configured
	_pose_state = _policy.initial_state()
	_refresh()
	return {"ok": true, "error": ""}

func _refresh() -> void:
	var current: Dictionary = _base.get_snapshot()
	if current.is_empty():
		_snapshot = {}
		return
	_policy.advance_state(_pose_state, float(current.position_tick))
	current.pose_blend_policy_version = Policy.VERSION
	current.pose_blends = _policy.sample(_pose_state, current.actions, float(current.position_tick))
	for actor in current.actions:
		current.actions[actor].pose_blend = current.pose_blends[actor].duplicate(true)
	_snapshot = current

func seek_tick(value: float) -> void:
	if _snapshot.is_empty() or not is_finite(value): return
	if value < float(_snapshot.position_tick):
		_pose_state = _policy.initial_state()
		_restored_pose_cursors = {}
	_base.seek_tick(value)
	_refresh()

func play() -> void:
	if _snapshot.is_empty(): return
	if _snapshot.position_tick >= _snapshot.end_tick:
		_pose_state = _policy.initial_state()
		_restored_pose_cursors = {}
	_base.play()
	_refresh()

func pause() -> void:
	_base.pause()
	_refresh()

func set_speed(value: float) -> bool:
	var accepted: bool = _base.set_speed(value)
	if accepted: _refresh()
	return accepted

func advance(delta: float) -> void:
	_base.advance(delta)
	_refresh()

func restart() -> void:
	_base.restart()
	_pose_state = _policy.initial_state()
	_restored_pose_cursors = {}
	_refresh()

func get_snapshot() -> Dictionary:
	return _snapshot.duplicate(true)

func get_transition_plan() -> Array:
	return _policy.get_transition_plan()

func get_locomotion_sessions() -> Dictionary:
	return _base.get_locomotion_sessions()

func create_checkpoint() -> Dictionary:
	if _snapshot.is_empty(): return {}
	return {"checkpoint_version": CHECKPOINT_VERSION, "fixture_experiment": BaseTimeline.MARKER,
		"battle_uuid": _snapshot.battle_uuid, "pose_blend_policy_version": Policy.VERSION,
		"transition_plan_binding": _policy.get_binding(), "base_checkpoint": _base.create_checkpoint(),
		"pose_state": _pose_state.duplicate(true)}

func _validate_checkpoint(value: Variant) -> Dictionary:
	var validator = load("res://AuthoritativeRecording.gd").new()
	if _snapshot.is_empty() or not validator._keys(value, ["checkpoint_version", "fixture_experiment", "battle_uuid", "pose_blend_policy_version", "transition_plan_binding", "base_checkpoint", "pose_state"]):
		return {"ok": false, "error": "Malformed pose presentation checkpoint; v1/v2 must not be reinterpreted"}
	if value.checkpoint_version != CHECKPOINT_VERSION or value.fixture_experiment != BaseTimeline.MARKER or value.battle_uuid != _snapshot.battle_uuid or value.pose_blend_policy_version != Policy.VERSION or value.transition_plan_binding != _policy.get_binding():
		return {"ok": false, "error": "Unsupported pose checkpoint or mismatched policy/recording"}
	var base_result: Dictionary = _base._validate_checkpoint(value.base_checkpoint)
	if not base_result.ok: return base_result
	var expected: Dictionary = _policy.initial_state()
	_policy.advance_state(expected, base_result.clock.position_tick)
	if not _base._same_json(value.pose_state, expected):
		return {"ok": false, "error": "Pose checkpoint contradicts its deterministic transition prefix"}
	return {"ok": true, "error": "", "clock": base_result.clock}

func restore_checkpoint(value: Variant) -> Dictionary:
	var validated: Dictionary = _validate_checkpoint(value)
	if not validated.ok: return validated
	var restored: Dictionary = _base.restore_checkpoint(value.base_checkpoint)
	if not restored.ok: return restored
	# Restore actual validated stored cursors, then consume only future transitions.
	_pose_state = value.pose_state.duplicate(true)
	_restored_pose_cursors = {}
	for actor in _pose_state:
		_pose_state[actor].cursor = int(_pose_state[actor].cursor)
		_restored_pose_cursors[actor] = _pose_state[actor].cursor
	_refresh()
	return {"ok": true, "error": ""}

func seek_from_checkpoint(value: Variant, target_tick: float) -> Dictionary:
	var validated: Dictionary = _validate_checkpoint(value)
	if not validated.ok: return validated
	if not is_finite(target_tick) or target_tick < validated.clock.position_tick:
		return {"ok": false, "error": "Pose checkpoint suffix target precedes its exact clock"}
	var restored: Dictionary = restore_checkpoint(value)
	if not restored.ok: return restored
	seek_tick(target_tick)
	return {"ok": true, "error": ""}

func get_checkpoint_debug() -> Dictionary:
	var result: Dictionary = _base.get_checkpoint_debug()
	result.restored_pose_cursors = _restored_pose_cursors.duplicate(true)
	result.current_pose_state = _pose_state.duplicate(true)
	return result
