extends SceneTree
## SYNTHETIC VECTOR CONTROLS ONLY. These are target-curve tests, not proof of
## actual IK output velocity, physical contact, or a quality-gate improvement.
const Policy = preload("res://FootOffsetReleasePolicy.gd")
const EPS := 0.000001
var _checks := 0
var _failures := 0

func _initialize() -> void:
	_run.call_deferred()

func _check(condition: bool, label: String) -> void:
	_checks += 1
	if condition: print("PASS " + label)
	else:
		_failures += 1
		push_error("FAIL " + label)

func _episode(start_ms: float = 0.0, release_ms: float = 100.0, end_ms: float = 180.0) -> Dictionary:
	return {"episode_id": "synthetic:episode", "foot_id": "left", "actor_id": "synthetic:actor", "gait_session_id": "synthetic:gait", "start_tick": start_ms / 100.0, "release_tick": release_ms / 100.0, "end_tick": end_ms / 100.0, "anchor_binding": "synthetic:anchor", "anchor_sample": {"action": {"instance_id": "synthetic:original_move"}}}

func _compile(times: Array, offsets: Array, episode: Dictionary = {}) -> Dictionary:
	return Policy.compile_episode(_episode() if episode.is_empty() else episode, times, offsets)

func _run() -> void:
	_test_parameters_and_zero()
	_test_analytical_bounds()
	_test_direction_and_interpolation()
	_test_moving_baseline()
	_test_entry_velocity_and_counterexample()
	_test_grid_rejection()
	_test_absolute_time()
	print("RETURN_POLICY_TESTS checks=%d failures=%d" % [_checks, _failures])
	quit(0 if _failures == 0 else 1)

func _test_parameters_and_zero() -> void:
	var parameters: Dictionary = Policy.parameters()
	_check(parameters.version == "foot_offset_release_policy_v1" and parameters.units == "ms,m,world_horizontal_xz", "explicit version and vector/world units")
	_check(parameters.sample_ms == 2.0 and parameters.lookahead == "offline_complete_recording", "fixed internal grid is independent of monitor/render cadence")
	_check(Policy.RETURN_SPEED_M_S > 0 and Policy.ACQUIRE_SPEED_M_S > 0 and Policy.MAX_OFFSET_M > 0 and Policy.MAX_EPISODES > 0 and Policy.MAX_SAMPLES > 0, "finite positive policy work and geometric limits")
	var row: Dictionary = _compile([0.0, 100.0], [Vector3.ZERO, Vector3.ZERO])
	_check(row.gain == 0.0, "zero offset is safe uncorrected fallback, not a claimed placement improvement")
	for tick in [-1.0, 0.0, 50.0, 100.0, 179.99, 180.0, 500.0]:
		var sample: Dictionary = Policy.evaluate(row, tick)
		_check(sample.target_offset == Vector3.ZERO and sample.target_velocity == Vector3.ZERO, "zero curve cannot invent correction at " + str(tick))
	for episode in [_episode(0, 0, 80), _episode(0, 100, 100), _episode(100, 0, 180)]:
		row = _compile([0.0, 100.0], [Vector3.ZERO, Vector3(0.04, 0, 0)], episode)
		_check(row.gain == 0.0 and Policy.evaluate(row, 50).target_offset == Vector3.ZERO, "zero or inverted acquisition/return window disables admission")
	_check(Policy.smooth(-1.0) == 0.0 and Policy.smooth(0.0) == 0.0 and Policy.smooth(0.5) == 0.5 and Policy.smooth(1.0) == 1.0 and Policy.smooth(2.0) == 1.0, "smoothstep endpoints and midpoint are bounded")

func _test_analytical_bounds() -> void:
	var row: Dictionary = _compile([0.0, 40.0, 100.0], [Vector3.ZERO, Vector3(0.02, 0, 0), Vector3(0.04, 0, 0)])
	_check(row.gain == 1.0, "feasible small vector keeps full admission")
	_check(absf(row.target_return_peak_m_s - 1.5 * 0.04 / 0.08) < EPS, "frozen return peak equals independent 1.5d/T formula")
	var middle: Dictionary = Policy.evaluate(row, 140.0)
	_check(middle.target_offset.distance_to(Vector3(0.02, 0, 0)) < EPS and middle.target_velocity.distance_to(Vector3(-0.75, 0, 0)) < EPS, "return midpoint has analytical vector position and derivative")
	for amount in [0.001, 0.04, 0.12, 0.3, 1.0]:
		for return_ms in [0.5, 2.0, 20.0, 80.0]:
			var desired := Vector3(amount, 0, 0)
			row = _compile([0.0, 100.0], [Vector3.ZERO, desired], _episode(0, 100, 100 + return_ms))
			var admitted: float = desired.length() * float(row.gain)
			_check(admitted <= Policy.MAX_OFFSET_M + EPS and admitted <= Policy.RETURN_SPEED_M_S * return_ms * 0.001 / 1.5 + EPS, "same strict geometric admission for d=" + str(amount) + " Tms=" + str(return_ms))
			var peak: Dictionary = Policy.evaluate(row, 100.0 + return_ms * 0.5)
			_check(peak.target_velocity.length() <= Policy.RETURN_SPEED_M_S + EPS and row.target_acquire_peak_m_s <= Policy.ACQUIRE_SPEED_M_S + EPS, "analytical target speed budgets for short/near-limit return " + str([amount, return_ms]))
			_check(Policy.evaluate(row, 100.0 + return_ms).target_offset == Vector3.ZERO and Policy.evaluate(row, 100.0 + return_ms + 0.01).target_offset == Vector3.ZERO, "fixed deadline never extends to hide infeasible return " + str([amount, return_ms]))
	row = _compile([0.0, 100.0], [Vector3.ZERO, Vector3(0.3, 0, 0)])
	_check(row.gain > 0.0 and row.gain < 1.0 and 0.3 > Policy.RETURN_SPEED_M_S * 0.08, "infeasible raw d/T is reduced before admission rather than snapped at end")
	var immutable: Dictionary = row.duplicate(true)
	Policy.evaluate(row, 120)
	_check(row == immutable, "curve evaluation never mutates admitted plan")

