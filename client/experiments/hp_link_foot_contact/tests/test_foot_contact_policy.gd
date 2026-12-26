extends SceneTree
## Absolute episode inference over the unmodified recording; unsupported motion
## histories below are explicitly labeled synthetic interval controls.

const Timeline = preload("res://FootContactTimeline.gd")
const Policy = preload("res://FootContactPolicy.gd")
const Base = preload("res://PoseBlendTimeline.gd")
const JsonModel = preload("res://AuthoritativeTimeline.gd")
const PATH := "res://fixtures/authoritative_encounter.json"
var _checks := 0
var _failures := 0
var _raw: Dictionary = {}
var _model = Timeline.new()
var _json = JsonModel.new()
var _policy = Policy.new()
var _plan: Dictionary = {}

func _initialize() -> void:
	_run.call_deferred()

func _check(condition: bool, label: String) -> void:
	_checks += 1
	if condition: print("PASS " + label)
	else:
		_failures += 1
		push_error("FAIL " + label)

func _run() -> void:
	var bytes := FileAccess.get_file_as_string(PATH)
	_raw = JSON.parse_string(bytes)
	var loaded: Dictionary = _model.load_recording(_raw)
	_check(loaded.ok, "genuine unchanged encounter loads deterministic independent foot policy: " + loaded.error)
	if loaded.ok:
		_check(_policy.load_calibration().ok, "actual native midpoint calibration loads")
		_plan = _model.get_contact_plan()
		_test_calibration()
		_test_plan()
		_test_synthetic_intervals()
		_test_base_invariance()
		_test_descriptor_validation()
		_test_checkpoint()
		_test_clocks()
		_test_safe_disable()
		_check(FileAccess.get_file_as_string(PATH) == bytes, "contact tests leave original recording bytes unchanged")
	print("FOOT_CONTACT_POLICY_TESTS checks=%d failures=%d" % [_checks, _failures])
	quit(0 if _failures == 0 else 1)

func _test_calibration() -> void:
	var calibration: Dictionary = _policy.get_calibration()
	_check(calibration.feet.left.support_bones != calibration.feet.right.support_bones and calibration.feet.left.enter_phase_bands != calibration.feet.right.enter_phase_bands, "independent measured left/right support definitions and native phase priors")
	var controls: Array = []
	var changed: Dictionary = calibration.duplicate(true); changed.calibration_version = "future"; controls.append(changed)
	changed = calibration.duplicate(true); changed.period_seconds = true; controls.append(changed)
	changed = calibration.duplicate(true); changed.period_seconds = NAN; controls.append(changed)
	changed = calibration.duplicate(true); changed.rig_rest_fingerprint = "bad"; controls.append(changed)
	changed = calibration.duplicate(true); changed.feet.left.enter_phase_bands = [[0.8, 0.9]]; controls.append(changed)
	changed = calibration.duplicate(true); changed.feet.left.retain_phase_bands = [[0.2, 0.1]]; controls.append(changed)
	changed = calibration.duplicate(true); changed.feet.right.support_bones = calibration.feet.left.support_bones; controls.append(changed)
	changed = calibration.duplicate(true); changed.feet.right.upper_leg_length_m = 0; controls.append(changed)
	changed = calibration.duplicate(true); changed.flat_floor_y_m = 1; controls.append(changed)
	for index in range(controls.size()):
		var parser = Policy.new()
		_check(not parser.load_calibration(controls[index]).ok and parser.get_calibration().is_empty(), "malformed calibration rejected and cleared " + str(index))
	calibration.clear()
	_check(not _policy.get_calibration().is_empty(), "calibration inspection is a defensive copy")
	_check(not Policy.phase_in_bands(0.2, [[0.1, 0.2]]) and Policy.phase_in_bands(0.1, [[0.1, 0.2]]), "native phase intervals are half-open without frame hysteresis")

