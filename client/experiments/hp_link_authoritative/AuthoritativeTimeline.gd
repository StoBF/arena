extends RefCounted
## Pure presentation over complete, validated server recording. Absolute frame
## resources are copied, never re-simulated. Interpolation and clip priorities are
## explicitly versioned display policy; neither creates gameplay interruptions.

const Recording = preload("res://AuthoritativeRecording.gd")
const Locomotion = preload("res://LocomotionVisualPolicy.gd")
const MARKER := "hm_synergy_a1_1_hp_link_fixture_v1"
const CHECKPOINT_VERSION := "hp_link_presentation_checkpoint_v2"
const GAIT_CHECKPOINT_FLOATS := ["session_start_tick", "session_end_tick", "phase_clock_seconds", "playback_rate", "reference_speed_cm_s", "current_speed_cm_s", "active_move_start_tick", "active_move_end_tick"]
const PRIORITY := {"death": 60, "knockdown": 50, "get_up": 50, "hit": 40, "cast": 30, "release": 30, "attack": 30, "move": 10}
var _recording: Dictionary = {}
var _binding := ""
var _position_tick := -1.0
var _playing := false
var _speed := 1.0
var _state: Dictionary = {}
var _snapshot: Dictionary = {}
var _starts: Dictionary = {}
var _last_resume_cursor := 0
var _suffix_events_applied := 0
var _locomotion = Locomotion.new()

func load_recording(raw: Variant, locomotion_version: String = Locomotion.VERSION) -> Dictionary:
	var result: Dictionary = Recording.new().validate_recording(raw)
	_recording = {}
	_snapshot = {}
	_state = {}
	_starts = {}
	_binding = ""
	_position_tick = -1.0
	_playing = false
	_speed = 1.0
	_locomotion = Locomotion.new()
	if not result.ok:
		return {"ok": false, "error": result.error}
	var gait_result: Dictionary = _locomotion.configure(result.recording, locomotion_version)
	if not gait_result.ok:
		return gait_result
	_recording = result.recording
	# A local binding of this exact Godot recording representation. This is not
	# the producer's Python serialization digest or proof of server authenticity.
	_binding = JSON.stringify(_recording, "", true, true).sha256_text()
	for action in _recording.actions:
		var key: int = int(action.start_seq)
		if not _starts.has(key):
			_starts[key] = []
		_starts[key].append(action)
	_state = _initial_state()
	_refresh()
	return {"ok": true, "error": ""}

func _initial_state() -> Dictionary:
	var actors := {}
	for actor in _recording.initial_actors:
		actors[actor.id] = actor.duplicate(true)
	return {"ordering_cursor": 0, "frame_cursor": 0, "actors": actors, "sources": {}, "links": {}, "pulse_history": [], "action_instances": {}, "last_event": {}, "last_terminal_event": {}, "terminal_reason": "", "hp_count": 0, "gaits": _locomotion.sample(-1.0)}

func seek_tick(value: float) -> void:
	if _recording.is_empty() or not is_finite(value):
		return
	var target: float = clampf(value, -1.0, float(_recording.end_tick))
	if target < _position_tick:
		_state = _initial_state()
		_last_resume_cursor = 0
		_suffix_events_applied = 0
	_position_tick = target
	_apply_until(_state, target, true)
	if target >= float(_recording.end_tick):
		_playing = false
	_refresh()

func play() -> void:
	if _recording.is_empty():
		return
	if _position_tick >= float(_recording.end_tick):
		restart()
	_playing = true
	_refresh()

func pause() -> void:
	_playing = false
	if not _recording.is_empty():
		_refresh()

func set_speed(value: float) -> bool:
	if not is_finite(value) or value < 0.1 or value > 8.0:
		return false
	_speed = value
	if not _recording.is_empty():
		_refresh()
	return true

func advance(delta: float) -> void:
	if _playing and not _recording.is_empty() and is_finite(delta) and delta >= 0.0:
		seek_tick(_position_tick + delta * float(_recording.tick_rate) * _speed)

func restart() -> void:
	if _recording.is_empty():
		return
	_playing = false
	_position_tick = -1.0
	_state = _initial_state()
	_last_resume_cursor = 0
	_suffix_events_applied = 0
	_refresh()

func get_snapshot() -> Dictionary:
	return _snapshot.duplicate(true)

