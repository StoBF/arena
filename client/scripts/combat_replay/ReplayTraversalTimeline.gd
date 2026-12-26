extends RefCounted

# Experimental presentation math only. Callers must already have established
# replay capability and server event identity; this class cannot move actors.
static func height_at(segments: Array, time_ms: float, start_ms: float, duration_ms: float, height_cm: float) -> Dictionary:
	if segments.is_empty() or not is_finite(height_cm) or height_cm <= 0.0 or not is_finite(duration_ms) or duration_ms <= 0.0:
		return {"ok": false}
	var total_distance := 0.0
	var previous_to := Vector2.INF
	var previous_progress := -1
	var denominator := -1
	var traversal_id := ""
	for segment: Variant in segments:
		if not segment is Dictionary or not segment.get("from") is Vector2 or not segment.get("to") is Vector2:
			return {"ok": false}
		var from: Vector2 = segment.from
		var to: Vector2 = segment.to
		var progress_from: Variant = segment.get("arc_progress_from")
		var progress_to: Variant = segment.get("arc_progress_to")
		var progress_denominator: Variant = segment.get("arc_progress_denominator")
		if not progress_from is int or not progress_to is int or not progress_denominator is int:
			return {"ok": false}
		var id := str(segment.get("traversal_id", ""))
		if id == "" or int(progress_denominator) <= 0 or int(progress_from) < 0 or int(progress_to) < int(progress_from) or int(progress_to) > int(progress_denominator):
			return {"ok": false}
		if previous_to != Vector2.INF and (from != previous_to or int(progress_from) != previous_progress or int(progress_denominator) != denominator or id != traversal_id):
			return {"ok": false}
		previous_to = to
		previous_progress = int(progress_to)
		denominator = int(progress_denominator)
		traversal_id = id
		total_distance += from.distance_to(to)
	if total_distance <= 0.0:
		return {"ok": false}
	var cursor := start_ms
	var final_ms := start_ms + maxf(50.0, duration_ms)
	for segment: Dictionary in segments:
		var length: float = (segment.from as Vector2).distance_to(segment.to)
		var next_ms := minf(final_ms, cursor + maxf(1.0, maxf(50.0, duration_ms) * length / maxf(1.0, total_distance)))
		if time_ms <= next_ms or segment == segments.back():
			var local: float = clampf((time_ms - cursor) / maxf(1.0, next_ms - cursor), 0.0, 1.0)
			var progress: float = lerpf(float(segment.arc_progress_from), float(segment.arc_progress_to), local) / float(segment.arc_progress_denominator)
			return {"ok": true, "height_cm": 4.0 * height_cm * progress * (1.0 - progress), "progress": progress}
		cursor = next_ms
	return {"ok": false}
