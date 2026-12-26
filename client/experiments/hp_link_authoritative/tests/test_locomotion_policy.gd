extends SceneTree
## Real-recording model checks plus explicitly synthetic visual-policy unit
## controls for walk/reversal/STOP/death not present in the genuine recording.
## These controls are never supplied to the authoritative recording validator.

const Policy = preload("res://LocomotionVisualPolicy.gd")
const Timeline = preload("res://AuthoritativeTimeline.gd")
const Recording = preload("res://AuthoritativeRecording.gd")
const PATH := "res://fixtures/authoritative_encounter.json"
var _checks := 0
var _failures := 0
var _recording: Dictionary = {}
var _bytes := ""

func _initialize() -> void:
	_run.call_deferred()

func _check(condition: bool, label: String) -> void:
	_checks += 1
	if condition: print("PASS " + label)
	else:
		_failures += 1
		push_error("FAIL " + label)

func _run() -> void:
	_bytes = FileAccess.get_file_as_string(PATH)
	var loaded: Dictionary = Recording.new().load_file(PATH)
	_check(loaded.ok, "genuine unchanged A1.5 recording validates")
	if loaded.ok:
		_recording = loaded.recording
		_test_real_sessions()
		_test_real_clock_checkpoint()
		_test_controls()
		_test_policy_rejection()
		_check(FileAccess.get_file_as_string(PATH) == _bytes, "authoritative recording bytes remain unchanged")
	print("LOCOMOTION_POLICY_TESTS checks=%d failures=%d" % [_checks, _failures])
	quit(0 if _failures == 0 else 1)

func _test_real_sessions() -> void:
	var before := JSON.stringify(_recording, "", true, true)
	var policy = Policy.new()
	_check(policy.configure(_recording).ok, "gait policy accepts validated real recording")
	var sessions: Dictionary = policy.get_sessions()
	_check(sessions.a0[0].segments.size() == 11 and sessions.b0[0].segments.size() == 7 and sessions.c0[0].segments.size() == 4, "real initial contiguous run spans are A0..10 B0..6 C0..3")
	var early: Dictionary = policy.sample(0.5).a0
	var next: Dictionary = policy.sample(1.5).a0
	_check(early.gait_session_id == next.gait_session_id and early.active_move_instance_id != next.active_move_instance_id, "new authoritative MOVE retains independent gait identity")
	_check(is_equal_approx(early.phase_clock_seconds, 0.05) and is_equal_approx(next.phase_clock_seconds, 0.15), "phase uses stable origin across original MOVE boundary")
	var slow: Dictionary = policy.sample(2.5).a0
	_check(is_equal_approx(slow.reference_speed_cm_s, 750) and is_equal_approx(slow.current_speed_cm_s, 500) and is_equal_approx(slow.playback_rate, 0.75), "real 75-to-50cm step uses contextual speed ratio and existing lower clamp")
	_check(is_equal_approx(slow.phase_clock_seconds, 0.2375), "piecewise rate integral retains preceding phase when speed changes")
	var before_seam: Dictionary = policy.sample(1.99999).a0
	var at_seam: Dictionary = policy.sample(2.0).a0
	_check(absf(float(at_seam.phase_clock_seconds) - float(before_seam.phase_clock_seconds)) < 0.00001 and at_seam.phase_clock_seconds > before_seam.phase_clock_seconds, "real speed-change seam has continuous absolute gait clock")
	var curved_start: Dictionary = policy.sample(0.25).b0
	var curved_end: Dictionary = policy.sample(3.75).b0
	_check(curved_start.gait_session_id == curved_end.gait_session_id and curved_end.phase_clock_seconds > curved_start.phase_clock_seconds, "real curved path/facing changes preserve gait session")
	_check(policy.sample(2.5) == policy.sample(2.5), "repeated same MOVE/time processing is idempotent")
	var stopped: Dictionary = policy.sample(11.0).a0
	_check(not stopped.active and stopped.gait_session_id == early.gait_session_id and stopped.active_move_instance_id.is_empty() and stopped.terminal_reason == "movement_gap", "walk-to-idle retains ended diagnostic session without active movement")
	_check(policy.sample(11.0).a0.phase_clock_seconds == policy.sample(12.5).a0.phase_clock_seconds, "idle freezes completed gait clock")
	var restarted: Dictionary = policy.sample(23.0).a0
	_check(restarted.active and restarted.gait_session_id != early.gait_session_id and restarted.phase_clock_seconds == 0, "idle-to-walk starts a legitimate new gait origin")
	var forced_count := 0
	for event in _recording.ordinary_events:
		if event.event_type != "MOVE" or event.payload.get("movement_intent") != "forced": continue
		forced_count += 1
		var forced: Dictionary = policy.sample(float(event.tick) + 0.25)[event.actor_combatant_id]
		_check(not forced.active, "forced displacement cannot create run gait seq" + str(event.seq))
	_check(forced_count == 9, "all nine genuine knockback MOVE operations inspected")
	var expiry_before: Dictionary = policy.sample(69.99999).c0
	var expiry_after: Dictionary = policy.sample(70.00001).c0
	_check(expiry_before.gait_session_id == expiry_after.gait_session_id and expiry_after.phase_clock_seconds > expiry_before.phase_clock_seconds and expiry_after.phase_clock_seconds - expiry_before.phase_clock_seconds < 0.00001, "real link expiry does not reset continuing recipient gait")
	_check(JSON.stringify(_recording, "", true, true) == before, "policy cannot mutate authoritative moves/actions/resources")
	sessions.a0.clear()
	_check(not policy.get_sessions().a0.is_empty(), "session inspection returns a defensive copy")