func _test_plan() -> void:
	var base = Base.new(); base.load_recording(_raw)
	var ids := {}; var confirmed := 0; var candidate_only := 0
	for actor in _plan:
		for side in Policy.SIDES:
			var previous := -1.0
			for row in _plan[actor][side]:
				_check(not ids.has(row.episode_id) and row.candidate_tick >= previous and row.end_tick > row.candidate_tick, "finite chronological independent episode " + row.episode_id)
				ids[row.episode_id] = true; previous = float(row.end_tick)
				if row.start_tick < 0.0:
					candidate_only += 1
					_check(row.anchor_sample.is_empty() and row.release_tick == -1.0, "unconfirmed candidate never acquires an anchor " + row.episode_id)
					continue
				confirmed += 1
				_check(row.end_tick <= float(row.start_tick) + Policy.MAX_STANCE_MS * float(_raw.tick_rate) / 1000.0 and row.release_tick >= row.start_tick and row.release_tick < row.end_tick, "confirmed contact lifetime and release bounded " + row.episode_id)
				base.seek_tick(float(row.start_tick)); var at: Dictionary = base.get_snapshot()
				var position: Vector3 = at.motion[actor].position_cm
				_check(_json._same_json(row.anchor_sample.action, at.actions[actor]) and row.anchor_sample.position_cm == [position.x, position.y, position.z] and row.anchor_sample.facing_deg == at.motion[actor].facing_deg and row.anchor_sample.time_ms == at.time_ms, "anchor recipe is exact original A17 boundary pose/world state " + row.episode_id)
				_check(Policy.contact_weight(row, row.start_tick, _raw.tick_rate) == 0.0 and Policy.contact_weight(row, row.end_tick, _raw.tick_rate) == 0.0, "smooth anchor acquisition/release endpoints " + row.episode_id)
				for tick in [row.candidate_tick, row.start_tick, (row.start_tick + row.release_tick) * 0.5, row.release_tick, row.end_tick]:
					_model.seek_tick(tick); var sample: Dictionary = _model.get_snapshot()
					_check(_model.validate_contact_descriptor(sample.contacts[actor], sample.actions[actor], sample.time_ms).is_empty(), "plan descriptor validates at candidate/stance/release boundary " + str(tick))
	_check(confirmed > 0, "actual recording produces measured-prior confirmed contact episodes")
	print("FOOT_CONTACT_EPISODE_COUNTS " + JSON.stringify({"confirmed": confirmed, "candidate_only": candidate_only, "total": ids.size()}))
	var copied: Dictionary = _model.get_contact_plan(); copied.clear()
	_check(not _model.get_contact_plan().is_empty(), "contact plan inspection cannot mutate immutable anchors")

func _interval(start: float, finish: float, clock: float, rate: float, enter: bool, retain: bool, eligible: bool = true, reason: String = "", gait: String = "synthetic:gait") -> Dictionary:
	return {"start_tick": start, "end_tick": finish, "clock_start": clock, "clock_end": clock + (finish - start) * rate / 10.0, "rate": rate, "enter": enter, "retain": retain, "eligible": eligible, "reason": reason, "gait_session_id": gait}

func _test_synthetic_intervals() -> void:
	var controls: Array = [_interval(0, 0.05, 0.0, 1.0, true, true), _interval(0.05, 0.15, 0.005, 1.0, false, true), _interval(0.15, 1.0, 0.015, 0.75, true, true), _interval(1.0, 1.2, 0.07875, 1.0, false, false)]
	var rows: Array = Policy.compile_intervals(controls, "synthetic", "left", 10, "SYNTHETIC")
	_check(rows.size() == 1 and rows[0].start_tick == 0.1 and rows[0].end_tick == 1.0, "SYNTHETIC: native dwell bridges entry flicker under retention across speed/MOVE seams")
	# Final A1.8 envelope is 80 ms: 100 ms exit minus 80 ms = 20 ms.
	_check(absf(rows[0].release_tick - 0.2) < 1e-12 and rows[0].release_reason == "native_phase_exit", "SYNTHETIC: known native exit receives bounded 80ms smooth release")
	_check(Policy.contact_weight(rows[0], 0.2, 10) > 0 and Policy.contact_weight(rows[0], 0.9, 10) > 0, "SYNTHETIC: acquisition/release retain positive interior weight")
	rows = Policy.compile_intervals([_interval(0, 0.05, 0, 1, true, true), _interval(0.05, 1, 0.005, 1, false, false)], "synthetic", "left", 10, "SYNTHETIC")
	_check(rows.size() == 1 and rows[0].start_tick == -1.0, "SYNTHETIC: insufficient native dwell never confirms contact")
	rows = Policy.compile_intervals([_interval(0, 8, 0, 1, true, true)], "synthetic", "right", 10, "SYNTHETIC")
	_check(rows.size() == 1 and rows[0].end_tick == 2.1 and rows[0].release_reason == "maximum_stance_duration", "SYNTHETIC: maximum stance cannot continuously reanchor inside one retain interval")
	for reason in ["sharp_turn", "unsupported_root_height", "forced_displacement", "action_priority:knockdown", "action_priority:get_up", "action_priority:death", "unsupported_terrain", "actor_unavailable", "gait_inactive"]:
		rows = Policy.compile_intervals([_interval(0, 1, 0, 1, true, true), _interval(1, 2, 0.1, 1, false, false, false, reason)], "synthetic", "left", 10, "SYNTHETIC")
		_check(rows.size() == 1 and rows[0].end_tick == 1.0 and rows[0].release_reason == reason and Policy.contact_weight(rows[0], 1.0, 10) == 0.0, "SYNTHETIC: eligibility barrier releases without stale anchor " + reason)
	rows = Policy.compile_intervals([_interval(0, 1, 0, 1, true, true), _interval(1, 2, 0, 1, true, true, true, "", "new:gait")], "synthetic", "left", 10, "SYNTHETIC")
	_check(rows.size() == 2 and rows[0].gait_session_id != rows[1].gait_session_id and rows[0].episode_id != rows[1].episode_id, "SYNTHETIC: new gait session cannot inherit previous anchor identity")

