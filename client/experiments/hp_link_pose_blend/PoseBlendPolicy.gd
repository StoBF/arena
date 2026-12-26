extends RefCounted
## Bounded full-body presentation transitions. Action records, gameplay clocks,
## gait sessions and world movement remain owned by the unchanged A1.6 timeline.

const BaseTimeline = preload("res://AuthoritativeTimeline.gd")
const Locomotion = preload("res://LocomotionVisualPolicy.gd")
const VERSION := "pose_blend_visual_policy_v1"
const EASING := "smoothstep"
const LOCOMOTION_DURATION_MS := 180.0
const ACTION_DURATION_MS := 120.0
const HIT_DURATION_MS := 90.0
const SEVERE_TYPES := ["knockdown", "get_up", "death"]
const MAX_SOURCE_DEPTH := 32
var _plans: Dictionary = {}
var _sessions: Dictionary = {}
var _actor_ids: Array = []
var _tick_rate := 0.0
var _battle_uuid := ""
var _binding := ""
var _ready := false

func configure(recording: Variant, version: String = VERSION) -> Dictionary:
	_ready = false
	_plans = {}
	_sessions = {}
	_actor_ids = []
	_binding = ""
	if version != VERSION:
		return {"ok": false, "error": "Unsupported pose blend presentation policy"}
	var probe = BaseTimeline.new()
	var loaded: Dictionary = probe.load_recording(recording)
	if not loaded.ok:
		return loaded
	var initial: Dictionary = probe.get_snapshot()
	_tick_rate = float(initial.tick_rate)
	_battle_uuid = initial.battle_uuid
	_sessions = probe.get_locomotion_sessions()
	_actor_ids = initial.actors.keys()
	_actor_ids.sort()
	for actor in _actor_ids: _plans[actor] = []
	var boundaries := {0.0: true}
	for action in recording.actions:
		for tick in [float(action.start_tick), float(action.end_tick)]:
			if tick >= 0.0 and tick <= float(recording.end_tick): boundaries[tick] = true
	for event in recording.ordinary_events:
		boundaries[float(event.tick)] = true
	var ordered: Array = boundaries.keys()
	ordered.sort()
	var previous: Dictionary = initial.actions
	for tick in ordered:
		probe.seek_tick(float(tick))
		var current: Dictionary = probe.get_snapshot().actions
		for actor in _actor_ids:
			var old_action: Dictionary = previous[actor]
			var new_action: Dictionary = current[actor]
			if pose_owner(old_action) == pose_owner(new_action): continue
			var prior: Dictionary = _plans[actor].back() if not _plans[actor].is_empty() else {}
			var source_kind: String = pose_kind(old_action)
			var target_kind: String = pose_kind(new_action)
			var reason := "eligible_action_transition"
			var duration: float = duration_ms(source_kind, target_kind)
			if source_kind in SEVERE_TYPES or target_kind in SEVERE_TYPES: reason = "severe_state_direct"
			elif source_kind == "forced" or target_kind == "forced": reason = "forced_displacement_direct"
			# A complete recording cannot advance beyond its terminal frame. Finish
			# an eligible transition by that boundary instead of leaving a frozen
			# partial blend after the authoritative action has already ended.
			duration = minf(duration, maxf(0.0, (float(recording.end_tick) - float(tick)) * 1000.0 / _tick_rate))
			if duration == 0.0 and reason == "eligible_action_transition": reason = "recording_end_direct"
			var source_recipe: Dictionary = _visible_recipe(prior, old_action, float(tick)) if duration > 0.0 else {}
			var depth: int = recipe_depth(source_recipe)
			if depth > MAX_SOURCE_DEPTH:
				_plans = {}
				return {"ok": false, "error": "Pose transition nesting exceeds the bounded presentation policy"}
			var index: int = _plans[actor].size()
			var row := {
				"policy_version": VERSION, "transition_id": "@pose/" + JSON.stringify([VERSION, _battle_uuid, actor, index]),
				"actor_id": actor, "index": index, "source_action_id": old_action.instance_id,
				"destination_action_id": new_action.instance_id, "source_pose_owner": pose_owner(old_action),
				"destination_pose_owner": pose_owner(new_action), "source_kind": source_kind, "destination_kind": target_kind,
				"start_tick": float(tick), "start_time_ms": float(tick) * 1000.0 / _tick_rate,
				"duration_ms": duration, "end_tick": float(tick) + duration * _tick_rate / 1000.0,
				"mode": "blend" if duration > 0.0 else "direct", "reason": reason, "easing": EASING,
				"source_sampling_policy": "frozen_visible_boundary_v1", "destination_sampling_policy": "original_absolute_phase_v1",
				"source_action": old_action.duplicate(true), "destination_action": new_action.duplicate(true),
				"source_recipe": source_recipe if duration > 0.0 else {}, "source_recipe_depth": depth if duration > 0.0 else 0,
				"replaces_transition_id": prior.get("transition_id", ""),
				"interrupts_active_blend": not prior.is_empty() and prior.mode == "blend" and float(tick) < float(prior.end_tick),
			}
			_plans[actor].append(row)
		previous = current
	_binding = JSON.stringify(_plans, "", true, true).sha256_text()
	_ready = true
	return {"ok": true, "error": ""}