func _apply_until(state: Dictionary, target: float, track_suffix: bool = false) -> void:
	while int(state.ordering_cursor) < _recording.ordering.size():
		var entry: Dictionary = _recording.ordering[int(state.ordering_cursor)]
		var event: Dictionary = _recording.ordinary_events[int(entry.index)] if entry.kind == "ordinary" else _recording.hp_link_events[int(entry.index)]
		if float(event.tick) > target:
			break
		if entry.kind == "ordinary":
			for action in _starts.get(int(event.seq), []):
				state.action_instances[action.instance_id] = action.duplicate(true)
		else:
			state.hp_count += 1
			state.last_event = event.duplicate(true)
			match event.transition.kind:
				"source_created":
					state.sources[event.source.source_id] = event.source.duplicate(true)
				"link_created":
					state.links[event.link.link_id] = event.link.duplicate(true)
				"link_cancelled":
					state.links.erase(event.link.link_id)
					state.last_terminal_event = event.duplicate(true)
					state.terminal_reason = event.transition.cancellation_reason
				"source_ended":
					state.sources.erase(event.source.source_id)
					for lid in state.links.keys():
						if state.links[lid].source_id == event.source.source_id:
							state.links.erase(lid)
					state.last_terminal_event = event.duplicate(true)
					state.terminal_reason = event.transition.cancellation_reason
				"pulse":
					state.pulse_history.append(event.duplicate(true))
		state.ordering_cursor += 1
	while int(state.frame_cursor) < _recording.frames.size() and float(_recording.frames[int(state.frame_cursor)].tick) <= target:
		var frame: Dictionary = _recording.frames[int(state.frame_cursor)]
		for actor in frame.actors:
			state.actors[actor.id] = actor.duplicate(true)
		state.frame_cursor += 1
	# Pure absolute presentation sampling, including hidden higher-priority phases.
	# This does not alter original action rows or consume any extra event sequence.
	state.gaits = _locomotion.sample(target)
	if track_suffix:
		_suffix_events_applied = int(state.ordering_cursor) - _last_resume_cursor

func _vector(value: Array) -> Vector3:
	return Vector3(float(value[0]), float(value[1]), float(value[2]))

func _motion(state: Dictionary, tick: float) -> Dictionary:
	var result := {}
	var next_actors := {}
	var frame_index: int = int(state.frame_cursor)
	if tick >= 0.0 and frame_index < _recording.frames.size():
		for actor in _recording.frames[frame_index].actors:
			next_actors[actor.id] = actor
	var fraction: float = tick - floor(tick) if tick >= 0.0 else 0.0
	for id in state.actors:
		var actor: Dictionary = state.actors[id]
		var position: Vector3 = _vector(actor.position_cm)
		var facing: float = float(actor.facing_deg)
		var moving := false
		if next_actors.has(id):
			var next_position: Vector3 = _vector(next_actors[id].position_cm)
			moving = not position.is_equal_approx(next_position)
			position = position.lerp(next_position, fraction)
			facing = rad_to_deg(lerp_angle(deg_to_rad(facing), deg_to_rad(float(next_actors[id].facing_deg)), fraction))
		result[id] = {"position_cm": position, "facing_deg": facing, "moving": moving, "timing_basis": "visual_policy", "policy": "completed_frame_interpolation_v1"}
	return result

func _selection(state: Dictionary, tick: float) -> Dictionary:
	var selected := {}
	var gameplay := {}
	for id in state.actors:
		gameplay[id] = []
		var chosen := {}
		var boundary := 0
		for action in state.action_instances.values():
			if action.actor_id != id:
				continue
			if float(action.end_tick) <= tick:
				boundary = maxi(boundary, int(action.end_tick))
			if float(action.start_tick) > tick or tick >= float(action.end_tick):
				continue
			if action.action_type in ["attack", "cast"]:
				gameplay[id].append(action.duplicate(true))
			if chosen.is_empty() or PRIORITY[action.action_type] > PRIORITY[chosen.action_type] or (PRIORITY[action.action_type] == PRIORITY[chosen.action_type] and action.start_seq > chosen.start_seq):
				chosen = action
		if chosen.is_empty():
			chosen = {"battle_uuid": _recording.battle_uuid, "instance_id": "@presentation/" + JSON.stringify([_recording.battle_uuid, id, "idle", boundary]), "actor_id": id, "action_type": "idle", "animation_hint": "idle", "start_tick": boundary, "start_seq": -1, "end_tick": int(_recording.end_tick) + 1, "timing_basis": "visual_policy", "authoritative_timing": {}, "completion_reason": "presentation_fallback", "end_event_seq": null, "interrupted_action_id": null, "provenance_seqs": []}
		var descriptor: Dictionary = chosen.duplicate(true)
		descriptor.logical_action = descriptor.animation_hint
		descriptor.tick_rate = _recording.tick_rate
		descriptor.visual_policy_version = _recording.visual_policy_version
		descriptor.gait = state.gaits[id].duplicate(true)
		selected[id] = descriptor
	return {"actions": selected, "gameplay_actions": gameplay}