func _without_contact(value: Dictionary) -> Dictionary:
	var result: Dictionary = value.duplicate(true)
	result.erase("contacts"); result.erase("foot_contact_policy_version")
	for action in result.actions.values(): action.erase("foot_contact")
	return result

func _test_base_invariance() -> void:
	var base = Base.new(); base.load_recording(_raw)
	for tick in [-1.0, 0.0, 0.7, 1.5, 4.5, 10.5, 11.0, 19.2, 35.9, 36.4, 47.5, 60.0, 67.0, 69.7, 70.5, 80.5, 81.0]:
		_model.seek_tick(tick); base.seek_tick(tick)
		_check(_json._same_json(_without_contact(_model.get_snapshot()), base.get_snapshot()), "original pose/gait/action IDs/world/HP/link playback exact at " + str(tick))
	var copied: Dictionary = _model.get_snapshot(); copied.contacts.clear()
	_check(not _model.get_snapshot().contacts.is_empty(), "contact snapshot is a defensive copy")

func _confirmed() -> Dictionary:
	for actor in _plan:
		for side in Policy.SIDES:
			for row in _plan[actor][side]:
				if row.start_tick >= 0.0 and row.end_tick > row.start_tick: return row
	return {}

func _test_descriptor_validation() -> void:
	var row: Dictionary = _confirmed()
	if row.is_empty(): return
	_model.seek_tick((row.start_tick + row.end_tick) * 0.5)
	var state: Dictionary = _model.get_snapshot(); var original: Dictionary = state.contacts[row.actor_id]
	var controls: Array = []
	var changed: Dictionary = original.duplicate(true); changed.policy_version = "future"; controls.append(changed)
	changed = original.duplicate(true); changed.sample_tick += 0.1; controls.append(changed)
	changed = original.duplicate(true); changed[row.foot_id].weight = true; controls.append(changed)
	changed = original.duplicate(true); changed[row.foot_id].weight += 0.000001; controls.append(changed)
	changed = original.duplicate(true); changed[row.foot_id].anchor_sample.position_cm[0] += 1; controls.append(changed)
	changed = original.duplicate(true); changed[row.foot_id].anchor_sample.facing_deg += 1; controls.append(changed)
	changed = original.duplicate(true); changed[row.foot_id].anchor_sample.action.instance_id += ":forged"; controls.append(changed)
	changed = original.duplicate(true); changed[row.foot_id].episode_id += ":forged"; controls.append(changed)
	changed = original.duplicate(true); changed[row.foot_id].anchor_sample.action.pose_blend.weight = 0.123; controls.append(changed)
	for index in range(controls.size()):
		_check(not _model.validate_contact_descriptor(controls[index], state.actions[row.actor_id], state.time_ms).is_empty(), "configured immutable plan rejects forged contact/anchor/provenance " + str(index))
	_check(_model.get_snapshot() == state, "descriptor validation never changes authoritative playback or contact cursors")

