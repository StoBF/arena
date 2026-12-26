extends Control

signal debug_message(message: String)

const CombatAoeOverlayScript := preload("res://scripts/combat_replay/CombatAoeOverlay.gd")
const CombatAoeOverlay3DScript := preload("res://scripts/combat_replay/CombatAoeOverlay3D.gd")

const _DEFAULT_CIRCLE_RADIUS_CM := 140.0
const _DEFAULT_LINE_LENGTH_CM := 240.0
const _DEFAULT_LINE_WIDTH_CM := 60.0
const _DEFAULT_CONE_LENGTH_CM := 220.0
const _DEFAULT_CONE_ANGLE_DEG := 70.0

var _arena_surface: Control
var _arena_3d: Node
var _arena_controller: Node
var _aoe_root_3d: Node3D
var _world_bounds_cm: Dictionary = {}
var _current_time_ms: float = 0.0
var _overlays_by_id: Dictionary = {}
var _overlays_3d_by_id: Dictionary = {}
var _warning_keys: Dictionary = {}


func _ready() -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	anchors_preset = PRESET_FULL_RECT
	anchor_right = 1.0
	anchor_bottom = 1.0


func configure(arena_surface: Control, arena_3d: Node = null) -> void:
	_arena_surface = arena_surface
	_arena_3d = arena_3d
	_arena_controller = arena_3d
	_aoe_root_3d = _resolve_aoe_root()


func set_world_bounds(bounds: Dictionary) -> void:
	_world_bounds_cm = bounds.duplicate(true)
	refresh_layouts()


func reset() -> void:
	for child in get_children():
		child.queue_free()
	_overlays_by_id.clear()
	for overlay_id: Variant in _overlays_3d_by_id.keys():
		var raw_overlay_3d: Variant = _overlays_3d_by_id.get(overlay_id)
		if raw_overlay_3d != null and is_instance_valid(raw_overlay_3d):
			var overlay_3d: Node = raw_overlay_3d as Node
			if overlay_3d != null:
				overlay_3d.queue_free()
	_overlays_3d_by_id.clear()


func set_replay_time(current_time_ms: float) -> void:
	_current_time_ms = current_time_ms
	var overlay_ids: Array = _overlays_by_id.keys()
	for overlay_id: Variant in overlay_ids:
		var overlay: CombatAoeOverlayScript = _tracked_overlay(overlay_id)
		if overlay == null:
			continue
		if _is_overlay_expired(overlay, _current_time_ms):
			_remove_overlay(overlay_id)
			continue
		overlay.update_for_time(_current_time_ms)
	var overlay_3d_ids: Array = _overlays_3d_by_id.keys()
	for overlay_id: Variant in overlay_3d_ids:
		var overlay_3d: CombatAoeOverlay3DScript = _tracked_overlay_3d(overlay_id)
		if overlay_3d == null:
			continue
		if _is_overlay_3d_expired(overlay_3d, _current_time_ms):
			_remove_overlay_3d(overlay_id)
			continue
		overlay_3d.update_for_time(_current_time_ms)


func refresh_layouts() -> void:
	var overlay_ids: Array = _overlays_by_id.keys()
	for overlay_id: Variant in overlay_ids:
		var overlay: CombatAoeOverlayScript = _tracked_overlay(overlay_id)
		if overlay == null:
			continue
		var overlay_data: Dictionary = overlay.get_meta("aoe_data", {})
		if overlay_data.is_empty():
			continue
		overlay.configure_from_data(_overlay_screen_data(overlay_data))
		if _is_overlay_expired(overlay, _current_time_ms):
			_remove_overlay(overlay_id)
			continue
		overlay.update_for_time(_current_time_ms)