func _refresh() -> void:
	var chosen: Dictionary = _selection(_state, _position_tick)
	var pulses: Array = []
	for event in _state.pulse_history:
		var progress: float = (_position_tick - float(event.tick)) / maxf(1.0, float(_recording.tick_rate) * 0.8)
		if progress >= 0.0 and progress < 1.0 and _state.sources.has(event.source.source_id) and (event.link == null or _state.links.has(event.link.link_id)):
			var pulse: Dictionary = event.duplicate(true)
			pulse.visual_progress = progress
			pulses.append(pulse)
	_snapshot = {"position_tick": _position_tick, "playing": _playing, "speed": _speed, "start_tick": _recording.start_tick, "end_tick": _recording.end_tick, "tick_rate": _recording.tick_rate, "time_ms": _position_tick * 1000.0 / float(_recording.tick_rate), "actors": _state.actors, "sources": _state.sources, "links": _state.links, "recent_pulses": pulses, "last_event": _state.last_event, "last_terminal_event": _state.last_terminal_event, "terminal_reason": _state.terminal_reason, "applied_event_count": _state.hp_count, "actions": chosen.actions, "gameplay_actions": chosen.gameplay_actions, "motion": _motion(_state, _position_tick), "battle_uuid": _recording.battle_uuid, "case_id": _recording.case_id, "timeline_label": "SERVER ENCOUNTER · visual policy " + _recording.visual_policy_version, "synthetic": false, "visual_policy_version": _recording.visual_policy_version, "provenance": _recording.provenance, "ordering_cursor": _state.ordering_cursor, "frame_cursor": _state.frame_cursor}
	_snapshot.locomotion_policy_version = Locomotion.VERSION
	_snapshot.gaits = _state.gaits

func create_checkpoint() -> Dictionary:
	if _recording.is_empty():
		return {}
	# Keep the existing full-precision JSON contract for recording resources.
	# Derived gait doubles additionally use exact little-endian IEEE-754 strings:
	# Godot's decimal JSON roundtrip can otherwise change even full_precision by 1 ULP.
	return {"checkpoint_version": CHECKPOINT_VERSION, "fixture_experiment": MARKER, "battle_uuid": _recording.battle_uuid, "contract_version": _recording.contract_version, "visual_policy_version": _recording.visual_policy_version, "locomotion_policy_version": Locomotion.VERSION, "recording_binding": _binding, "position_tick": _position_tick, "speed": _speed, "clock_bits": {"position_tick": _encode_double(_position_tick), "speed": _encode_double(_speed)}, "state": _checkpoint_state(_state, true)}

func _encode_double(value: float) -> String:
	var bytes := PackedByteArray()
	bytes.resize(8)
	bytes.encode_double(0, value)
	return "f64le:" + bytes.hex_encode()

func _checkpoint_state(state: Dictionary, encode: bool) -> Dictionary:
	var stored: Dictionary = state.duplicate(true)
	for gait in stored.gaits.values():
		for key in GAIT_CHECKPOINT_FLOATS:
			if encode:
				gait[key] = _encode_double(float(gait[key]))
			else:
				# Decode only after exact equality to the independently reconstructed
				# canonical prefix, never arbitrary input or serialized objects.
				gait[key] = String(gait[key]).substr(6).hex_decode().decode_double(0)
		if not encode:
			gait.active_move_start_seq = int(gait.active_move_start_seq)
	if not encode:
		# JSON represents integers as floats. These counters/indices were already
		# checked exactly against the reconstructed prefix; restore their runtime
		# types as well as values without touching original recording fields.
		for key in ["ordering_cursor", "frame_cursor", "hp_count"]:
			stored[key] = int(stored[key])
	return stored

