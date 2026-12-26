extends RefCounted

## Pure, replay-time projectile presentation policy.
##
## This helper never performs collision, targeting, damage or simulation.  Its
## output is solely a deterministic presentation transform derived from the
## authoritative spawn/terminal endpoints and Replay time.

const LINEAR_AUTHORITATIVE := "LINEAR_AUTHORITATIVE"
const ARC_AUTHORITATIVE := "ARC_AUTHORITATIVE"
const HOMING_TARGET_PRESENTATION := "HOMING_TARGET_PRESENTATION"
const TERMINAL_ONLY_DEGRADED := "TERMINAL_ONLY_DEGRADED"
const INSTANT_EFFECT := "INSTANT_EFFECT"

const _EPSILON := 0.000001
const _MAX_GUIDANCE_CM := 180.0
const _MAX_ARC_HEIGHT_CM := 350.0


static func classify(payload: Dictionary, hints: Dictionary, has_target_provider: bool = false) -> String:
	var merged: Dictionary = hints.duplicate(true)
	for key: Variant in payload.keys():
		merged[key] = payload[key]
	var spawn_known: bool = _point_known(merged.get("spawn_position", {}))
	var terminal_known: bool = _point_known(merged.get("impact_position", merged.get("target_point", {})))
	var travel_ms: float = _finite_float(merged.get("projectile_travel_ms", 0.0))
	var travel_ticks: int = _safe_int(merged.get("projectile_travel_ticks", 0))
	var terminal_time_known: bool = merged.has("impact_time_ms") or merged.has("impact_tick") or travel_ms > 0.0 or travel_ticks > 0
	if bool(merged.get("instant_effect", false)) or (terminal_time_known and not spawn_known and not terminal_known):
		return INSTANT_EFFECT
	if bool(merged.get("homing", false)):
		if str(merged.get("target_id", "")).strip_edges() != "" and terminal_known and terminal_time_known and has_target_provider:
			return HOMING_TARGET_PRESENTATION
		return TERMINAL_ONLY_DEGRADED
	var trajectory: String = str(merged.get("trajectory_type", merged.get("projectile_trajectory", ""))).to_lower()
	var arc_height: float = _finite_float(merged.get("arc_height_cm", merged.get("arc_height", 0.0)))
	if trajectory in ["arc", "lob", "parabola"] or arc_height > 0.0:
		return ARC_AUTHORITATIVE if spawn_known and terminal_known and terminal_time_known else TERMINAL_ONLY_DEGRADED
	if spawn_known and terminal_known and terminal_time_known:
		return LINEAR_AUTHORITATIVE
	return TERMINAL_ONLY_DEGRADED


static func normalized_progress(current_time_ms: float, spawn_time_ms: float, terminal_time_ms: float) -> float:
	if not is_finite(current_time_ms) or not is_finite(spawn_time_ms) or not is_finite(terminal_time_ms):
		return 0.0
	if terminal_time_ms <= spawn_time_ms + _EPSILON:
		return 1.0 if current_time_ms >= terminal_time_ms else 0.0
	return clamp((current_time_ms - spawn_time_ms) / (terminal_time_ms - spawn_time_ms), 0.0, 1.0)


static func linear_position(start_cm: Vector2, terminal_cm: Vector2, progress: float) -> Vector2:
	return _finite_vec2(start_cm).lerp(_finite_vec2(terminal_cm, start_cm), clamp(progress, 0.0, 1.0))


static func arc_position(start_cm: Vector2, terminal_cm: Vector2, progress: float, arc_height_cm: float) -> Vector2:
	# The caller owns the vertical component; this is the ground-plane path.
	return linear_position(start_cm, terminal_cm, progress)


static func position_cm(
	mode: String,
	start_cm: Vector2,
	terminal_cm: Vector2,
	progress: float,
	arc_height_cm: float = 0.0,
	target_cm: Vector2 = Vector2.ZERO,
	target_valid: bool = false,
) -> Vector2:
	var t: float = clamp(progress, 0.0, 1.0)
	var baseline: Vector2 = linear_position(start_cm, terminal_cm, t)
	if mode != HOMING_TARGET_PRESENTATION or not target_valid or t <= 0.0 or t >= 1.0:
		return baseline
	# Bounded, deterministic lateral guidance.  The influence fades to zero
	# before terminal time, so the authoritative endpoint is always exact.
	var target_delta: Vector2 = _finite_vec2(target_cm, baseline) - baseline
	var lateral: Vector2 = Vector2(-(_finite_vec2(terminal_cm, start_cm) - _finite_vec2(start_cm)).y, (_finite_vec2(terminal_cm, start_cm) - _finite_vec2(start_cm)).x)
	if lateral.length_squared() <= _EPSILON:
		return baseline
	lateral = lateral.normalized()
	var bounded_offset: float = clamp(target_delta.dot(lateral), -_MAX_GUIDANCE_CM, _MAX_GUIDANCE_CM)
	var envelope: float = sin(PI * t) * min(1.0, t / 0.18, (1.0 - t) / 0.28)
	return baseline + lateral * bounded_offset * max(0.0, envelope)


static func vertical_offset_cm(mode: String, progress: float, arc_height_cm: float) -> float:
	if mode != ARC_AUTHORITATIVE:
		return 0.0
	var height: float = clamp(_finite_float(arc_height_cm), 0.0, _MAX_ARC_HEIGHT_CM)
	var t: float = clamp(progress, 0.0, 1.0)
	return height * 4.0 * t * (1.0 - t)


static func tangent_cm(
	mode: String,
	start_cm: Vector2,
	terminal_cm: Vector2,
	progress: float,
	arc_height_cm: float = 0.0,
	target_cm: Vector2 = Vector2.ZERO,
	target_valid: bool = false,
) -> Vector2:
	var t0: float = clamp(progress - 0.001, 0.0, 1.0)
	var t1: float = clamp(progress + 0.001, 0.0, 1.0)
	var delta: Vector2 = position_cm(mode, start_cm, terminal_cm, t1, arc_height_cm, target_cm, target_valid) - position_cm(mode, start_cm, terminal_cm, t0, arc_height_cm, target_cm, target_valid)
	if delta.length_squared() <= _EPSILON:
		delta = _finite_vec2(terminal_cm, start_cm) - _finite_vec2(start_cm)
	return delta.normalized() if delta.length_squared() > _EPSILON else Vector2.ZERO


static func _point_known(value: Variant) -> bool:
	if not (value is Dictionary):
		return false
	var point: Dictionary = value
	return point.has("x") and point.has("z") and is_finite(_finite_float(point.get("x", 0.0))) and is_finite(_finite_float(point.get("z", 0.0)))


static func _finite_float(value: Variant) -> float:
	var result: float = float(value)
	return result if is_finite(result) else 0.0


static func _safe_int(value: Variant) -> int:
	return int(value) if str(value).is_valid_int() else int(round(_finite_float(value)))


static func _finite_vec2(value: Vector2, fallback: Vector2 = Vector2.ZERO) -> Vector2:
	var result: Vector2 = value
	if not is_finite(result.x) or not is_finite(result.y):
		return fallback
	return result
