extends RefCounted
## Native-phase visual support inference over immutable A1.6/A1.7 history.
## Episodes are compiled once from absolute phase crossings, never frame delta.

const BaseTimeline = preload("res://PoseBlendTimeline.gd")
const Locomotion = preload("res://LocomotionVisualPolicy.gd")
const VERSION := "foot_contact_visual_policy_v1"
const CALIBRATION_VERSION := "native_midpoint_contact_calibration_v1"
const CALIBRATION_PATH := "res://fixtures/foot_contact_calibration.json"
const CANDIDATE_NATIVE_SECONDS := 0.010
const ATTACK_MS := 20.0
## The 0.248m maximum horizontal offset needs more than a 20ms return.
## 80ms bounds the nominal smoothstep return component near 4.65m/s;
## anatomical/height limits can reduce it further. Contact entry/exit and
## historical comparison populations are unchanged by this release envelope.
const RELEASE_MS := 80.0
const MAX_STANCE_MS := 200.0
const SHARP_TURN_DEGREES := 45.0
const MAX_PLAN_BOUNDARIES := 20000
const SIDES := ["left", "right"]
const FOOT_FIELDS := ["foot_id", "support_bones", "eligible", "state", "episode_id", "gait_session_id", "candidate_tick", "start_tick", "release_tick", "end_tick", "anchor_tick", "weight", "release_reason", "anchor_sample"]
const ACTOR_FIELDS := ["policy_version", "calibration_version", "calibration_binding", "actor_id", "sample_tick", "time_ms", "tick_rate", "floor_mode", "floor_height_m", "anchor_height_policy", "correction_axes", "left", "right"]
var _calibration: Dictionary = {}
var _calibration_binding := ""
var _plans: Dictionary = {}
var _windows: Dictionary = {}
var _sessions: Dictionary = {}
var _turns: Dictionary = {}
var _actor_ids: Array = []
var _tick_rate := 0.0
var _end_tick := 0.0
var _battle_uuid := ""
var _floor_mode := "flat"
var _binding := ""

static func _number(value: Variant) -> bool:
	return (typeof(value) == TYPE_INT or typeof(value) == TYPE_FLOAT) and is_finite(float(value))

static func _keys(value: Variant, keys: Array) -> bool:
	if not value is Dictionary or value.size() != keys.size(): return false
	for key in keys:
		if not value.has(key): return false
	return true

static func _sha(value: Variant) -> bool:
	if not value is String or value.length() != 64: return false
	for letter in value:
		if not "0123456789abcdef".contains(letter): return false
	return true

static func _bands(value: Variant) -> bool:
	if not value is Array or value.is_empty() or value.size() > 32: return false
	var previous := -1.0
	for band in value:
		if not band is Array or band.size() != 2 or not _number(band[0]) or not _number(band[1]): return false
		if band[0] < 0.0 or band[0] >= band[1] or band[1] > 1.0 or band[0] < previous: return false
		previous = float(band[1])
	return true