func show_overlay(event: Dictionary, overlay_context: Dictionary) -> bool:
	var payload: Dictionary = event.get("payload", {})
	var shape: String = str(payload.get("aoe_shape", overlay_context.get("shape", ""))).to_lower()
	if shape not in ["circle", "line", "cone"]:
		return false

	var overlay_id: String = _overlay_id(event, payload)
	var origin_cm: Vector2 = _coerce_vector2(overlay_context.get("origin_cm", Vector2.ZERO), Vector2.ZERO)
	var center_cm: Vector2 = _coerce_vector2(overlay_context.get("center_cm", origin_cm), origin_cm)
	var target_cm: Vector2 = _coerce_vector2(overlay_context.get("target_cm", center_cm), center_cm)
	var overlay_color: Color = _coerce_color(overlay_context.get("color", _shape_color(shape)), _shape_color(shape))
	var overlay_data: Dictionary = {
		"overlay_id": overlay_id,
		"shape": shape,
		"label": _label_for_overlay(event, payload, shape),
		"start_time_ms": float(event.get("time_ms", 0.0)),
		"end_time_ms": float(event.get("time_ms", 0.0)) + 520.0,
		"origin_cm": origin_cm,
		"center_cm": center_cm,
		"target_cm": target_cm,
		"radius_cm": _coerce_float(payload.get("aoe_radius_cm", overlay_context.get("aoe_radius_cm", _DEFAULT_CIRCLE_RADIUS_CM))),
		"length_cm": _coerce_float(payload.get("aoe_length_cm", overlay_context.get("aoe_length_cm", _DEFAULT_LINE_LENGTH_CM))),
		"width_cm": _coerce_float(payload.get("aoe_width_cm", payload.get("aoe_radius_cm", overlay_context.get("aoe_width_cm", _DEFAULT_LINE_WIDTH_CM)))),
		"angle_deg": _coerce_float(payload.get("aoe_angle_deg", overlay_context.get("aoe_angle_deg", _DEFAULT_CONE_ANGLE_DEG))),
		"color": overlay_color,
	}

	var overlay: CombatAoeOverlayScript = null
	if _overlays_by_id.has(overlay_id):
		overlay = _tracked_overlay(overlay_id)
	if overlay == null:
		overlay = CombatAoeOverlayScript.new()
		overlay.name = "CombatAoeOverlay_%s" % overlay_id.replace(":", "_")
		add_child(overlay)
		_overlays_by_id[overlay_id] = overlay

	overlay.set_meta("aoe_data", overlay_data)
	overlay.configure_from_data(_overlay_screen_data(overlay_data))
	if _is_overlay_expired(overlay, _current_time_ms):
		_remove_overlay(overlay_id)
	else:
		overlay.update_for_time(_current_time_ms)
	_show_overlay_3d(overlay_data)
	return true


func _overlay_screen_data(overlay_data: Dictionary) -> Dictionary:
	var origin_cm: Vector2 = _coerce_vector2(overlay_data.get("origin_cm", Vector2.ZERO), Vector2.ZERO)
	var center_cm: Vector2 = _coerce_vector2(overlay_data.get("center_cm", origin_cm), origin_cm)
	var target_cm: Vector2 = _coerce_vector2(overlay_data.get("target_cm", center_cm), center_cm)
	var overlay_color: Color = _coerce_color(overlay_data.get("color", Palette.CYAN), Palette.CYAN)
	return {
		"overlay_id": overlay_data.get("overlay_id", ""),
		"shape": overlay_data.get("shape", "circle"),
		"label": overlay_data.get("label", ""),
		"start_time_ms": overlay_data.get("start_time_ms", 0.0),
		"end_time_ms": overlay_data.get("end_time_ms", 0.0),
		"origin_view": _to_view_position(origin_cm),
		"center_view": _to_view_position(center_cm),
		"target_view": _to_view_position(target_cm),
		"radius_px": _cm_to_pixels(float(overlay_data.get("radius_cm", _DEFAULT_CIRCLE_RADIUS_CM))),
		"length_px": _cm_to_pixels(float(overlay_data.get("length_cm", _DEFAULT_LINE_LENGTH_CM))),
		"width_px": _cm_to_pixels(float(overlay_data.get("width_cm", _DEFAULT_LINE_WIDTH_CM))),
		"angle_deg": float(overlay_data.get("angle_deg", _DEFAULT_CONE_ANGLE_DEG)),
		"color": overlay_color,
	}