func _checkpoint_clock(value: Dictionary) -> Dictionary:
	if not Recording.new()._keys(value.clock_bits, ["position_tick", "speed"]):
		return {}
	var result := {}
	for key in ["position_tick", "speed"]:
		var encoded: Variant = value.clock_bits[key]
		if not encoded is String or encoded.length() != 22 or not encoded.begins_with("f64le:"):
			return {}
		for index in range(6, 22):
			if not "0123456789abcdef".contains(encoded.substr(index, 1)):
				return {}
		var exact: float = encoded.substr(6).hex_decode().decode_double(0)
		if not is_finite(exact) or (key == "position_tick" and (exact < -1.0 or exact > float(_recording.end_tick))) or (key == "speed" and (exact < 0.1 or exact > 8.0)):
			return {}
		# Existing numeric API fields may contain the exact in-memory value or
		# its exact Godot decimal JSON projection. This is no epsilon allowance:
		# the bit-encoded clock remains the sole clock used for prefix/restore.
		var projected: Variant = JSON.parse_string(JSON.stringify(exact, "", true, true))
		if value[key] != exact and value[key] != projected:
			return {}
		result[key] = exact
	return result

func _validate_checkpoint(value: Variant) -> Dictionary:
	var validator = Recording.new()
	if _recording.is_empty() or not validator._keys(value, ["checkpoint_version", "fixture_experiment", "battle_uuid", "contract_version", "visual_policy_version", "locomotion_policy_version", "recording_binding", "position_tick", "speed", "clock_bits", "state"]):
		return {"ok": false, "error": "Malformed presentation checkpoint"}
	if value.checkpoint_version != CHECKPOINT_VERSION or value.fixture_experiment != MARKER or value.battle_uuid != _recording.battle_uuid or value.contract_version != _recording.contract_version or value.visual_policy_version != _recording.visual_policy_version or value.locomotion_policy_version != Locomotion.VERSION or value.recording_binding != _binding:
		return {"ok": false, "error": "Checkpoint belongs to another recording or policy"}
	if not validator._number(value.position_tick, -1.0) or value.position_tick > _recording.end_tick or not validator._number(value.speed, 0.1) or value.speed > 8.0 or not validator._json_value(value.state):
		return {"ok": false, "error": "Invalid checkpoint clock or state"}
	var clock: Dictionary = _checkpoint_clock(value)
	if clock.is_empty():
		return {"ok": false, "error": "Invalid exact checkpoint clock"}
	var expected: Dictionary = _initial_state()
	_apply_until(expected, clock.position_tick)
	# Strict recursive JSON equality distinguishes bool from numeric zero/one,
	# while accepting Godot's integral float representation after a JSON roundtrip.
	if not _same_json(value.state, _checkpoint_state(expected, true)):
		return {"ok": false, "error": "Checkpoint state contradicts its complete recording prefix"}
	return {"ok": true, "error": "", "clock": clock}

func _same_json(a: Variant, b: Variant) -> bool:
	if (typeof(a) == TYPE_INT or typeof(a) == TYPE_FLOAT) and (typeof(b) == TYPE_INT or typeof(b) == TYPE_FLOAT):
		return a == b
	if typeof(a) != typeof(b):
		return false
	if a is Dictionary:
		if a.size() != b.size(): return false
		for key in a:
			if not b.has(key) or not _same_json(a[key], b[key]): return false
		return true
	if a is Array:
		if a.size() != b.size(): return false
		for index in a.size():
			if not _same_json(a[index], b[index]): return false
		return true
	return a == b

func restore_checkpoint(value: Variant) -> Dictionary:
	var result: Dictionary = _validate_checkpoint(value)
	if not result.ok:
		return result
	# Actually restore validated stored state. Future ticks consume only the suffix;
	# the independent prefix above exists solely to reject forged checkpoint state.
	_state = _checkpoint_state(value.state, false)
	_position_tick = result.clock.position_tick
	_speed = result.clock.speed
	_playing = false
	_last_resume_cursor = int(_state.ordering_cursor)
	_suffix_events_applied = 0
	_refresh()
	return {"ok": true, "error": ""}

func seek_from_checkpoint(value: Variant, target_tick: float) -> Dictionary:
	if not is_finite(target_tick):
		return {"ok": false, "error": "Checkpoint suffix target precedes its stored boundary"}
	var validated: Dictionary = _validate_checkpoint(value)
	if not validated.ok:
		return validated
	if target_tick < validated.clock.position_tick:
		return {"ok": false, "error": "Checkpoint suffix target precedes its stored boundary"}
	var result: Dictionary = restore_checkpoint(value)
	if not result.ok:
		return result
	seek_tick(target_tick)
	return {"ok": true, "error": ""}

func get_checkpoint_debug() -> Dictionary:
	return {"restored_cursor": _last_resume_cursor, "suffix_events_applied": _suffix_events_applied, "current_cursor": _state.get("ordering_cursor", 0)}

func get_locomotion_sessions() -> Dictionary:
	return _locomotion.get_sessions()
