extends RefCounted
## Contact v4 composes the unchanged pose v3 checkpoint and restores validated
## per-foot episode cursors. Anchor recipes remain immutable plan data.

const BaseTimeline = preload("res://PoseBlendTimeline.gd")
const RecordingTimeline = preload("res://AuthoritativeTimeline.gd")
const Policy = preload("res://FootContactPolicy.gd")
const CHECKPOINT_VERSION := "hp_link_presentation_checkpoint_v4"
var _base = BaseTimeline.new()
var _policy = Policy.new()
var _contact_state: Dictionary = {}
var _snapshot: Dictionary = {}
var _restored_contact_cursors: Dictionary = {}
var _expected_sample: Dictionary = {}
var _expected_tick := -INF
var _json_validator = RecordingTimeline.new()

func load_recording(raw: Variant, policy_version: String = Policy.VERSION, calibration: Variant = null, floor_mode: String = "flat") -> Dictionary:
	_base = BaseTimeline.new(); _policy = Policy.new()
	_contact_state = {}; _snapshot = {}; _restored_contact_cursors = {}
	_expected_sample = {}; _expected_tick = -INF
	var loaded: Dictionary = _base.load_recording(raw)
	if not loaded.ok: return loaded
	var configured: Dictionary = _policy.configure(raw, calibration, policy_version, floor_mode)
	if not configured.ok:
		_base = BaseTimeline.new()
		return configured
	_contact_state = _policy.initial_state()
	_refresh()
	return {"ok": true, "error": ""}

func _refresh() -> void:
	var current: Dictionary = _base.get_snapshot()
	if current.is_empty():
		_snapshot = {}
		return
	_policy.advance_state(_contact_state, float(current.position_tick))
	current.foot_contact_policy_version = Policy.VERSION
	current.contacts = _policy.sample(_contact_state, float(current.position_tick))
	for actor in current.actions:
		current.actions[actor].foot_contact = current.contacts[actor].duplicate(true)
	_snapshot = current

func seek_tick(value: float) -> void:
	if _snapshot.is_empty() or not is_finite(value): return
	if value < float(_snapshot.position_tick):
		_contact_state = _policy.initial_state()
		_restored_contact_cursors = {}
	_base.seek_tick(value)
	_refresh()

func play() -> void:
	if _snapshot.is_empty(): return
	if _snapshot.position_tick >= _snapshot.end_tick:
		_contact_state = _policy.initial_state()
		_restored_contact_cursors = {}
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
	_contact_state = _policy.initial_state()
	_restored_contact_cursors = {}
	_refresh()

func get_snapshot() -> Dictionary:
	return _snapshot.duplicate(true)

func get_transition_plan() -> Array:
	return _base.get_transition_plan()

func get_locomotion_sessions() -> Dictionary:
	return _base.get_locomotion_sessions()

func get_contact_plan() -> Dictionary:
	return _policy.get_contact_plan()

func get_calibration() -> Dictionary:
	return _policy.get_calibration()

func validate_contact_descriptor(value: Variant, action: Dictionary, time_ms: float) -> String:
	var structural: String = _policy.validate_contact_descriptor(value, action, time_ms)
	if not structural.is_empty(): return structural
	if value.is_empty(): return "Missing descriptor for configured contact timeline"
	if _snapshot.is_empty() or not _contact_state.has(value.actor_id): return "Contact descriptor has no validated encounter actor"
	var expected: Dictionary
	if value.sample_tick == _snapshot.position_tick:
		expected = _snapshot.contacts[value.actor_id]
	else:
		if value.sample_tick != _expected_tick:
			var expected_state: Dictionary = _policy.initial_state()
			_policy.advance_state(expected_state, float(value.sample_tick))
			_expected_sample = _policy.sample(expected_state, float(value.sample_tick))
			_expected_tick = float(value.sample_tick)
		expected = _expected_sample[value.actor_id]
	if not _json_validator._same_json(value, expected): return "Contact descriptor differs from the immutable validated episode/anchor plan"
	return ""

func create_checkpoint() -> Dictionary:
	if _snapshot.is_empty(): return {}
	return {"checkpoint_version": CHECKPOINT_VERSION, "fixture_experiment": RecordingTimeline.MARKER,
		"battle_uuid": _snapshot.battle_uuid, "foot_contact_policy_version": Policy.VERSION,
		"calibration_binding": _policy.get_calibration_binding(), "contact_plan_binding": _policy.get_binding(),
		"base_checkpoint": _base.create_checkpoint(),
		"contact_state": _policy.checkpoint_state(_contact_state, float(_snapshot.position_tick))}

func _validate_checkpoint(value: Variant) -> Dictionary:
	if _snapshot.is_empty() or not Policy._keys(value, ["checkpoint_version", "fixture_experiment", "battle_uuid", "foot_contact_policy_version", "calibration_binding", "contact_plan_binding", "base_checkpoint", "contact_state"]):
		return {"ok": false, "error": "Malformed contact checkpoint; older versions must not be reinterpreted"}
	if value.checkpoint_version != CHECKPOINT_VERSION or value.fixture_experiment != RecordingTimeline.MARKER or value.battle_uuid != _snapshot.battle_uuid or value.foot_contact_policy_version != Policy.VERSION or value.calibration_binding != _policy.get_calibration_binding() or value.contact_plan_binding != _policy.get_binding():
		return {"ok": false, "error": "Unsupported contact checkpoint or mismatched calibration/recording/policy"}
	var base_result: Dictionary = _base._validate_checkpoint(value.base_checkpoint)
	if not base_result.ok: return base_result
	var expected: Dictionary = _policy.initial_state()
	_policy.advance_state(expected, float(base_result.clock.position_tick))
	var encoded: Dictionary = _policy.checkpoint_state(expected, float(base_result.clock.position_tick))
	if not _json_validator._same_json(value.contact_state, encoded):
		return {"ok": false, "error": "Contact checkpoint contradicts its exact deterministic episode/anchor prefix"}
	return {"ok": true, "error": "", "clock": base_result.clock}

func restore_checkpoint(value: Variant) -> Dictionary:
	var validated: Dictionary = _validate_checkpoint(value)
	if not validated.ok: return validated
	var restored: Dictionary = _base.restore_checkpoint(value.base_checkpoint)
	if not restored.ok: return restored
	# Restore the actual validated stored cursors; later advance consumes only suffix.
	_contact_state = _policy.restore_cursors(value.contact_state)
	_restored_contact_cursors = _contact_state.duplicate(true)
	_refresh()
	return {"ok": true, "error": ""}

func seek_from_checkpoint(value: Variant, target_tick: float) -> Dictionary:
	var validated: Dictionary = _validate_checkpoint(value)
	if not validated.ok: return validated
	if not is_finite(target_tick) or target_tick < validated.clock.position_tick:
		return {"ok": false, "error": "Contact checkpoint suffix target precedes its exact clock"}
	var restored: Dictionary = restore_checkpoint(value)
	if not restored.ok: return restored
	seek_tick(target_tick)
	return {"ok": true, "error": ""}

func get_checkpoint_debug() -> Dictionary:
	var result: Dictionary = _base.get_checkpoint_debug()
	result.restored_contact_cursors = _restored_contact_cursors.duplicate(true)
	result.current_contact_state = _contact_state.duplicate(true)
	return result