func _show_overlay_3d(overlay_data: Dictionary) -> void:
	var aoe_root: Node3D = _resolve_aoe_root()
	if aoe_root == null:
		_warn_once("missing_aoe_root", "[CombatAoeLayer] AoeRoot missing; skipping 3D AoE overlay.")
		return
	if not aoe_root.is_inside_tree():
		_warn_once("aoe_root_not_inside_tree", "[CombatAoeLayer] AoeRoot is not inside the scene tree; skipping 3D AoE overlay.")
		return
	var overlay_id: String = str(overlay_data.get("overlay_id", ""))
	if overlay_id == "":
		return
	var overlay: CombatAoeOverlay3DScript = null
	if _overlays_3d_by_id.has(overlay_id):
		overlay = _tracked_overlay_3d(overlay_id)
	if overlay == null:
		overlay = CombatAoeOverlay3DScript.new()
		overlay.name = "CombatAoeOverlay3D_%s" % overlay_id.replace(":", "_")
		aoe_root.add_child(overlay)
		if overlay.has_method("set_arena_controller"):
			overlay.call("set_arena_controller", _arena_controller)
		_overlays_3d_by_id[overlay_id] = overlay
	overlay.configure_from_data(overlay_data)
	if _is_overlay_3d_expired(overlay, _current_time_ms):
		_remove_overlay_3d(overlay_id)
		return
	overlay.update_for_time(_current_time_ms)


func _tracked_overlay(overlay_id: Variant) -> CombatAoeOverlayScript:
	var raw_overlay: Variant = _overlays_by_id.get(overlay_id)
	if raw_overlay == null:
		return null
	if not is_instance_valid(raw_overlay):
		_overlays_by_id.erase(overlay_id)
		return null
	var overlay: CombatAoeOverlayScript = raw_overlay as CombatAoeOverlayScript
	if overlay == null:
		_overlays_by_id.erase(overlay_id)
	return overlay


func _tracked_overlay_3d(overlay_id: Variant) -> CombatAoeOverlay3DScript:
	var raw_overlay: Variant = _overlays_3d_by_id.get(overlay_id)
	if raw_overlay == null:
		return null
	if not is_instance_valid(raw_overlay):
		_overlays_3d_by_id.erase(overlay_id)
		return null
	var overlay: CombatAoeOverlay3DScript = raw_overlay as CombatAoeOverlay3DScript
	if overlay == null:
		_overlays_3d_by_id.erase(overlay_id)
	return overlay


func _is_overlay_expired(overlay: CombatAoeOverlayScript, current_time_ms: float) -> bool:
	return current_time_ms > overlay.end_time_ms


func _is_overlay_3d_expired(overlay: CombatAoeOverlay3DScript, current_time_ms: float) -> bool:
	return current_time_ms > overlay.end_time_ms


func _remove_overlay(overlay_id: Variant) -> void:
	var overlay: CombatAoeOverlayScript = _tracked_overlay(overlay_id)
	if overlay != null:
		overlay.queue_free()
	_overlays_by_id.erase(overlay_id)


func _remove_overlay_3d(overlay_id: Variant) -> void:
	var overlay: CombatAoeOverlay3DScript = _tracked_overlay_3d(overlay_id)
	if overlay != null:
		overlay.queue_free()
	_overlays_3d_by_id.erase(overlay_id)


func _overlay_id(event: Dictionary, payload: Dictionary) -> String:
	if payload.has("projectile_id"):
		return "aoe:%s:%s" % [str(payload.get("projectile_id", "")), str(payload.get("aoe_shape", ""))]
	var source_skill: String = str(payload.get("source_skill_id", payload.get("skill_id", "")))
	return "aoe:%s:%s:%s:%s" % [
		str(event.get("tick", 0)),
		str(event.get("actor_combatant_id", "system")),
		source_skill,
		str(payload.get("aoe_shape", "")),
	]


func _label_for_overlay(event: Dictionary, payload: Dictionary, shape: String) -> String:
	var source_skill_code: String = str(payload.get("source_skill_code", payload.get("skill_code", shape)))
	return "%s %s" % [shape.to_upper(), source_skill_code]