func _test_real_clock_checkpoint() -> void:
	var model = Timeline.new()
	_check(model.load_recording(_recording).ok, "timeline loads independent visual locomotion policy")
	_check(model.get_snapshot().locomotion_policy_version == Policy.VERSION, "snapshot explicitly names supported gait policy")
	_check(not model.get_snapshot().gaits.a0.active and model.get_snapshot().gaits.a0.gait_session_id.is_empty(), "before activation contains no invented gait")
	model.seek_tick(2.5)
	var expected: Dictionary = model.get_snapshot()
	_check(expected.gaits.a0 == expected.actions.a0.gait, "selected action descriptor receives copied independent logical gait")
	for action in _recording.actions:
		if action.instance_id != expected.actions.a0.instance_id: continue
		for key in action:
			_check(expected.actions.a0[key] == action[key], "original selected action field preserved " + key)
	var checkpoint: Dictionary = model.create_checkpoint()
	_check(checkpoint.checkpoint_version == "hp_link_presentation_checkpoint_v2" and checkpoint.locomotion_policy_version == Policy.VERSION and checkpoint.state.gaits.a0.gait_session_id == expected.gaits.a0.gait_session_id and checkpoint.state.gaits.a0.phase_clock_seconds is String and checkpoint.state.gaits.a0.phase_clock_seconds.begins_with("f64le:"), "checkpoint v2 binds gait identity and stores bit-exact derived numeric state")
	model.seek_tick(60.5)
	_check(model.restore_checkpoint(checkpoint).ok and model.get_snapshot() == expected, "checkpoint restores gait origin/clock/instance plus original complete state")
	model.play()
	model.advance(0.1)
	model.pause()
	var continuous: Dictionary = model.get_snapshot()
	var direct = Timeline.new()
	direct.load_recording(_recording)
	direct.seek_tick(3.5)
	_check(continuous == direct.get_snapshot(), "checkpoint suffix and direct seek preserve exact logical gait and overlay state")
	model.seek_tick(70.5)
	model.seek_tick(3.5)
	_check(model.get_snapshot() == continuous, "backward then forward seek exactly reconstructs gait state")
	model.restart()
	model.seek_tick(3.5)
	_check(model.get_snapshot() == continuous, "restart then seek reconstructs same session ID and phase integral")
	model.pause()
	model.advance(10)
	_check(model.get_snapshot() == continuous, "pause freezes gait and higher-priority presentation state")
	model.set_speed(2)
	model.play()
	model.advance(0.1)
	model.pause()
	direct.set_speed(2)
	direct.seek_tick(5.5)
	_check(model.get_snapshot() == direct.get_snapshot(), "playback speed scales one timeline rather than changing recorded gait rate")
	model.seek_tick(70.5)
	var expiry: Dictionary = model.get_snapshot()
	_check(expiry.links.is_empty() and expiry.sources.size() == 1 and expiry.gaits.c0.active, "link termination coexists with independent recipient gait")
	model.seek_tick(80)
	_check(model.get_snapshot().sources.is_empty() and model.get_snapshot().recent_pulses.is_empty(), "source expiry and overlay cleanup remain unchanged")
	var roundtrip: Variant = JSON.parse_string(JSON.stringify(checkpoint, "", true, true))
	var roundtrip_result: Dictionary = model.restore_checkpoint(roundtrip)
	if not roundtrip_result.ok:
		print("CHECKPOINT_ROUNDTRIP_DIAGNOSTIC " + JSON.stringify({"error": roundtrip_result.error, "numeric_differences": _numeric_differences(checkpoint, roundtrip)}, "", true, true))
	_check(roundtrip_result.ok and model.get_snapshot() == expected, "full-precision checkpoint roundtrip preserves bit-exact gait integral and complete state")
	_check(var_to_bytes(model.get_snapshot().gaits.a0.phase_clock_seconds) == var_to_bytes(expected.gaits.a0.phase_clock_seconds), "JSON checkpoint preserves the formerly lost phase-clock ULP")
	for key in ["gait_session_id", "policy_version", "active_move_instance_id", "logical_hint"]:
		var forged: Dictionary = checkpoint.duplicate(true)
		forged.state.gaits.a0[key] = "forged"
		_check(not model.restore_checkpoint(forged).ok, "checkpoint rejects forged gait identity " + key)
	for key in ["session_start_tick", "session_end_tick", "phase_clock_seconds", "playback_rate", "reference_speed_cm_s", "current_speed_cm_s", "active_move_start_tick", "active_move_end_tick"]:
		var forged: Dictionary = checkpoint.duplicate(true)
		var bits: PackedByteArray = String(forged.state.gaits.a0[key]).substr(6).hex_decode()
		bits[0] = bits[0] ^ 1
		forged.state.gaits.a0[key] = "f64le:" + bits.hex_encode()
		_check(not model.restore_checkpoint(forged).ok, "checkpoint rejects one-bit forged gait numeric state " + key)
	for malformed in [true, 0.2375, "0.2375", "f64le:", "f64le:000000000000f87f", "f64le:676666666666CE3F"]:
		var rejected: Dictionary = checkpoint.duplicate(true)
		rejected.state.gaits.a0.phase_clock_seconds = malformed
		_check(not model.restore_checkpoint(rejected).ok, "checkpoint rejects noncanonical or invalid exact gait encoding " + str(malformed))
	var forged: Dictionary = checkpoint.duplicate(true)
	forged.state.gaits.a0.active_move_start_seq += 1
	_check(not model.restore_checkpoint(forged).ok, "checkpoint rejects forged original MOVE sequence")
	forged = checkpoint.duplicate(true)
	forged.locomotion_policy_version = "future"
	_check(not model.restore_checkpoint(forged).ok, "checkpoint rejects unsupported gait policy")
	forged = checkpoint.duplicate(true)
	forged.checkpoint_version = "hp_link_presentation_checkpoint_v1"
	_check(not model.restore_checkpoint(forged).ok, "old checkpoint does not silently omit gait continuity state")
	model.seek_tick(0.0)
	model.set_speed(1.0)
	model.play()
	for index in 7: model.advance(0.01667)
	model.pause()
	var fractional: Dictionary = model.get_snapshot()
	var fractional_checkpoint: Dictionary = model.create_checkpoint()
	var fractional_json: Variant = JSON.parse_string(JSON.stringify(fractional_checkpoint, "", true, true))
	_check(fractional_json.position_tick != fractional_checkpoint.position_tick, "control reproduces Godot decimal roundtrip loss in accumulated presentation tick")
	_check(model.restore_checkpoint(fractional_json).ok and model.get_snapshot() == fractional, "exact checkpoint clock restores full logical state after fractional JSON drift")
	_check(model.seek_from_checkpoint(fractional_json, fractional.position_tick).ok and model.get_snapshot() == fractional, "checkpoint suffix compares exact clock rather than rounded numeric projection")
	for key in ["position_tick", "speed"]:
		for replacement in [true, "f64le:", "f64le:000000000000f87f"]:
			var bad_clock: Dictionary = fractional_checkpoint.duplicate(true)
			bad_clock.clock_bits[key] = replacement
			_check(not model.restore_checkpoint(bad_clock).ok, "checkpoint rejects malformed exact clock " + key + " " + str(replacement))
		var bad_clock: Dictionary = fractional_checkpoint.duplicate(true)
		bad_clock[key] = true
		_check(not model.restore_checkpoint(bad_clock).ok, "checkpoint numeric clock cannot be boolean " + key)
		bad_clock = fractional_checkpoint.duplicate(true)
		bad_clock[key] += 0.01
		_check(not model.restore_checkpoint(bad_clock).ok, "checkpoint numeric clock must match its exact binary binding " + key)