func load_calibration(raw: Variant = null) -> Dictionary:
	_calibration = {}
	_calibration_binding = ""
	var value: Variant = raw
	if value == null:
		if not FileAccess.file_exists(CALIBRATION_PATH): return {"ok": false, "error": "Missing native foot-contact calibration"}
		value = JSON.parse_string(FileAccess.get_file_as_string(CALIBRATION_PATH))
	if not _keys(value, ["calibration_version", "clip_name", "period_seconds", "source_asset", "rig_rest_fingerprint", "bone_count", "native_sample_step_seconds", "cycles_observed", "support_definition", "flat_floor_y_m", "thresholds", "feet", "evidence", "limitations"]):
		return {"ok": false, "error": "Malformed native foot-contact calibration"}
	if value.calibration_version != CALIBRATION_VERSION or value.clip_name != "combat/move" or value.support_definition != "midpoint_of_ball_and_ball_leaf_world_origins":
		return {"ok": false, "error": "Unsupported native foot-contact calibration"}
	if not _number(value.period_seconds) or value.period_seconds < 0.1 or value.period_seconds > 10.0 or not _number(value.native_sample_step_seconds) or value.native_sample_step_seconds <= 0.0 or value.native_sample_step_seconds > value.period_seconds:
		return {"ok": false, "error": "Invalid native animation period or sample interval"}
	if not _number(value.bone_count) or value.bone_count != 66 or not _number(value.cycles_observed) or value.cycles_observed < 2 or value.cycles_observed != floor(value.cycles_observed) or not _number(value.flat_floor_y_m) or value.flat_floor_y_m != 0.0:
		return {"ok": false, "error": "Unsupported rig, cycle coverage or reference floor"}
	if not _sha(value.rig_rest_fingerprint) or not _keys(value.source_asset, ["path", "sha256"]) or not value.source_asset.path is String or not _sha(value.source_asset.sha256):
		return {"ok": false, "error": "Missing calibrated asset identity"}
	if not _keys(value.thresholds, ["enter_height_above_native_min_m", "enter_abs_vertical_speed_max_m_s", "retain_height_above_native_min_m", "retain_abs_vertical_speed_max_m_s"]):
		return {"ok": false, "error": "Missing named contact thresholds"}
	for amount in value.thresholds.values():
		if not _number(amount) or amount < 0.0: return {"ok": false, "error": "Invalid contact threshold"}
	if value.thresholds.enter_height_above_native_min_m > value.thresholds.retain_height_above_native_min_m or value.thresholds.enter_abs_vertical_speed_max_m_s > value.thresholds.retain_abs_vertical_speed_max_m_s:
		return {"ok": false, "error": "Retention thresholds must contain entry thresholds"}
	if not _keys(value.feet, SIDES): return {"ok": false, "error": "Independent left/right calibration required"}
	for side in SIDES:
		var foot: Variant = value.feet[side]
		var suffix: String = "l" if side == "left" else "r"
		if not _keys(foot, ["support_bones", "chain", "chain_indices", "native_min_support_height_m", "upper_leg_length_m", "lower_leg_length_m", "enter_phase_bands", "retain_phase_bands"]):
			return {"ok": false, "error": "Malformed calibrated foot"}
		if foot.support_bones != ["ball_" + suffix, "ball_leaf_" + suffix] or foot.chain != ["thigh_" + suffix, "calf_" + suffix, "foot_" + suffix] or not foot.chain_indices is Array or foot.chain_indices.size() != 3:
			return {"ok": false, "error": "Unsupported foot/leg mapping"}
		for index in foot.chain_indices:
			if not _number(index) or index < 0 or index >= 66 or index != floor(index): return {"ok": false, "error": "Invalid calibrated bone index"}
		if not _number(foot.native_min_support_height_m) or not _number(foot.upper_leg_length_m) or not _number(foot.lower_leg_length_m) or foot.upper_leg_length_m <= 0.0 or foot.lower_leg_length_m <= 0.0:
			return {"ok": false, "error": "Invalid measured limb geometry"}
		if not _bands(foot.enter_phase_bands) or not _bands(foot.retain_phase_bands): return {"ok": false, "error": "Invalid native phase bands"}
		for band in foot.enter_phase_bands:
			var contained := false
			for outer in foot.retain_phase_bands:
				if band[0] >= outer[0] and band[1] <= outer[1]: contained = true
			if not contained: return {"ok": false, "error": "Entry phase lies outside retention bands"}
	if not value.evidence is Dictionary or not value.evidence.get("path") is String or not _sha(value.evidence.get("sha256")) or not value.limitations is Array:
		return {"ok": false, "error": "Missing native calibration provenance"}
	_calibration = value.duplicate(true)
	_calibration_binding = JSON.stringify(_calibration, "", true, true).sha256_text()
	return {"ok": true, "error": ""}

func get_calibration() -> Dictionary:
	return _calibration.duplicate(true)

func get_calibration_binding() -> String:
	return _calibration_binding

static func phase_in_bands(phase: float, bands: Array) -> bool:
	for band in bands:
		if phase >= float(band[0]) and phase < float(band[1]): return true
	return false