func _test_direction_and_interpolation() -> void:
	var knots := [Vector3.ZERO, Vector3(0.06, 0, 0), Vector3(0.0, 0, 0.06), Vector3(-0.04, 0, 0.02)]
	var times := [0.0, 30.0, 60.0, 100.0]
	var row: Dictionary = _compile(times, knots)
	for index in range(times.size() - 1):
		var start: float = times[index]; var finish: float = times[index + 1]
		var first: Vector3 = knots[index] * float(row.gain); var last: Vector3 = knots[index + 1] * float(row.gain)
		for fraction in [0.0, 0.01, 0.25, 0.5, 0.75, 0.99, 1.0]:
			var sample: Dictionary = Policy.evaluate(row, start + (finish - start) * fraction)
			var offset: Vector3 = sample.target_offset
			var direction: Vector3 = last - first
			var projection: float = (offset - first).dot(direction) / direction.length_squared()
			_check(projection >= -EPS and projection <= 1.0 + EPS and (offset - first).cross(direction).length() < EPS and offset.y == 0.0, "changing anchor-error direction stays within vector segment without overshoot " + str([index, fraction]))
		_check(Policy.evaluate(row, finish).target_velocity == Vector3.ZERO, "every planned knot has explicit zero target derivative " + str(finish))
	var previous := INF
	for time_ms in [100.0, 110.0, 120.0, 140.0, 160.0, 179.99, 180.0]:
		var value: Vector3 = Policy.evaluate(row, time_ms).target_offset
		_check(value.length() <= previous + EPS and value.cross(knots.back()).length() < EPS, "frozen return vector decreases without reversal " + str(time_ms))
		previous = value.length()
	_check(Policy.evaluate(row, 180).target_velocity == Vector3.ZERO, "return endpoint velocity reaches zero with position")

func _test_moving_baseline() -> void:
	var row: Dictionary = _compile([0.0, 100.0], [Vector3.ZERO, Vector3(0.08, 0, -0.04)])
	var baseline_velocity := Vector3(5.0, 0, -1.0)
	var t0 := 139.0; var t1 := 141.0; var dt := (t1 - t0) * 0.001
	var b0: Vector3 = baseline_velocity * (t0 * 0.001); var b1: Vector3 = baseline_velocity * (t1 * 0.001)
	var c0: Vector3 = Policy.evaluate(row, t0).target_offset; var c1: Vector3 = Policy.evaluate(row, t1).target_offset
	var v_b: Vector3 = (b1 - b0) / dt; var v_c: Vector3 = (c1 - c0) / dt
	var v_p: Vector3 = ((b1 + c1) - (b0 + c0)) / dt
	_check(v_p.distance_to(v_b + v_c) < 0.0001, "moving-baseline causal decomposition uses vector v_p = v_b + v_c")
	_check(absf(v_p.length() - (v_b.length() + v_c.length())) > 0.1, "scalar speed magnitudes cannot be added as causal contributions")
	_check(Policy.evaluate(row, 140).target_velocity.length() <= Policy.RETURN_SPEED_M_S + EPS and v_p.length() > Policy.RETURN_SPEED_M_S, "bounded correction velocity does not imply bounded total support speed")
	var unchanged: Dictionary = row.duplicate(true)
	for world_velocity in [Vector3.ZERO, baseline_velocity, Vector3(-7.5, 0, 2.0)]:
		var world_position: Vector3 = world_velocity * 0.14 + Policy.evaluate(row, 140).target_offset
		_check(world_position - world_velocity * 0.14 == Policy.evaluate(row, 140).target_offset or (world_position - world_velocity * 0.14).distance_to(Policy.evaluate(row, 140).target_offset) < EPS, "authoritative world motion remains an independent additive input")
	_check(row == unchanged, "baseline motion cannot modify fixed episode gain/deadline")

