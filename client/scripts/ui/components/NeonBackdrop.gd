extends Control
## Static command-grid artwork; redraws only when the window changes size.
func _ready() -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	resized.connect(queue_redraw)

func _draw() -> void:
	draw_rect(Rect2(Vector2.ZERO, size), Color("050b14"))
	var horizon := size.y * 0.54
	var center := Vector2(size.x * 0.52, horizon)
	for index in range(-9, 10):
		draw_line(center + Vector2(index * 22, 0), Vector2(size.x * 0.5 + index * 170, size.y), Color(0.10, 0.72, 0.86, 0.075), 1.0)
	for fraction in [0.10, 0.22, 0.38, 0.60, 0.84, 1.0]:
		var y := horizon + (size.y - horizon) * float(fraction)
		draw_line(Vector2(0, y), Vector2(size.x, y), Color(0.10, 0.72, 0.86, 0.06), 1.0)
	draw_line(Vector2(12, 6), Vector2(size.x * 0.32, 6), Color(0.20, 0.90, 1.0, 0.4), 2.0)
	draw_line(Vector2(size.x * 0.80, size.y - 5), Vector2(size.x - 12, size.y - 5), Color(1.0, 0.55, 0.18, 0.35), 2.0)
