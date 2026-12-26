extends Node3D

const CombatReplayArena3DScript := preload("res://scripts/combat_replay/CombatReplayArena3D.gd")

var overlay_id: String = ""
var shape: String = "circle"
var start_time_ms: float = 0.0
var end_time_ms: float = 0.0
var origin_cm: Vector2 = Vector2.ZERO
var center_cm: Vector2 = Vector2.ZERO
var target_cm: Vector2 = Vector2.ZERO
var radius_cm: float = 140.0
var length_cm: float = 240.0
var width_cm: float = 60.0
var angle_deg: float = 70.0
var color: Color = Color(0.20, 0.80, 1.0, 0.42)

var _mesh_instance: MeshInstance3D
var _mesh: ImmediateMesh
var _material: StandardMaterial3D
var _arena_controller: Node


func _ready() -> void:
	_build_visuals()
	_rebuild_mesh()


func configure_from_data(data: Dictionary) -> void:
	overlay_id = str(data.get("overlay_id", overlay_id))
	shape = str(data.get("shape", shape)).to_lower()
	start_time_ms = float(data.get("start_time_ms", start_time_ms))
	end_time_ms = max(start_time_ms, float(data.get("end_time_ms", end_time_ms)))
	origin_cm = _coerce_vector2(data.get("origin_cm", origin_cm), origin_cm)
	center_cm = _coerce_vector2(data.get("center_cm", center_cm), center_cm)
	target_cm = _coerce_vector2(data.get("target_cm", target_cm), target_cm)
	radius_cm = _coerce_float(data.get("radius_cm", radius_cm), radius_cm)
	length_cm = _coerce_float(data.get("length_cm", length_cm), length_cm)
	width_cm = _coerce_float(data.get("width_cm", width_cm), width_cm)
	angle_deg = _coerce_float(data.get("angle_deg", angle_deg), angle_deg)
	color = _coerce_color(data.get("color", color), color)
	_build_visuals()
	_rebuild_mesh()


func set_arena_controller(arena_controller: Node) -> void:
	_arena_controller = arena_controller
	_rebuild_mesh()


func update_for_time(current_time_ms: float) -> void:
	if current_time_ms < start_time_ms:
		visible = false
		return
	if current_time_ms > end_time_ms:
		queue_free()
		return
	visible = true
	var duration_ms: float = max(1.0, end_time_ms - start_time_ms)
	var progress: float = clamp((current_time_ms - start_time_ms) / duration_ms, 0.0, 1.0)
	if _material != null:
		_material.albedo_color = Color(color.r, color.g, color.b, color.a * (1.0 - progress))
	scale = Vector3.ONE * (1.0 + progress * 0.08)


func _build_visuals() -> void:
	if _mesh_instance != null:
		return
	_mesh = ImmediateMesh.new()
	_material = StandardMaterial3D.new()
	_material.albedo_color = color
	_material.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	_material.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	_material.no_depth_test = true
	_mesh_instance = MeshInstance3D.new()
	_mesh_instance.name = "AoeMesh"
	_mesh_instance.mesh = _mesh
	_mesh_instance.material_override = _material
	add_child(_mesh_instance)


func _rebuild_mesh() -> void:
	if _mesh == null:
		return
	position = Vector3.ZERO
	_mesh.clear_surfaces()
	match shape:
		"line":
			_build_line_mesh()
		"cone":
			_build_cone_mesh()
		_:
			_build_circle_mesh()


func _build_circle_mesh() -> void:
	var center: Vector3 = _server_vector2_cm_to_world_position(center_cm) + Vector3(0.0, 0.045, 0.0)
	var radius_m: float = max(0.1, radius_cm / 100.0)
	var segments: int = 48
	_mesh.surface_begin(Mesh.PRIMITIVE_TRIANGLES)
	for index: int in range(segments):
		var angle_a: float = TAU * float(index) / float(segments)
		var angle_b: float = TAU * float(index + 1) / float(segments)
		_mesh.surface_add_vertex(center)
		_mesh.surface_add_vertex(center + Vector3(cos(angle_a) * radius_m, 0.0, sin(angle_a) * radius_m))
		_mesh.surface_add_vertex(center + Vector3(cos(angle_b) * radius_m, 0.0, sin(angle_b) * radius_m))
	_mesh.surface_end()


