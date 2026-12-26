extends Control

## Full-layer debug projectile renderer.

const VisualPolicyScript := preload("res://scripts/combat_replay/ReplayProjectileVisualPolicy.gd")

var projectile_id: String = ""
var source_combatant_id: String = ""
var target_combatant_id: String = ""
var start_time_ms: float = 0.0
var end_time_ms: float = 0.0
var start_view: Vector2 = Vector2.ZERO
var end_view: Vector2 = Vector2.ZERO
var color: Color = Palette.GOLD
var trail_color: Color = Color(1.0, 0.82, 0.18, 0.35)
var visual_mode: String = VisualPolicyScript.LINEAR_AUTHORITATIVE
var arc_height_cm: float = 0.0
var target_position_provider: Callable
var _target_cm: Vector2 = Vector2.ZERO
var _target_valid: bool = false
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
	visual_mode = str(data.get("visual_mode", VisualPolicyScript.LINEAR_AUTHORITATIVE))
	arc_height_cm = max(0.0, float(data.get("arc_height_cm", 0.0)))
	queue_redraw()


func set_target_position_provider(provider: Callable) -> void:
	target_position_provider = provider


func get_visual_mode() -> String:
	return visual_mode


func get_progress() -> float:
	return _progress


func get_current_world_cm() -> Vector2:
	return VisualPolicyScript.position_cm(visual_mode, _world_from_view(start_view), _world_from_view(end_view), _progress, arc_height_cm, _target_cm, _target_valid)


func set_view_path(start_point: Vector2, end_point: Vector2) -> void:
	start_view = start_point
	end_view = end_point
	queue_redraw()


func set_terminal_time(time_ms: float) -> void:
	end_time_ms = max(start_time_ms, float(time_ms))


func update_for_time(current_time_ms: float) -> void:
	if current_time_ms < start_time_ms:
		visible = false
		return

	var duration_ms: float = max(1.0, end_time_ms - start_time_ms)
	_progress = VisualPolicyScript.normalized_progress(current_time_ms, start_time_ms, end_time_ms) if duration_ms > 0.0 else 1.0
	_sample_target(current_time_ms)
	visible = current_time_ms <= end_time_ms
	queue_redraw()


func force_complete() -> void:
	_progress = 1.0
	_sample_target(end_time_ms)
	visible = true
	queue_redraw()


func _draw() -> void:
	if not visible:
		return

	var current_point: Vector2 = _presentation_point(_progress)
	var trail_origin: Vector2 = _presentation_point(max(0.0, _progress - 0.22))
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


func _sample_target(current_time_ms: float) -> void:
	_target_valid = false
	if not target_position_provider.is_valid():
		return
	var candidate: Variant = target_position_provider.call(target_combatant_id, current_time_ms)
	if candidate is Vector2 and is_finite(candidate.x) and is_finite(candidate.y):
		_target_cm = candidate
		_target_valid = true


func _presentation_point(progress: float) -> Vector2:
	var point_cm: Vector2 = VisualPolicyScript.position_cm(visual_mode, _world_from_view(start_view), _world_from_view(end_view), progress, arc_height_cm, _target_cm, _target_valid)
	return _view_from_world(point_cm)


func _world_from_view(point: Vector2) -> Vector2:
	# The 2D layer uses view endpoints.  Homing guidance is only enabled for
	# the 3D node; this conversion intentionally preserves the authoritative
	# endpoint interpolation for the debug layer.
	return point


func _view_from_world(point: Vector2) -> Vector2:
	return point
