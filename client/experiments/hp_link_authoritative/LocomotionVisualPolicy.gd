extends RefCounted
## Presentation grouping only. Original MOVE/action IDs, timestamps, coordinates
## and ordering stay untouched. Phase is an absolute piecewise rate integral.

const VERSION := "locomotion_visual_policy_v1"
const Timing = preload("res://scripts/combat_replay/AnimationTimingPolicy.gd")
const MOVEMENT_HINTS := ["run", "walk", "move", "engage", "chase", "pressure", "retreat", "kite", "backpedal", "hold_range", "reposition"]
var _sessions: Dictionary = {}
var _actors: Array = []
var _tick_rate := 0.0
var _battle_uuid := ""
var _ready := false

func configure(recording: Dictionary, version: String = VERSION) -> Dictionary:
	_ready = false
	_sessions = {}
	_actors = []
	if version != VERSION:
		return {"ok": false, "error": "Unsupported locomotion presentation policy"}
	if not recording.get("initial_actors") is Array or not recording.get("ordinary_events") is Array or not recording.get("actions") is Array or not _finite_number(recording.get("tick_rate")) or recording.tick_rate <= 0 or not recording.get("battle_uuid") is String:
		return {"ok": false, "error": "Locomotion policy requires a validated recording"}
	_tick_rate = float(recording.tick_rate)
	_battle_uuid = recording.battle_uuid
	for actor in recording.initial_actors:
		if not actor is Dictionary or not actor.get("id") is String:
			return {"ok": false, "error": "Invalid locomotion actor"}
		_actors.append(actor.id)
		_sessions[actor.id] = []
	var moves := {}
	for action in recording.actions:
		if action.action_type == "move":
			moves[int(action.start_seq)] = action
	var current := {}
	for event in recording.ordinary_events:
		var kind: String = event.event_type
		var actor: Variant = event.actor_combatant_id
		var tick: float = float(event.tick)
		if kind == "MOVE":
			if not moves.has(int(event.seq)) or not _sessions.has(actor):
				return {"ok": false, "error": "MOVE lacks its original projected instance"}
			var action: Dictionary = moves[int(event.seq)]
			var payload: Dictionary = event.payload
			var hint: String = action.animation_hint
			if payload.get("movement_intent") == "forced" or payload.get("movement_reason") == "forced_knockback" or not MOVEMENT_HINTS.has(hint):
				_terminate(current, actor, tick, "forced_displacement" if payload.get("movement_intent") == "forced" or payload.get("movement_reason") == "forced_knockback" else "non_locomotion_move", int(event.seq))
				continue
			if not _coordinate(payload.get("from")) or not _coordinate(payload.get("to")) or not _finite_number(payload.get("movement_duration_ms")) or payload.movement_duration_ms <= 0:
				return {"ok": false, "error": "Voluntary MOVE lacks finite original endpoints or duration"}
			var from_cm: Array = [payload.from.x, payload.from.z]
			var to_cm: Array = [payload.to.x, payload.to.z]
			var dx: float = float(to_cm[0]) - float(from_cm[0])
			var dz: float = float(to_cm[1]) - float(from_cm[1])
			var distance_cm: float = sqrt(dx * dx + dz * dz)
			if distance_cm == 0.0:
				_terminate(current, actor, tick, "zero_distance", int(event.seq))
				continue
			var duration_seconds: float = float(payload.movement_duration_ms) / 1000.0
			var speed_cm_s: float = distance_cm / duration_seconds
			if not is_finite(speed_cm_s) or speed_cm_s <= 0:
				return {"ok": false, "error": "Invalid voluntary MOVE speed"}
			var session: Dictionary = current.get(actor, {})
			if not session.is_empty():
				var previous: Dictionary = session.segments.back()
				var reason := ""
				if tick > float(previous.end_tick): reason = "movement_gap"
				elif tick < float(previous.end_tick): reason = "overlapping_move"
				elif previous.to_cm[0] != from_cm[0] or previous.to_cm[1] != from_cm[1]: reason = "position_discontinuity"
				if not reason.is_empty():
					_terminate(current, actor, tick, reason, int(event.seq))
					session = {}
			if session.is_empty():
				session = {"gait_session_id": "@gait/" + JSON.stringify([VERSION, _battle_uuid, actor, int(event.seq)]), "actor_id": actor, "start_tick": tick, "end_tick": float(action.end_tick), "reference_speed_cm_s": speed_cm_s, "terminal_reason": "movement_gap", "terminal_seq": -1, "segments": []}
				_sessions[actor].append(session)
				current[actor] = session
			var phase_start := 0.0
			if not session.segments.is_empty():
				var previous: Dictionary = session.segments.back()
				phase_start = float(previous.phase_start_seconds) + (float(previous.end_tick) - float(previous.start_tick)) / _tick_rate * float(previous.playback_rate)
			var rate: float = clampf(speed_cm_s / float(session.reference_speed_cm_s), float(Timing.MIN_SPEED), float(Timing.MAX_SPEED))
			session.segments.append({"instance_id": action.instance_id, "start_seq": int(action.start_seq), "start_tick": float(action.start_tick), "end_tick": float(action.end_tick), "logical_hint": hint, "from_cm": from_cm, "to_cm": to_cm, "speed_cm_s": speed_cm_s, "playback_rate": rate, "phase_start_seconds": phase_start})
			session.end_tick = float(action.end_tick)
		elif kind in ["STOP", "DEATH", "GET_UP_START", "GET_UP_COMPLETE"]:
			_terminate(current, actor, tick, kind.to_lower(), int(event.seq))
		elif kind == "KNOCKDOWN":
			var target: Variant = event.payload.get("target_id")
			if target == null and event.target_ids.size() == 1: target = event.target_ids[0]
			_terminate(current, target, tick, "knockdown", int(event.seq))
		elif kind == "BATTLE_ENDED":
			for id in current.keys():
				_terminate(current, id, tick, "battle_ended", int(event.seq))
	_ready = true
	return {"ok": true, "error": ""}