func _unit_recording(steps: Array) -> Dictionary:
	# Deliberately incomplete server schema: this is only a visual-policy unit input.
	var raw := {"battle_uuid": "synthetic-policy-unit-control", "tick_rate": 10, "initial_actors": [{"id": "a0"}], "ordinary_events": [], "actions": []}
	for index in steps.size():
		var step: Dictionary = steps[index]
		var kind: String = step.get("kind", "MOVE")
		var payload: Dictionary = step.get("payload", {}).duplicate(true)
		var event := {"event_type": kind, "actor_combatant_id": "a0", "tick": step.tick, "seq": index, "target_ids": ["a0"], "payload": payload}
		if kind == "MOVE":
			var from_cm: Array = step.get("from", [0, 0])
			var to_cm: Array = step.get("to", [75, 0])
			var duration: float = float(step.get("duration_ms", 100))
			payload.merge({"from": {"x": from_cm[0], "z": from_cm[1]}, "to": {"x": to_cm[0], "z": to_cm[1]}, "movement_duration_ms": duration}, true)
			raw.actions.append({"action_type": "move", "instance_id": "unit-move:" + str(index), "actor_id": "a0", "animation_hint": step.get("hint", "run"), "start_tick": step.tick, "end_tick": float(step.tick) + duration / 100, "start_seq": index})
		raw.ordinary_events.append(event)
	return raw