func configure(recording: Variant, calibration: Variant = null, version: String = VERSION, floor_mode: String = "flat") -> Dictionary:
	_plans = {}; _windows = {}; _sessions = {}; _turns = {}; _actor_ids = []; _binding = ""
	if version != VERSION or not floor_mode in ["flat", "unsupported"]: return {"ok": false, "error": "Unsupported contact policy or terrain mode"}
	var calibrated: Dictionary = load_calibration(calibration)
	if not calibrated.ok: return calibrated
	var probe = BaseTimeline.new()
	var loaded: Dictionary = probe.load_recording(recording)
	if not loaded.ok: return loaded
	_tick_rate = float(recording.tick_rate); _end_tick = float(recording.end_tick)
	_battle_uuid = recording.battle_uuid; _floor_mode = floor_mode
	_sessions = probe.get_locomotion_sessions()
	_actor_ids = _sessions.keys(); _actor_ids.sort()
	var boundaries := {0.0: true, _end_tick: true}
	for action in recording.actions:
		for tick in [float(action.start_tick), float(action.end_tick)]:
			if tick >= 0.0 and tick <= _end_tick: boundaries[tick] = true
	for frame in recording.frames: boundaries[float(frame.tick)] = true
	for event in recording.ordinary_events: boundaries[float(event.tick)] = true
	for actor in _actor_ids:
		_plans[actor] = {"left": [], "right": []}; _windows[actor] = []; _turns[actor] = []
		for session in _sessions[actor]:
			for segment in session.segments:
				var finish: float = minf(float(segment.end_tick), float(session.end_tick))
				if finish <= float(segment.start_tick): continue
				boundaries[float(segment.start_tick)] = true; boundaries[finish] = true
				var c0: float = float(segment.phase_start_seconds)
				var c1: float = c0 + (finish - float(segment.start_tick)) / _tick_rate * float(segment.playback_rate)
				var period: float = float(_calibration.period_seconds)
				if (c1 - c0) / period > MAX_PLAN_BOUNDARIES: return {"ok": false, "error": "Contact plan exceeds bounded cycle count"}
				for cycle in range(int(floor(c0 / period)) - 1, int(ceil(c1 / period)) + 1):
					for side in SIDES:
						for field in ["enter_phase_bands", "retain_phase_bands"]:
							for band in _calibration.feet[side][field]:
								for edge in band:
									var clock: float = (float(cycle) + float(edge)) * period
									if clock > c0 and clock < c1:
										var tick: float = float(segment.start_tick) + (clock - c0) * _tick_rate / float(segment.playback_rate)
										boundaries[tick] = true
	_build_turns(recording)
	if boundaries.size() > MAX_PLAN_BOUNDARIES: return {"ok": false, "error": "Contact plan exceeds bounded interval count"}
	var ordered: Array = boundaries.keys(); ordered.sort()
	var tracks := {}
	for actor in _actor_ids: tracks[actor] = {"left": [], "right": []}
	for index in range(ordered.size() - 1):
		var start: float = float(ordered[index]); var finish: float = float(ordered[index + 1])
		if start < 0.0 or finish <= start or start >= _end_tick: continue
		var middle: float = start + (finish - start) * 0.5
		probe.seek_tick(middle)
		var snapshot: Dictionary = probe.get_snapshot()
		for actor in _actor_ids:
			var gait: Dictionary = snapshot.gaits[actor]
			var reason: String = _eligibility_reason(snapshot, actor, middle)
			var clock: float = float(gait.phase_clock_seconds)
			var rate: float = float(gait.playback_rate)
			var window := {"start_tick": start, "end_tick": finish, "eligible": reason.is_empty(), "reason": reason, "gait_session_id": gait.gait_session_id}
			_windows[actor].append(window)
			var phase: float = fposmod(clock, float(_calibration.period_seconds)) / float(_calibration.period_seconds)
			for side in SIDES:
				var interval: Dictionary = window.duplicate(true)
				interval.clock_start = clock - (middle - start) / _tick_rate * rate
				interval.clock_end = clock + (finish - middle) / _tick_rate * rate
				interval.rate = rate
				interval.enter = phase_in_bands(phase, _calibration.feet[side].enter_phase_bands)
				interval.retain = phase_in_bands(phase, _calibration.feet[side].retain_phase_bands)
				tracks[actor][side].append(interval)
	for actor in _actor_ids:
		for side in SIDES: _plans[actor][side] = compile_intervals(tracks[actor][side], actor, side, _tick_rate, _battle_uuid)
	var anchor_rows: Array = []
	for actor in _actor_ids:
		for side in SIDES:
			for row in _plans[actor][side]:
				if row.start_tick >= 0.0: anchor_rows.append(row)
	anchor_rows.sort_custom(func(a: Dictionary, b: Dictionary) -> bool: return a.start_tick < b.start_tick)
	for row in anchor_rows:
		probe.seek_tick(float(row.start_tick))
		var snapshot: Dictionary = probe.get_snapshot()
		var movement: Dictionary = snapshot.motion[row.actor_id]
		var position: Vector3 = movement.position_cm
		row.anchor_sample = {"sample_tick": row.start_tick, "time_ms": snapshot.time_ms, "action": snapshot.actions[row.actor_id].duplicate(true), "position_cm": [position.x, position.y, position.z], "facing_deg": movement.facing_deg}
		row.anchor_binding = JSON.stringify(row.anchor_sample, "", true, true).sha256_text()
	_binding = JSON.stringify({"version": VERSION, "calibration": _calibration_binding, "floor": _floor_mode, "candidate_native_seconds": CANDIDATE_NATIVE_SECONDS, "attack_ms": ATTACK_MS, "release_ms": RELEASE_MS, "max_stance_ms": MAX_STANCE_MS, "sharp_turn_degrees": SHARP_TURN_DEGREES, "plans": _plans, "windows": _windows}, "", true, true).sha256_text()
	return {"ok": true, "error": ""}

