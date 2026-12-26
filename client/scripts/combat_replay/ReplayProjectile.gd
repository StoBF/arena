extends Control

## Full-layer debug projectile renderer.

var projectile_id: String = ""
var source_combatant_id: String = ""
var target_combatant_id: String = ""
var start_time_ms: float = 0.0
var end_time_ms: float = 0.0
var start_view: Vector2 = Vector2.ZERO
var end_view: Vector2 = Vector2.ZERO
var color: Color = Palette.GOLD
var trail_color: Color = Color(1.0, 0.82, 0.18, 0.35)
var _progress: float = 0.0


func _ready() -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	anchors_preset = PRESET_FULL_RECT
	anchor_right = 1.0
	anchor_bottom = 1.0


func configure_from_data(data: Dictionary) -> void:
	projectile_id = str(data.get("projectile_id", ""))
	source_combatant_id = str(data.get("source_combatant_id", ""))
	target_combatant_id = str(data.get("target_combatant_id", ""))
	start_time_ms = float(data.get("start_time_ms", 0.0))
	end_time_ms = max(start_time_ms, float(data.get("end_time_ms", start_time_ms)))
	color = _coerce_color(data.get("color", Palette.GOLD), Palette.GOLD)
	trail_color = _coerce_color(data.get("trail_color", Color(color.r, color.g, color.b, 0.35)), Color(color.r, color.g, color.b, 0.35))
	queue_redraw()


func set_view_path(start_point: Vector2, end_point: Vector2) -> void:
	start_view = start_point
	end_view = end_point
	queue_redraw()


func update_for_time(current_time_ms: float) -> void:
	if current_time_ms < start_time_ms:
		visible = false
		return

	var duration_ms: float = max(1.0, end_time_ms - start_time_ms)
	_progress = clamp((current_time_ms - start_time_ms) / duration_ms, 0.0, 1.0)
	visible = current_time_ms <= end_time_ms
	queue_redraw()


func force_complete() -> void:
	_progress = 1.0
	visible = true
	queue_redraw()


func _draw() -> void:
	if not visible:
		return

	var current_point: Vector2 = start_view.lerp(end_view, _progress)
	var trail_origin: Vector2 = start_view.lerp(current_point, max(0.0, _progress - 0.22))
	draw_line(start_view, end_view, Color(1.0, 1.0, 1.0, 0.05), 1.0)
	draw_line(trail_origin, current_point, trail_color, 4.0)
	draw_circle(current_point, 9.0, Color(color.r, color.g, color.b, 0.22))
	draw_circle(current_point, 5.0, color)

	var font: Font = get_theme_default_font()
	if font != null:
		draw_string(
			font,
			current_point + Vector2(8.0, -10.0),
			projectile_id,
			HORIZONTAL_ALIGNMENT_LEFT,
			-1.0,
			get_theme_default_font_size(),
			Color(color.r, color.g, color.b, 0.95)
		)


func _coerce_color(value: Variant, default_value: Color) -> Color:
	return value if value is Color else default_value