func _finite_number(value: Variant) -> bool:
	return (typeof(value) == TYPE_INT or typeof(value) == TYPE_FLOAT) and is_finite(float(value))

func _coordinate(value: Variant) -> bool:
	return value is Dictionary and _finite_number(value.get("x")) and _finite_number(value.get("z"))

func _terminate(current: Dictionary, actor: Variant, tick: float, reason: String, seq: int) -> void:
	if not current.has(actor):
		return
	var session: Dictionary = current[actor]
	if tick <= float(session.end_tick):
		session.end_tick = maxf(float(session.start_tick), tick)
		session.terminal_reason = reason
		session.terminal_seq = seq
	# A later interruption cannot rename an already completed movement gap.
	current.erase(actor)

func _empty(actor: String) -> Dictionary:
	return {"policy_version": VERSION, "gait_session_id": "", "actor_id": actor, "session_start_tick": -1.0, "session_end_tick": -1.0, "active": false, "logical_hint": "", "phase_clock_seconds": 0.0, "playback_rate": 0.0, "reference_speed_cm_s": 0.0, "current_speed_cm_s": 0.0, "active_move_instance_id": "", "active_move_start_seq": -1, "active_move_start_tick": -1.0, "active_move_end_tick": -1.0, "terminal_reason": "not_started"}

func sample(tick: float) -> Dictionary:
	var result := {}
	if not _ready or not is_finite(tick):
		return result
	for actor in _actors:
		var state: Dictionary = _empty(actor)
		var latest := {}
		for session in _sessions[actor]:
			if float(session.start_tick) > tick: break
			latest = session
		if latest.is_empty():
			result[actor] = state
			continue
		var sample_tick: float = minf(tick, float(latest.end_tick))
		var segment: Dictionary = latest.segments[0]
		for candidate in latest.segments:
			if float(candidate.start_tick) > sample_tick: break
			segment = candidate
		var elapsed: float = maxf(0.0, minf(sample_tick, float(segment.end_tick)) - float(segment.start_tick)) / _tick_rate
		var active: bool = tick < float(latest.end_tick) and tick < float(segment.end_tick)
		state.merge({"gait_session_id": latest.gait_session_id, "session_start_tick": latest.start_tick, "session_end_tick": latest.end_tick, "active": active, "logical_hint": segment.logical_hint, "phase_clock_seconds": float(segment.phase_start_seconds) + elapsed * float(segment.playback_rate), "playback_rate": segment.playback_rate if active else 0.0, "reference_speed_cm_s": latest.reference_speed_cm_s, "current_speed_cm_s": segment.speed_cm_s if active else 0.0, "active_move_instance_id": segment.instance_id if active else "", "active_move_start_seq": segment.start_seq if active else -1, "active_move_start_tick": segment.start_tick if active else -1.0, "active_move_end_tick": segment.end_tick if active else -1.0, "terminal_reason": "" if active else latest.terminal_reason}, true)
		result[actor] = state
	return result

func get_sessions() -> Dictionary:
	return _sessions.duplicate(true)