func _build_turns(recording: Dictionary) -> void:
	var previous_motion := {}
	for index in range(recording.frames.size() - 1):
		var frame: Dictionary = recording.frames[index]
		var following: Dictionary = recording.frames[index + 1]
		var next_actors := {}
		for actor in following.actors: next_actors[actor.id] = actor
		for actor in frame.actors:
			var next: Dictionary = next_actors[actor.id]
			var direction := Vector2(float(next.position_cm[0]) - float(actor.position_cm[0]), float(next.position_cm[2]) - float(actor.position_cm[2]))
			var turn: float = absf(wrapf(float(next.facing_deg) - float(actor.facing_deg), -180.0, 180.0))
			if previous_motion.has(actor.id) and direction.length_squared() > 0.0 and previous_motion[actor.id].length_squared() > 0.0:
				turn = maxf(turn, absf(rad_to_deg(previous_motion[actor.id].angle_to(direction))))
			if turn >= SHARP_TURN_DEGREES: _turns[actor.id].append([float(frame.tick), float(following.tick)])
			previous_motion[actor.id] = direction

func _eligibility_reason(snapshot: Dictionary, actor: String, tick: float) -> String:
	if _floor_mode != "flat": return "unsupported_terrain"
	if not snapshot.actors[actor].present or snapshot.actors[actor].hp <= 0: return "actor_unavailable"
	if snapshot.motion[actor].position_cm.y != 0.0: return "unsupported_root_height"
	var action: Dictionary = snapshot.actions[actor]
	if action.action_type != "move": return "action_priority:" + str(action.action_type)
	if not snapshot.gaits[actor].active: return "gait_inactive"
	if not Locomotion.MOVEMENT_HINTS.has(str(action.logical_action)): return "forced_displacement"
	for interval in _turns[actor]:
		if tick >= interval[0] and tick < interval[1]: return "sharp_turn"
	return ""

static func _finish_episode(rows: Array, row: Dictionary, end_tick: float, reason: String, tick_rate: float) -> void:
	if row.is_empty(): return
	row.end_tick = end_tick; row.release_reason = reason
	if row.start_tick >= end_tick: row.start_tick = -1.0; row.anchor_tick = -1.0
	row.release_tick = maxf(float(row.start_tick), end_tick - RELEASE_MS * tick_rate / 1000.0) if row.start_tick >= 0.0 else -1.0
	if end_tick > float(row.candidate_tick): rows.append(row)

