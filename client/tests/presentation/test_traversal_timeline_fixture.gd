extends SceneTree

const Timeline = preload("res://scripts/combat_replay/ReplayTraversalTimeline.gd")

func _initialize() -> void:
	var segments := [
		{"from": Vector2(0, 0), "to": Vector2(100, 0), "traversal_id": "t1", "arc_progress_from": 0, "arc_progress_to": 1, "arc_progress_denominator": 8},
		{"from": Vector2(100, 0), "to": Vector2(100, 100), "traversal_id": "t1", "arc_progress_from": 1, "arc_progress_to": 1, "arc_progress_denominator": 8},
	]
	var first: Dictionary = Timeline.height_at(segments, 1025.0, 1000.0, 100.0, 80.0)
	var boundary: Dictionary = Timeline.height_at(segments, 1050.0, 1000.0, 100.0, 80.0)
	var forced: Dictionary = Timeline.height_at(segments, 1075.0, 1000.0, 100.0, 80.0)
	var bad: Array = segments.duplicate(true)
	bad[1].arc_progress_from = 2
	var ok: bool = first.get("ok", false) and boundary.get("ok", false) and forced.get("ok", false)
	ok = ok and absf(float(first.get("progress", -1.0)) - 0.0625) < 0.00001
	ok = ok and absf(float(boundary.get("height_cm", -1.0)) - 35.0) < 0.00001
	ok = ok and absf(float(forced.get("height_cm", -1.0)) - 35.0) < 0.00001
	ok = ok and not Timeline.height_at(bad, 1075.0, 1000.0, 100.0, 80.0).get("ok", false)
	print("[TraversalTimelineFixture] passed=", ok, " scope=experimental-segment-math-only")
	quit(0 if ok else 1)