func _shape_color(shape: String) -> Color:
	match shape:
		"line":
			return Palette.GOLD
		"cone":
			return Palette.RED
		_:
			return Palette.CYAN


func _to_view_position(world_point_cm: Vector2) -> Vector2:
	var bounds: Dictionary = _world_bounds_cm if not _world_bounds_cm.is_empty() else {
		"min_x_cm": 0,
		"max_x_cm": 1000,
		"min_z_cm": 0,
		"max_z_cm": 600,
	}
	var size_ref: Vector2 = size if size != Vector2.ZERO else (_arena_surface.size if _arena_surface != null else Vector2(1000.0, 600.0))
	var usable_size: Vector2 = size_ref - Vector2(96.0, 96.0)
	usable_size.x = max(1.0, usable_size.x)
	usable_size.y = max(1.0, usable_size.y)
	var width_cm: float = max(1.0, float(_coerce_int(bounds.get("max_x_cm", 1000)) - _coerce_int(bounds.get("min_x_cm", 0))))
	var height_cm: float = max(1.0, float(_coerce_int(bounds.get("max_z_cm", 600)) - _coerce_int(bounds.get("min_z_cm", 0))))
	var norm_x: float = (world_point_cm.x - float(_coerce_int(bounds.get("min_x_cm", 0)))) / width_cm
	var norm_z: float = (world_point_cm.y - float(_coerce_int(bounds.get("min_z_cm", 0)))) / height_cm
	return Vector2(48.0 + (norm_x * usable_size.x), 48.0 + (norm_z * usable_size.y))


func _cm_to_pixels(value_cm: float) -> float:
	var bounds: Dictionary = _world_bounds_cm if not _world_bounds_cm.is_empty() else {
		"min_x_cm": 0,
		"max_x_cm": 1000,
		"min_z_cm": 0,
		"max_z_cm": 600,
	}
	var size_ref: Vector2 = size if size != Vector2.ZERO else (_arena_surface.size if _arena_surface != null else Vector2(1000.0, 600.0))
	var width_cm: float = max(1.0, float(_coerce_int(bounds.get("max_x_cm", 1000)) - _coerce_int(bounds.get("min_x_cm", 0))))
	var height_cm: float = max(1.0, float(_coerce_int(bounds.get("max_z_cm", 600)) - _coerce_int(bounds.get("min_z_cm", 0))))
	var px_per_cm_x: float = max(0.001, max(1.0, size_ref.x - 96.0) / width_cm)
	var px_per_cm_z: float = max(0.001, max(1.0, size_ref.y - 96.0) / height_cm)
	return max(6.0, value_cm * ((px_per_cm_x + px_per_cm_z) * 0.5))


func _coerce_int(value: Variant) -> int:
	if value is int:
		return int(value)
	if value is float:
		return int(round(float(value)))
	var text: String = str(value).strip_edges()
	return int(text) if text.is_valid_int() else 0


func _coerce_float(value: Variant) -> float:
	if value is float:
		return float(value)
	if value is int:
		return float(value)
	var text: String = str(value).strip_edges()
	return float(text) if text.is_valid_float() else 0.0


func _coerce_vector2(value: Variant, default_value: Vector2) -> Vector2:
	return value if value is Vector2 else default_value


func _coerce_color(value: Variant, default_value: Color) -> Color:
	return value if value is Color else default_value


func _resolve_aoe_root() -> Node3D:
	if _aoe_root_3d != null and is_instance_valid(_aoe_root_3d) and not _aoe_root_3d.is_queued_for_deletion():
		return _aoe_root_3d
	if _arena_3d != null and _arena_3d.has_method("get_aoe_root"):
		_aoe_root_3d = _arena_3d.call("get_aoe_root") as Node3D
	return _aoe_root_3d


func _warn_once(key: String, message: String) -> void:
	if _warning_keys.has(key):
		return
	_warning_keys[key] = true
	push_warning(message)
	debug_message.emit(message)