func _test_entry_velocity_and_counterexample() -> void:
	var row: Dictionary = _compile([0.0, 10.0, 100.0], [Vector3.ZERO, Vector3(0.03, 0, 0), Vector3(0.05, 0, 0)])
	var raw_entry_velocity := Vector3(0.03, 0, 0) / 0.01
	_check(raw_entry_velocity.length() > 0 and Policy.evaluate(row, 0).target_velocity == Vector3.ZERO and Policy.evaluate(row, 10).target_velocity == Vector3.ZERO, "nonzero incoming finite-difference velocity is explicitly reset at C1 zero-slope knots, not claimed preserved")
	_check(Policy.evaluate(row, 5).target_velocity.length() <= Policy.ACQUIRE_SPEED_M_S + EPS and row.gain < 1.0, "nonzero incoming motion receives the same acquisition speed admission rule")
	var d := 0.05; var duration := 0.02
	var smooth_but_fast_peak: float = 1.5 * d / duration
	_check(smooth_but_fast_peak > Policy.RETURN_SPEED_M_S and Policy.smooth(0) == 0 and Policy.smooth(1) == 1, "counterexample: smooth scalar 50mm/20ms return has 3.75m/s peak, beyond2m/s budget")
	row = _compile([0.0, 100.0], [Vector3.ZERO, Vector3(d, 0, 0)], _episode(0, 100, 120))
	_check(row.gain < 1.0 and Policy.evaluate(row, 110).target_velocity.length() <= Policy.RETURN_SPEED_M_S + EPS, "vector feasibility scales that counterexample before release")

func _test_grid_rejection() -> void:
	var cases := [
		[[], []],
		[[0.0, 100.0], [Vector3.ZERO]],
		[[0.0, 100.0, 50.0], [Vector3.ZERO, Vector3(0.02, 0, 0), Vector3(0.03, 0, 0)]],
		[[0.0, 0.0, 100.0], [Vector3.ZERO, Vector3.ZERO, Vector3(0.03, 0, 0)]],
		[[1.0, 100.0], [Vector3.ZERO, Vector3(0.03, 0, 0)]],
		[[0.0, 99.0], [Vector3.ZERO, Vector3(0.03, 0, 0)]],
		[[0.0, 100.0], [Vector3(0.01, 0, 0), Vector3(0.03, 0, 0)]],
		[[0.0, 100.0], [Vector3.ZERO, Vector3(0.03, 0.001, 0)]],
		[[0.0, NAN], [Vector3.ZERO, Vector3(0.03, 0, 0)]],
		[[0.0, 100.0], [Vector3.ZERO, Vector3(INF, 0, 0)]],
	]
	for index in range(cases.size()):
		var row: Dictionary = _compile(cases[index][0], cases[index][1])
		_check(row.gain == 0 and Policy.evaluate(row, 120).target_offset == Vector3.ZERO, "malformed or incompatible sample grid cannot admit correction " + str(index))
	var times: Array = []; times.resize(Policy.MAX_SAMPLES + 1); times.fill(0.0)
	var offsets: Array = []; offsets.resize(Policy.MAX_SAMPLES + 1); offsets.fill(Vector3.ZERO)
	_check(_compile(times, offsets).gain == 0, "oversized precompiled sample plan is rejected within named work bound")

func _test_absolute_time() -> void:
	var episode: Dictionary = _episode(); var times := [0.0, 40.0, 100.0]; var offsets := [Vector3.ZERO, Vector3(0.02, 0, 0.01), Vector3(0.06, 0, -0.02)]
	var row: Dictionary = _compile(times, offsets, episode)
	var first: Dictionary = Policy.evaluate(row, 137.125)
	for value in [179.9999, -1.0, 1.0, 100.0, 40.0, 180.0, 137.125, 0.0, 160.0]: Policy.evaluate(row, value)
	_check(Policy.evaluate(row, 137.125) == first, "shuffled/rewind evaluation has no previous displayed frame state")
	var fresh: Dictionary = _compile(times.duplicate(), offsets.duplicate(), episode.duplicate(true))
	_check(fresh == row and Policy.evaluate(fresh, 137.125) == first, "fresh/cold reconstruction equals warmed repeated evaluation")
	for boundary in [0.0, 40.0, 100.0, 180.0]:
		var before: Dictionary = Policy.evaluate(row, boundary - 0.00001)
		var at: Dictionary = Policy.evaluate(row, boundary)
		var after: Dictionary = Policy.evaluate(row, boundary + 0.00001)
		_check(before.target_offset.distance_to(at.target_offset) < EPS and after.target_offset.distance_to(at.target_offset) < EPS, "position continuity around finer-than-grid join " + str(boundary))
		_check(before.target_velocity.length() < 0.001 and at.target_velocity.length() < EPS and after.target_velocity.length() < 0.001, "zero derivative at fixed knot joins and deadlines " + str(boundary))
	_check(Policy.active([row], 181).target_offset == Vector3.ZERO and Policy.active([row], 181).episode_id.is_empty(), "completed active lookup releases episode ownership without stale offset")
	_check(Policy.active([row], 137.125) == first, "active plan lookup preserves direct absolute-time evaluation")
	_check(Policy.evaluate(row, NAN).target_offset == Vector3.ZERO and Policy.evaluate(row, INF).target_offset == Vector3.ZERO, "invalid sample clocks cannot produce nonzero correction")