static func compile_intervals(intervals: Array, actor: String, side: String, tick_rate: float, battle_uuid: String) -> Array:
	# Pure reducer also used by explicitly synthetic policy controls. Its inputs
	# are validated, precompiled eligibility/phase intervals, not replay events.
	var rows: Array = []; var row := {}; var cooldown := false; var gait_id := ""
	for interval in intervals:
		var start: float = float(interval.start_tick); var finish: float = float(interval.end_tick)
		if not interval.eligible or str(interval.gait_session_id) != gait_id:
			_finish_episode(rows, row, start, str(interval.reason) if not interval.eligible else "gait_changed", tick_rate)
			row = {}; cooldown = false; gait_id = str(interval.gait_session_id)
		if not interval.eligible: continue
		if not interval.retain:
			_finish_episode(rows, row, start, "native_phase_exit", tick_rate)
			row = {}; cooldown = false
			continue
		if row.is_empty() and not cooldown and interval.enter:
			row = {"episode_id": "@foot/" + JSON.stringify([VERSION, battle_uuid, actor, side, rows.size()]), "actor_id": actor, "foot_id": side, "gait_session_id": gait_id, "candidate_tick": start, "candidate_clock": float(interval.clock_start), "start_tick": -1.0, "release_tick": -1.0, "end_tick": -1.0, "anchor_tick": -1.0, "release_reason": "", "anchor_sample": {}, "anchor_binding": ""}
		if row.is_empty(): continue
		if row.start_tick < 0.0:
			var required_clock: float = float(row.candidate_clock) + CANDIDATE_NATIVE_SECONDS
			if float(interval.clock_end) >= required_clock and float(interval.rate) > 0.0:
				row.start_tick = start + maxf(0.0, required_clock - float(interval.clock_start)) * tick_rate / float(interval.rate)
				row.anchor_tick = row.start_tick
		if row.start_tick >= 0.0:
			var deadline: float = float(row.start_tick) + MAX_STANCE_MS * tick_rate / 1000.0
			if deadline <= finish:
				_finish_episode(rows, row, deadline, "maximum_stance_duration", tick_rate)
				row = {}; cooldown = true
	if not row.is_empty(): _finish_episode(rows, row, float(intervals.back().end_tick), "recording_end", tick_rate)
	return rows

static func _smooth(value: float) -> float:
	var u: float = clampf(value, 0.0, 1.0)
	return u * u * (3.0 - 2.0 * u)

static func contact_weight(foot: Dictionary, tick: float, tick_rate: float) -> float:
	if float(foot.start_tick) < 0.0 or tick <= float(foot.start_tick) or tick >= float(foot.end_tick): return 0.0
	var attack: float = _smooth((tick - float(foot.start_tick)) * 1000.0 / tick_rate / ATTACK_MS)
	var release := 1.0
	if tick >= float(foot.release_tick): release = _smooth((float(foot.end_tick) - tick) / (float(foot.end_tick) - float(foot.release_tick)))
	return attack * release

func initial_state() -> Dictionary:
	var result := {}
	for actor in _actor_ids: result[actor] = {"left": {"cursor": 0, "episode_id": ""}, "right": {"cursor": 0, "episode_id": ""}}
	return result

func advance_state(state: Dictionary, tick: float) -> void:
	for actor in _actor_ids:
		for side in SIDES:
			var cursor: Dictionary = state[actor][side]
			while int(cursor.cursor) < _plans[actor][side].size() and float(_plans[actor][side][int(cursor.cursor)].candidate_tick) <= tick:
				cursor.episode_id = _plans[actor][side][int(cursor.cursor)].episode_id
				cursor.cursor += 1

func _window_at(actor: String, tick: float) -> Dictionary:
	var rows: Array = _windows[actor]
	var low := 0; var high: int = rows.size()
	while low < high:
		var middle: int = (low + high) / 2
		if float(rows[middle].start_tick) <= tick: low = middle + 1
		else: high = middle
	if low > 0 and tick < float(rows[low - 1].end_tick): return rows[low - 1]
	return {"eligible": false, "reason": "before_recording" if tick < 0.0 else "recording_end", "gait_session_id": ""}