func _test_checkpoint() -> void:
	for tick in [0.23750000000000002, 0.8, 1.9, 3.141592653589793, 36.4, 69.8, 70.5]:
		_model.pause(); _model.seek_tick(tick)
		var before: Dictionary = _model.get_snapshot(); var checkpoint: Dictionary = _model.create_checkpoint()
		var roundtrip: Dictionary = JSON.parse_string(JSON.stringify(checkpoint, "", true, true))
		_model.seek_tick(80.5)
		var restored: Dictionary = _model.restore_checkpoint(roundtrip)
		_check(restored.ok and _json._same_json(_model.get_snapshot(), before), "v4 JSON checkpoint restores exact clock/contact/anchor/pose state " + str(tick) + " " + restored.error)
		_check(not _model.get_checkpoint_debug().restored_contact_cursors.is_empty(), "checkpoint seeds actual stored per-foot cursors " + str(tick))
		var expected = Timeline.new(); expected.load_recording(_raw); expected.seek_tick(tick + 0.25)
		var suffix: Dictionary = _model.seek_from_checkpoint(roundtrip, tick + 0.25)
		_check(suffix.ok and _json._same_json(_model.get_snapshot(), expected.get_snapshot()), "validated stored contact suffix equals direct absolute seek " + str(tick))
	var checkpoint: Dictionary = _model.create_checkpoint(); var before: Dictionary = _model.get_snapshot()
	var controls: Array = []
	for version in ["hp_link_presentation_checkpoint_v1", "hp_link_presentation_checkpoint_v2", "hp_link_presentation_checkpoint_v3", "future"]:
		var old: Dictionary = checkpoint.duplicate(true); old.checkpoint_version = version; controls.append(old)
	var changed: Dictionary = checkpoint.duplicate(true); changed.calibration_binding = "forged"; controls.append(changed)
	changed = checkpoint.duplicate(true); changed.contact_plan_binding = "forged"; controls.append(changed)
	changed = checkpoint.duplicate(true); changed.contact_state.a0.left.cursor = true; controls.append(changed)
	changed = checkpoint.duplicate(true); changed.contact_state.a0.left.weight = "f64le:000000000000f03f"; controls.append(changed)
	changed = checkpoint.duplicate(true); changed.contact_state.a0.left.anchor_binding = "forged"; controls.append(changed)
	changed = checkpoint.duplicate(true); changed.contact_state.a0.left.latest_episode_id += ":forged"; controls.append(changed)
	for index in range(controls.size()):
		_check(not _model.restore_checkpoint(controls[index]).ok and _model.get_snapshot() == before, "forged/old contact checkpoint rejected atomically " + str(index))
	_check(not _model.seek_from_checkpoint(checkpoint, -1).ok and _model.get_snapshot() == before, "checkpoint suffix cannot rewind behind stored clock")

func _test_clocks() -> void:
	_model.restart(); _model.pause(); _model.seek_tick(0.8)
	var paused: Dictionary = _model.get_snapshot(); _model.advance(0.1)
	_check(_model.get_snapshot() == paused, "pause freezes contact weight/anchor/absolute phase")
	_model.play(); _model.set_speed(0.5); _model.advance(0.02); _model.pause()
	var slow: Dictionary = _model.get_snapshot()
	_model.seek_tick(0.8); _model.set_speed(2); _model.play(); _model.advance(0.005); _model.pause()
	var fast: Dictionary = _model.get_snapshot()
	_check(slow.position_tick == fast.position_tick and slow.contacts == fast.contacts, "speed changes only clock traversal; same absolute tick has identical contact state")
	_model.set_speed(1); _model.seek_tick(0.8); var direct: Dictionary = _model.get_snapshot()
	_model.seek_tick(80); _model.seek_tick(0.8)
	_check(_model.get_snapshot() == direct, "backward seek reconstructs independent foot state without history")
	_model.restart()
	_check(_model.get_snapshot().position_tick == -1 and _model.get_snapshot().contacts.a0.left.state == "swing", "restart clears expired world anchors before initial recording")

func _test_safe_disable() -> void:
	var unsupported = Timeline.new(); var result: Dictionary = unsupported.load_recording(_raw, Policy.VERSION, null, "unsupported")
	_check(result.ok, "unsupported terrain is explicit supported safe-baseline mode")
	unsupported.seek_tick(0.8); var sample: Dictionary = unsupported.get_snapshot()
	for actor in sample.contacts:
		for side in Policy.SIDES:
			_check(not sample.contacts[actor][side].eligible and sample.contacts[actor][side].state == "swing" and sample.contacts[actor][side].weight == 0.0, "unsupported terrain cannot acquire foot anchor " + actor + side)
	var model = Timeline.new(); model.load_recording(_raw)
	_check(not model.load_recording(_raw, "future").ok and model.get_snapshot().is_empty(), "unknown contact policy fails closed and clears previous playback")