func _test_controls() -> void:
	print("SYNTHETIC_VISUAL_POLICY_CONTROLS: not authentic server encounter variants")
	var steps: Array = [{"tick": 0, "from": [0, 0], "to": [75, 0], "hint": "walk"}, {"tick": 1, "from": [75, 0], "to": [150, 0], "hint": "run"}, {"tick": 2, "from": [150, 0], "to": [150, 75]}, {"tick": 3, "from": [150, 75], "to": [150, -75]}, {"tick": 4, "from": [150, -75], "to": [150, -375]}]
	var policy = Policy.new()
	_check(policy.configure(_unit_recording(steps)).ok, "unit: explicitly synthetic walk/run/turn controls accepted")
	var first: Dictionary = policy.sample(0.5).a0
	for tick in [1.5, 2.5, 3.5, 4.5]:
		_check(policy.sample(tick).a0.gait_session_id == first.gait_session_id, "unit: same mapped move family/speed/direction does not create gameplay identity " + str(tick))
	_check(policy.sample(0.5).a0.logical_hint == "walk" and policy.sample(1.5).a0.logical_hint == "run", "unit: preserve original walk/run hint; actual mapper uses one supported clip")
	_check(policy.sample(3.5).a0.playback_rate == 2 and policy.sample(4.5).a0.playback_rate == 2, "unit: speed scaling uses inherited maximum clamp")
	_check(is_equal_approx(policy.sample(4.5).a0.phase_clock_seconds, 0.6), "unit: direction reversal does not reset piecewise phase")
	for kind in ["STOP", "KNOCKDOWN", "DEATH", "GET_UP_START", "GET_UP_COMPLETE"]:
		var input := _unit_recording([{"tick": 0, "duration_ms": 300}, {"kind": kind, "tick": 1}, {"tick": 3, "from": [75, 0], "to": [150, 0]}])
		policy.configure(input)
		var running: Dictionary = policy.sample(0.5).a0
		var terminal: Dictionary = policy.sample(1.0).a0
		_check(not terminal.active and terminal.terminal_reason == kind.to_lower() and terminal.gait_session_id == running.gait_session_id, "unit: explicit barrier terminates logical gait " + kind)
		_check(policy.sample(3.0).a0.gait_session_id != running.gait_session_id and policy.sample(3.0).a0.phase_clock_seconds == 0, "unit: authorized later MOVE starts fresh gait after " + kind)
	policy.configure(_unit_recording([{"tick": 0}, {"tick": 1, "from": [75, 0], "to": [150, 0], "hint": "hit_knockback", "payload": {"movement_intent": "forced", "movement_reason": "forced_knockback"}}]))
	_check(not policy.sample(1.5).a0.active and policy.sample(1.5).a0.terminal_reason == "forced_displacement", "unit: forced displacement is not voluntary locomotion")
	policy.configure(_unit_recording([{"tick": 0}, {"tick": 1, "from": [75, 0], "to": [75, 0]}]))
	_check(not policy.sample(1.5).a0.active and policy.sample(1.5).a0.terminal_reason == "zero_distance", "unit: zero-distance move becomes stopped presentation")
	policy.configure(_unit_recording([{"tick": 0}, {"tick": 3, "from": [75, 0], "to": [150, 0]}]))
	_check(not policy.sample(2.0).a0.active and policy.sample(3.0).a0.phase_clock_seconds == 0, "unit: real time gap ends gait and starts a later origin")
	policy.configure(_unit_recording([{"tick": 0}, {"tick": 1, "from": [100, 0], "to": [175, 0]}]))
	_check(policy.sample(0.5).a0.gait_session_id != policy.sample(1.5).a0.gait_session_id, "unit: discontinuous coordinates start a new presentation session without correction")
	policy.configure(_unit_recording([{"tick": 0, "duration_ms": 200}, {"tick": 1, "from": [75, 0], "to": [150, 0]}]))
	_check(policy.sample(0.5).a0.gait_session_id != policy.sample(1.5).a0.gait_session_id, "unit: overlapping MOVE ownership is an explicit new session")
	for higher in ["ATTACK_START", "HIT_REACTION", "SKILL_CAST_START"]:
		policy.configure(_unit_recording([{"tick": 0}, {"kind": higher, "tick": 1}, {"tick": 1, "from": [75, 0], "to": [150, 0]}, {"tick": 2, "from": [150, 0], "to": [225, 0]}]))
		_check(policy.sample(0.5).a0.gait_session_id == policy.sample(2.5).a0.gait_session_id and is_equal_approx(policy.sample(2.5).a0.phase_clock_seconds, 0.25), "unit: temporary full-body priority preserves independent gait clock " + higher)
	policy.configure(_unit_recording([{"tick": 0}, {"kind": "STOP", "tick": 1}, {"tick": 1, "from": [75, 0], "to": [150, 0]}]))
	_check(policy.sample(0.999).a0.gait_session_id != policy.sample(1.0).a0.gait_session_id, "unit: same-tick STOP then MOVE respects original ordering")