func _build_line_mesh() -> void:
	var origin: Vector3 = _server_vector2_cm_to_world_position(origin_cm) + Vector3(0.0, 0.055, 0.0)
	var target: Vector3 = _server_vector2_cm_to_world_position(target_cm) + Vector3(0.0, 0.055, 0.0)
	var direction: Vector3 = target - origin
	if direction.length_squared() <= 0.001:
		direction = Vector3.RIGHT
	else:
		direction = direction.normalized()
	var length_m: float = max(0.2, length_cm / 100.0)
	var width_m: float = max(0.08, width_cm / 100.0)
	var center: Vector3 = origin + direction * (length_m * 0.5)
	var perpendicular: Vector3 = Vector3(-direction.z, 0.0, direction.x).normalized() * (width_m * 0.5)
	var forward: Vector3 = direction * (length_m * 0.5)
	var a: Vector3 = center - forward - perpendicular
	var b: Vector3 = center - forward + perpendicular
	var c: Vector3 = center + forward + perpendicular
	var d: Vector3 = center + forward - perpendicular
	_mesh.surface_begin(Mesh.PRIMITIVE_TRIANGLES)
	_mesh.surface_add_vertex(a)
	_mesh.surface_add_vertex(b)
	_mesh.surface_add_vertex(c)
	_mesh.surface_add_vertex(a)
	_mesh.surface_add_vertex(c)
	_mesh.surface_add_vertex(d)
	_mesh.surface_end()


func _build_cone_mesh() -> void:
	var origin: Vector3 = _server_vector2_cm_to_world_position(origin_cm) + Vector3(0.0, 0.065, 0.0)
	var target: Vector3 = _server_vector2_cm_to_world_position(target_cm) + Vector3(0.0, 0.065, 0.0)
	var direction: Vector3 = target - origin
	if direction.length_squared() <= 0.001:
		direction = Vector3.RIGHT
	else:
		direction = direction.normalized()
	var base_angle: float = atan2(direction.z, direction.x)
	var half_angle: float = deg_to_rad(angle_deg) * 0.5
	var length_m: float = max(0.2, length_cm / 100.0)
	var segments: int = 24
	_mesh.surface_begin(Mesh.PRIMITIVE_TRIANGLES)
	for index: int in range(segments):
		var t_a: float = float(index) / float(segments)
		var t_b: float = float(index + 1) / float(segments)
		var angle_a: float = base_angle - half_angle + (half_angle * 2.0 * t_a)
		var angle_b: float = base_angle - half_angle + (half_angle * 2.0 * t_b)
		_mesh.surface_add_vertex(origin)
		_mesh.surface_add_vertex(origin + Vector3(cos(angle_a) * length_m, 0.0, sin(angle_a) * length_m))
		_mesh.surface_add_vertex(origin + Vector3(cos(angle_b) * length_m, 0.0, sin(angle_b) * length_m))
	_mesh.surface_end()


func _coerce_float(value: Variant, default_value: float) -> float:
	if value is float:
		return float(value)
	if value is int:
		return float(value)
	var text: String = str(value).strip_edges()
	return float(text) if text.is_valid_float() else default_value


func _coerce_vector2(value: Variant, default_value: Vector2) -> Vector2:
	return value if value is Vector2 else default_value


func _coerce_color(value: Variant, default_value: Color) -> Color:
	return value if value is Color else default_value


func _server_vector2_cm_to_world_position(pos_cm: Vector2) -> Vector3:
	if _arena_controller != null and _arena_controller.has_method("server_cm_to_world_position"):
		var result: Variant = _arena_controller.call("server_cm_to_world_position", {"x": pos_cm.x, "z": pos_cm.y})
		if result is Vector3:
			return result
	return CombatReplayArena3DScript.server_vector2_cm_to_godot_position(pos_cm)
