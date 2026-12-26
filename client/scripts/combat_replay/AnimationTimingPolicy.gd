extends RefCounted
## Presentation-only speed limits. Server deadlines always win over clip length.
const MIN_SPEED := 0.75
const MAX_SPEED := 2.0

static func timing(clip_ms: float, window_ms: float) -> Dictionary:
	var speed: float = clampf(clip_ms / window_ms, MIN_SPEED, MAX_SPEED) if window_ms > 0.0 else 1.0
	var played_ms: float = clip_ms / speed
	return {"speed": speed, "hold_ms": maxf(0.0, window_ms - played_ms),
		"trim_at_deadline": window_ms > 0.0 and played_ms > window_ms}