func _test_policy_rejection() -> void:
	var policy = Policy.new()
	_check(not policy.configure(_recording, "unsupported_future").ok and policy.sample(1).is_empty(), "unsupported gait policy fails closed before sampling")
	var model = Timeline.new()
	model.load_recording(_recording)
	_check(not model.load_recording(_recording, "unsupported_future").ok and model.get_snapshot().is_empty(), "timeline rejects unsupported presentation policy and clears old state")
	for value in [true, NAN, INF, "75"]:
		var raw: Dictionary = _unit_recording([{"tick": 0}])
		raw.ordinary_events[0].payload.to.x = value
		_check(not policy.configure(raw).ok and policy.sample(1).is_empty(), "unit: malformed locomotion endpoint rejected " + str(value))
	var raw: Dictionary = _unit_recording([{"tick": 0}])
	raw.ordinary_events[0].payload.erase("from")
	_check(not policy.configure(raw).ok, "unit: missing original locomotion endpoints rejected")

func _numeric_differences(a: Variant, b: Variant, path: String = "") -> Array:
	var result: Array = []
	if (typeof(a) == TYPE_INT or typeof(a) == TYPE_FLOAT) and (typeof(b) == TYPE_INT or typeof(b) == TYPE_FLOAT):
		if a != b:
			result.append({"path": path, "before": a, "after": b, "delta": float(b) - float(a), "before_bits": var_to_bytes(float(a)).hex_encode(), "after_bits": var_to_bytes(float(b)).hex_encode()})
	elif a is Dictionary and b is Dictionary:
		for key in a:
			if b.has(key): result.append_array(_numeric_differences(a[key], b[key], path + "." + str(key)))
	elif a is Array and b is Array:
		for index in mini(a.size(), b.size()):
			result.append_array(_numeric_differences(a[index], b[index], path + "[" + str(index) + "]"))
	return result