func _sample_foot(state: Dictionary, actor: String, side: String, tick: float) -> Dictionary:
	var window: Dictionary = _window_at(actor, tick)
	var foot := {"foot_id": side, "support_bones": _calibration.feet[side].support_bones.duplicate(), "eligible": window.eligible, "state": "swing", "episode_id": "", "gait_session_id": window.gait_session_id, "candidate_tick": -1.0, "start_tick": -1.0, "release_tick": -1.0, "end_tick": -1.0, "anchor_tick": -1.0, "weight": 0.0, "release_reason": window.reason if not window.eligible else "native_swing", "anchor_sample": {}}
	var cursor: int = int(state[actor][side].cursor)
	if cursor == 0: return foot
	var row: Dictionary = _plans[actor][side][cursor - 1]
	if not window.eligible or tick < float(row.candidate_tick) or tick >= float(row.end_tick): return foot
	for key in ["episode_id", "gait_session_id", "candidate_tick", "end_tick", "release_reason"]: foot[key] = row[key]
	if row.start_tick < 0.0 or tick < float(row.start_tick):
		foot.state = "candidate"
		return foot
	for key in ["start_tick", "release_tick", "anchor_tick", "anchor_sample"]: foot[key] = row[key]
	foot.state = "stance" if tick < float(row.release_tick) else "release"
	foot.weight = contact_weight(row, tick, _tick_rate)
	return foot

func sample(state: Dictionary, tick: float) -> Dictionary:
	var result := {}
	for actor in _actor_ids:
		result[actor] = {"policy_version": VERSION, "calibration_version": CALIBRATION_VERSION, "calibration_binding": _calibration_binding, "actor_id": actor, "sample_tick": tick, "time_ms": tick * 1000.0 / _tick_rate, "tick_rate": _tick_rate, "floor_mode": _floor_mode, "floor_height_m": 0.0, "anchor_height_policy": "baseline_support_height_v1", "correction_axes": "horizontal_xz", "left": _sample_foot(state, actor, "left", tick), "right": _sample_foot(state, actor, "right", tick)}
	return result

static func _encode(value: float) -> String:
	var bytes := PackedByteArray(); bytes.resize(8); bytes.encode_double(0, value)
	return "f64le:" + bytes.hex_encode()

func checkpoint_state(state: Dictionary, tick: float) -> Dictionary:
	var result := {}
	for actor in _actor_ids:
		result[actor] = {}
		for side in SIDES:
			var foot: Dictionary = _sample_foot(state, actor, side, tick)
			var stored := {"cursor": state[actor][side].cursor, "latest_episode_id": state[actor][side].episode_id, "state": foot.state, "episode_id": foot.episode_id, "gait_session_id": foot.gait_session_id, "eligible": foot.eligible, "release_reason": foot.release_reason, "anchor_binding": ""}
			for key in ["candidate_tick", "start_tick", "release_tick", "end_tick", "anchor_tick", "weight"]: stored[key] = _encode(float(foot[key]))
			if not foot.anchor_sample.is_empty(): stored.anchor_binding = JSON.stringify(foot.anchor_sample, "", true, true).sha256_text()
			result[actor][side] = stored
	return result

func restore_cursors(stored: Dictionary) -> Dictionary:
	var result: Dictionary = initial_state()
	for actor in _actor_ids:
		for side in SIDES: result[actor][side] = {"cursor": int(stored[actor][side].cursor), "episode_id": stored[actor][side].latest_episode_id}
	return result

func get_binding() -> String:
	return _binding

func get_contact_plan() -> Dictionary:
	return _plans.duplicate(true)

