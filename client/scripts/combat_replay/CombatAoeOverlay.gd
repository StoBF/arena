extends Control

## Full-layer debug AoE renderer.

var overlay_id: String = ""
var shape: String = "circle"
var label: String = ""
var start_time_ms: float = 0.0
var end_time_ms: float = 0.0
var origin_view: Vector2 = Vector2.ZERO
var center_view: Vector2 = Vector2.ZERO
var target_view: Vector2 = Vector2.ZERO
var radius_px: float = 48.0
var length_px: float = 120.0
var width_px: float = 32.0
var angle_deg: float = 70.0
var color: Color = Palette.CYAN
var _alpha: float = 1.0


func _ready() -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	anchors_preset = PRESET_FULL_RECT
	anchor_right = 1.0
	anchor_bottom = 1.0


func configure_from_data(data: Dictionary) -> void:
	overlay_id = str(data.get("overlay_id", ""))
	shape = str(data.get("shape", "circle")).to_lower()
	label = str(data.get("label", shape))
	start_time_ms = float(data.get("start_time_ms", 0.0))
	end_time_ms = max(start_time_ms, float(data.get("end_time_ms", start_time_ms)))
	origin_view = _coerce_vector2(data.get("origin_view", Vector2.ZERO), Vector2.ZERO)
	center_view = _coerce_vector2(data.get("center_view", origin_view), origin_view)
	target_view = _coerce_vector2(data.get("target_view", center_view), center_view)
	radius_px = max(16.0, float(data.get("radius_px", radius_px)))
	length_px = max(24.0, float(data.get("length_px", length_px)))
	width_px = max(6.0, float(data.get("width_px", width_px)))
	angle_deg = max(10.0, float(data.get("angle_deg", angle_deg)))
	color = _coerce_color(data.get("color", Palette.CYAN), Palette.CYAN)
	queue_redraw()


func update_for_time(current_time_ms: float) -> void:
	if current_time_ms < start_time_ms or current_time_ms > end_time_ms:
		visible = false
		return
	var duration_ms: float = max(1.0, end_time_ms - start_time_ms)
	var progress: float = clamp((current_time_ms - start_time_ms) / duration_ms, 0.0, 1.0)
	_alpha = lerp(0.85, 0.08, progress)
	visible = true
	queue_redraw()


func _draw() -> void:
	if not visible:
		return

	match shape:
		"line":
			_draw_line_overlay()
		"cone":
			_draw_cone_overlay()
		_:
			_draw_circle_overlay()

	var font: Font = get_theme_default_font()
	if font != null:
		draw_string(
			font,
			center_view + Vector2(12.0, -12.0),
			label,
			HORIZONTAL_ALIGNMENT_LEFT,
			-1.0,
			get_theme_default_font_size(),
			Color(color.r, color.g, color.b, clamp(_alpha + 0.1, 0.0, 1.0))
		)


func _draw_circle_overlay() -> void:
	var fill: Color = Color(color.r, color.g, color.b, _alpha * 0.16)
	draw_circle(center_view, radius_px, fill)
	draw_arc(center_view, radius_px, 0.0, TAU, 40, Color(color.r, color.g, color.b, _alpha), 2.0)


func _draw_line_overlay() -> void:
	var direction: Vector2 = (target_view - origin_view).normalized()
	if direction == Vector2.ZERO:
		direction = Vector2.RIGHT
	var end_point: Vector2 = origin_view + (direction * length_px)
	var normal: Vector2 = Vector2(-direction.y, direction.x) * (width_px * 0.5)
	var points: PackedVector2Array = PackedVector2Array(
		[
			origin_view - normal,
			origin_view + normal,
			end_point + normal,
			end_point - normal,
		]
	)
	var fill_color: Color = Color(color.r, color.g, color.b, _alpha * 0.14)
	draw_polygon(points, PackedColorArray([fill_color, fill_color, fill_color, fill_color]))
	var closed_points: PackedVector2Array = PackedVector2Array(points)
	closed_points.append(points[0])
	draw_polyline(closed_points, Color(color.r, color.g, color.b, _alpha), 2.0)


func _draw_cone_overlay() -> void:
	var direction: Vector2 = (target_view - origin_view).normalized()
	if direction == Vector2.ZERO:
		direction = Vector2.RIGHT
	var forward_angle: float = direction.angle()
	var half_angle: float = deg_to_rad(angle_deg * 0.5)
	var points: PackedVector2Array = PackedVector2Array([origin_view])
	var samples: int = 18
	for sample_idx in range(samples + 1):
		var sample_angle: float = (forward_angle - half_angle) + ((float(sample_idx) / float(samples)) * half_angle * 2.0)
		points.append(origin_view + Vector2.RIGHT.rotated(sample_angle) * length_px)
	var fill_color: Color = Color(color.r, color.g, color.b, _alpha * 0.14)
	var fill_colors: PackedColorArray = PackedColorArray()
	for _point in points:
		fill_colors.append(fill_color)
	draw_polygon(points, fill_colors)
	draw_polyline(points, Color(color.r, color.g, color.b, _alpha), 2.0)
	draw_line(origin_view, points[1], Color(color.r, color.g, color.b, _alpha), 2.0)
	draw_line(origin_view, points[points.size() - 1], Color(color.r, color.g, color.b, _alpha), 2.0)


func _coerce_vector2(value: Variant, default_value: Vector2) -> Vector2:
	return value if value is Vector2 else default_value


func _coerce_color(value: Variant, default_value: Color) -> Color:
	return value if value is Color else default_value