func pose_kind(action: Dictionary) -> String:
	if action.action_type != "move": return str(action.action_type)
	if not Locomotion.MOVEMENT_HINTS.has(str(action.logical_action)): return "forced"
	return "move" if bool(action.gait.active) else "idle"

func pose_owner(action: Dictionary) -> String:
	if action.action_type == "move" and Locomotion.MOVEMENT_HINTS.has(str(action.logical_action)):
		if bool(action.gait.active): return "gait/" + str(action.gait.gait_session_id)
		return "gait-idle/" + JSON.stringify([action.actor_id, action.gait.gait_session_id, maxf(0.0, float(action.gait.session_end_tick))])
	return str(action.instance_id)

func duration_ms(source_kind: String, target_kind: String) -> float:
	if source_kind in SEVERE_TYPES or target_kind in SEVERE_TYPES or source_kind == "forced" or target_kind == "forced": return 0.0
	if target_kind == "hit": return HIT_DURATION_MS
	if target_kind in ["attack", "cast", "release"]: return ACTION_DURATION_MS
	return LOCOMOTION_DURATION_MS

func blend_weight(row: Dictionary, tick: float) -> float:
	if row.is_empty() or row.mode == "direct" or float(row.duration_ms) <= 0.0: return 1.0
	if tick <= float(row.start_tick): return 0.0
	if tick >= float(row.end_tick): return 1.0
	var u: float = clampf((tick - float(row.start_tick)) * 1000.0 / _tick_rate / float(row.duration_ms), 0.0, 1.0)
	return u * u * (3.0 - 2.0 * u)

func _sample_leaf(action: Dictionary, tick: float) -> Dictionary:
	var descriptor: Dictionary = action.duplicate(true)
	# A source sample at the exact outgoing MOVE boundary is its left-limit
	# locomotion pose, even though the live gait becomes inactive at that tick.
	# Override only copied presentation metadata; original records remain intact.
	if action.action_type == "move" and bool(action.gait.active):
		for session in _sessions.get(action.actor_id, []):
			if session.gait_session_id != action.gait.gait_session_id: continue
			for segment in session.segments:
				if segment.instance_id != action.instance_id: continue
				var elapsed: float = clampf(tick - float(segment.start_tick), 0.0, float(segment.end_tick) - float(segment.start_tick)) / _tick_rate
				descriptor.gait.phase_clock_seconds = float(segment.phase_start_seconds) + elapsed * float(segment.playback_rate)
				break
			break
	return {"kind": "sample", "action": descriptor, "time_ms": tick * 1000.0 / _tick_rate}

func _visible_recipe(prior: Dictionary, action: Dictionary, tick: float) -> Dictionary:
	var target: Dictionary = _sample_leaf(action, tick)
	if prior.is_empty() or prior.mode == "direct" or tick >= float(prior.end_tick): return target
	return {"kind": "blend", "source": prior.source_recipe.duplicate(true), "target": target, "weight": blend_weight(prior, tick)}

func recipe_depth(recipe: Dictionary) -> int:
	if recipe.is_empty(): return 0
	if recipe.kind == "sample": return 1
	return 1 + maxi(recipe_depth(recipe.source), recipe_depth(recipe.target))

func initial_state() -> Dictionary:
	var result := {}
	for actor in _actor_ids: result[actor] = {"cursor": 0, "transition_id": ""}
	return result

func advance_state(state: Dictionary, tick: float) -> void:
	for actor in _actor_ids:
		while int(state[actor].cursor) < _plans[actor].size() and float(_plans[actor][int(state[actor].cursor)].start_tick) <= tick:
			state[actor].transition_id = _plans[actor][int(state[actor].cursor)].transition_id
			state[actor].cursor += 1

func sample(state: Dictionary, actions: Dictionary, tick: float) -> Dictionary:
	var result := {}
	if not _ready: return result
	for actor in _actor_ids:
		var row: Dictionary = _plans[actor][int(state[actor].cursor) - 1] if int(state[actor].cursor) > 0 else {}
		var descriptor := {
			"policy_version": VERSION, "transition_id": row.get("transition_id", ""), "actor_id": actor,
			"source_action_id": row.get("source_action_id", actions[actor].instance_id),
			"destination_action_id": row.get("destination_action_id", actions[actor].instance_id),
			"sample_tick": tick,
			"start_tick": row.get("start_tick", -1.0), "start_time_ms": row.get("start_time_ms", -1000.0 / _tick_rate),
			"duration_ms": row.get("duration_ms", 0.0), "easing": EASING, "mode": row.get("mode", "direct"),
			"reason": row.get("reason", "before_first_transition"), "weight": blend_weight(row, tick),
			"source_sampling_policy": "frozen_visible_boundary_v1", "destination_sampling_policy": "original_absolute_phase_v1",
			"source_recipe": row.get("source_recipe", {}).duplicate(true), "target_sample": _sample_leaf(actions[actor], tick),
		}
		result[actor] = descriptor
	return result

func get_actor_plans() -> Dictionary:
	return _plans.duplicate(true)

func get_transition_plan() -> Array:
	var rows: Array = []
	for actor in _actor_ids:
		rows.append_array(_plans[actor].duplicate(true))
	rows.sort_custom(func(a: Dictionary, b: Dictionary) -> bool: return a.start_tick < b.start_tick or (a.start_tick == b.start_tick and a.actor_id < b.actor_id))
	return rows

func get_binding() -> String:
	return _binding