func validate_contact_descriptor(value: Variant, action: Dictionary, time_ms: float) -> String:
	if not value is Dictionary: return "Malformed foot-contact descriptor"
	if value.is_empty(): return ""
	if not _keys(value, ACTOR_FIELDS): return "Malformed foot-contact actor fields"
	if _calibration.is_empty() or value.policy_version != VERSION or value.calibration_version != CALIBRATION_VERSION or value.calibration_binding != _calibration_binding: return "Unsupported foot-contact policy or calibration"
	if value.actor_id != action.get("actor_id", ""): return "Foot contact belongs to another actor"
	for key in ["sample_tick", "time_ms", "tick_rate", "floor_height_m"]:
		if not _number(value[key]): return "Invalid foot-contact numeric field"
	if value.tick_rate <= 0.0 or value.tick_rate != action.get("tick_rate") or value.time_ms != time_ms or time_ms != float(value.sample_tick) * 1000.0 / float(value.tick_rate): return "Foot contact differs from the original absolute clock"
	if not value.floor_mode in ["flat", "unsupported"] or value.floor_height_m != 0.0 or value.anchor_height_policy != "baseline_support_height_v1" or value.correction_axes != "horizontal_xz": return "Unsupported foot-contact ground/anchor policy"
	for side in SIDES:
		var foot: Variant = value[side]
		if not _keys(foot, FOOT_FIELDS) or foot.foot_id != side or foot.support_bones != _calibration.feet[side].support_bones or typeof(foot.eligible) != TYPE_BOOL: return "Invalid foot identity or support mapping"
		for key in ["episode_id", "gait_session_id", "release_reason"]:
			if not foot[key] is String: return "Invalid foot-contact identity"
		for key in ["candidate_tick", "start_tick", "release_tick", "end_tick", "anchor_tick", "weight"]:
			if not _number(foot[key]): return "Invalid foot-contact phase or weight"
		if not foot.anchor_sample is Dictionary or not foot.state in ["swing", "candidate", "stance", "release"]: return "Invalid foot-contact state"
		if foot.eligible and (value.floor_mode != "flat" or action.get("action_type") != "move" or not action.get("gait", {}).get("active", false) or foot.gait_session_id != action.get("gait", {}).get("gait_session_id")): return "Unsupported action cannot own visual contact"
		if foot.state == "swing":
			if foot.weight != 0.0 or not foot.episode_id.is_empty() or not foot.anchor_sample.is_empty(): return "Swing cannot retain a contact anchor"
			for key in ["candidate_tick", "start_tick", "release_tick", "end_tick", "anchor_tick"]:
				if foot[key] != -1.0: return "Swing cannot retain stale contact timing"
			continue
		if not foot.eligible or foot.episode_id.is_empty() or foot.gait_session_id != action.gait.gait_session_id or foot.candidate_tick < 0.0 or value.sample_tick < foot.candidate_tick or value.sample_tick >= foot.end_tick: return "Contact episode differs from active original gait"
		if foot.state == "candidate":
			if foot.weight != 0.0 or foot.start_tick != -1.0 or foot.release_tick != -1.0 or foot.anchor_tick != -1.0 or not foot.anchor_sample.is_empty(): return "Candidate cannot apply confirmed contact"
			continue
		if foot.start_tick < foot.candidate_tick or foot.anchor_tick != foot.start_tick or foot.end_tick <= foot.start_tick or foot.release_tick < foot.start_tick or foot.release_tick >= foot.end_tick or value.sample_tick < foot.start_tick: return "Invalid confirmed contact lifecycle"
		if foot.end_tick > float(foot.start_tick) + MAX_STANCE_MS * float(value.tick_rate) / 1000.0: return "Unbounded contact duration"
		if foot.state != ("stance" if value.sample_tick < foot.release_tick else "release") or foot.weight != contact_weight(foot, float(value.sample_tick), float(value.tick_rate)): return "Contact weight/state differs from absolute time"
		var anchor: Dictionary = foot.anchor_sample
		if not _keys(anchor, ["sample_tick", "time_ms", "action", "position_cm", "facing_deg"]) or not anchor.action is Dictionary or not anchor.position_cm is Array or anchor.position_cm.size() != 3: return "Malformed deterministic contact anchor sample"
		for amount in [anchor.sample_tick, anchor.time_ms, anchor.facing_deg] + anchor.position_cm:
			if not _number(amount): return "Invalid contact anchor coordinate/clock"
		if anchor.sample_tick != foot.anchor_tick or anchor.time_ms != float(anchor.sample_tick) * 1000.0 / float(value.tick_rate) or anchor.action.get("actor_id") != value.actor_id or anchor.action.has("foot_contact") or anchor.action.get("action_type") != "move": return "Contact anchor lost its original action provenance"
		if not anchor.action.get("pose_blend") is Dictionary or anchor.action.pose_blend.get("policy_version") != "pose_blend_visual_policy_v1" or anchor.action.get("gait", {}).get("gait_session_id") != foot.gait_session_id: return "Contact anchor requires the original A1.7 pose and gait"
	return ""
