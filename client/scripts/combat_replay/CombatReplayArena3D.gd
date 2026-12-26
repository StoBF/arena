extends Node3D

@export var camera_distance: float = 11.0
@export var camera_height: float = 8.0
@export var camera_angle: float = 45.0

var _world_bounds_cm: Dictionary = {}
var _floor_mesh: MeshInstance3D
var _boundary_root: Node3D
var _combatant_root: Node3D
var _projectile_root: Node3D
var _aoe_root: Node3D
var _debug_root: Node3D
var _camera: Camera3D
var _sun: DirectionalLight3D


static func server_cm_to_godot_position(pos: Dictionary) -> Vector3:
	var x_cm: float = _static_float(pos.get("x", pos.get("x_cm", pos.get("position_x_cm", 0.0))))
	var z_cm: float = _static_float(pos.get("z", pos.get("z_cm", pos.get("position_z_cm", 0.0))))
	return Vector3(x_cm / 100.0, 0.0, z_cm / 100.0)


static func server_vector2_cm_to_godot_position(pos_cm: Vector2) -> Vector3:
	return Vector3(pos_cm.x / 100.0, 0.0, pos_cm.y / 100.0)


func server_cm_to_world_position(pos: Dictionary) -> Vector3:
	return server_cm_to_godot_position(pos)


func server_vector2_cm_to_world_position(pos_cm: Vector2) -> Vector3:
	return Vector3(pos_cm.x / 100.0, 0.0, pos_cm.y / 100.0)


func world_to_server_cm_position(pos: Vector3) -> Dictionary:
	return {
		"x": int(round(pos.x * 100.0)),
		"z": int(round(pos.z * 100.0)),
	}


func set_camera_current(enabled: bool) -> void:
	_build_arena()
	if _camera != null:
		_camera.current = enabled


func _ready() -> void:
	_build_arena()
	_refresh_camera()


func set_world_bounds(bounds: Dictionary) -> void:
	_world_bounds_cm = bounds.duplicate(true)
	_update_floor_from_bounds()
	_refresh_camera()


func reset_dynamic_nodes() -> void:
	_clear_children(_combatant_root)
	_clear_children(_projectile_root)
	_clear_children(_aoe_root)
	_clear_children(_debug_root)


func get_combatant_root() -> Node3D:
	_build_arena()
	return _combatant_root


func get_projectile_root() -> Node3D:
	_build_arena()
	return _projectile_root


func get_aoe_root() -> Node3D:
	_build_arena()
	return _aoe_root


func get_debug_root() -> Node3D:
	_build_arena()
	return _debug_root


func get_spawn_transform(_team_id: String, _slot_index: int) -> Transform3D:
	return Transform3D(Basis(), get_arena_center())


func get_arena_center() -> Vector3:
	var min_x_cm: float = float(_coerce_int(_world_bounds_cm.get("min_x_cm", 0)))
	var max_x_cm: float = float(_coerce_int(_world_bounds_cm.get("max_x_cm", 1000)))
	var min_z_cm: float = float(_coerce_int(_world_bounds_cm.get("min_z_cm", 0)))
	var max_z_cm: float = float(_coerce_int(_world_bounds_cm.get("max_z_cm", 600)))
	return Vector3(
		((min_x_cm + max_x_cm) * 0.5) / 100.0,
		0.0,
		((min_z_cm + max_z_cm) * 0.5) / 100.0
	)


func _build_arena() -> void:
	if _camera != null:
		return

	_floor_mesh = MeshInstance3D.new()
	_floor_mesh.name = "Floor"
	var plane: PlaneMesh = PlaneMesh.new()
	plane.size = Vector2(10.0, 6.0)
	_floor_mesh.mesh = plane
	_floor_mesh.material_override = _material(Color(0.045, 0.058, 0.070, 1.0), false)
	add_child(_floor_mesh)

	_boundary_root = Node3D.new()
	_boundary_root.name = "BoundaryMarkers"
	add_child(_boundary_root)

	_combatant_root = Node3D.new()
	_combatant_root.name = "CombatantRoot"
	add_child(_combatant_root)

	_projectile_root = Node3D.new()
	_projectile_root.name = "ProjectileRoot"
	add_child(_projectile_root)

	_aoe_root = Node3D.new()
	_aoe_root.name = "AoeRoot"
	add_child(_aoe_root)

	_debug_root = Node3D.new()
	_debug_root.name = "DebugRoot"
	add_child(_debug_root)

	_sun = DirectionalLight3D.new()
	_sun.name = "DirectionalLight"
	_sun.light_energy = 2.0
	_sun.rotation_degrees = Vector3(-55.0, -35.0, 0.0)
	add_child(_sun)

	var ambient: WorldEnvironment = WorldEnvironment.new()
	ambient.name = "WorldEnvironment"
	var environment: Environment = Environment.new()
	environment.background_mode = Environment.BG_COLOR
	environment.background_color = Color(0.018, 0.024, 0.034, 1.0)
	environment.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	environment.ambient_light_color = Color(0.32, 0.36, 0.42, 1.0)
	environment.ambient_light_energy = 0.7
	ambient.environment = environment
	add_child(ambient)

	_camera = Camera3D.new()
	_camera.name = "IsoCamera"
	_camera.current = false
	_camera.fov = 42.0
	add_child(_camera)

	_update_floor_from_bounds()


func _update_floor_from_bounds() -> void:
	if _floor_mesh == null:
		return

	var min_x_cm: float = float(_coerce_int(_world_bounds_cm.get("min_x_cm", 0)))
	var max_x_cm: float = float(_coerce_int(_world_bounds_cm.get("max_x_cm", 1000)))
	var min_z_cm: float = float(_coerce_int(_world_bounds_cm.get("min_z_cm", 0)))
	var max_z_cm: float = float(_coerce_int(_world_bounds_cm.get("max_z_cm", 600)))
	var width_m: float = max(1.0, (max_x_cm - min_x_cm) / 100.0)
	var depth_m: float = max(1.0, (max_z_cm - min_z_cm) / 100.0)
	var center: Vector3 = get_arena_center()

	_floor_mesh.position = center
	var plane: PlaneMesh = _floor_mesh.mesh as PlaneMesh
	if plane != null:
		plane.size = Vector2(width_m, depth_m)

	_clear_children(_boundary_root)
	_add_boundary_marker(Vector3(center.x, 0.03, min_z_cm / 100.0), Vector3(width_m, 0.04, 0.04))
	_add_boundary_marker(Vector3(center.x, 0.03, max_z_cm / 100.0), Vector3(width_m, 0.04, 0.04))
	_add_boundary_marker(Vector3(min_x_cm / 100.0, 0.03, center.z), Vector3(0.04, 0.04, depth_m))
	_add_boundary_marker(Vector3(max_x_cm / 100.0, 0.03, center.z), Vector3(0.04, 0.04, depth_m))


func _refresh_camera() -> void:
	if _camera == null:
		return
	var center: Vector3 = get_arena_center()
	var angle_rad: float = deg_to_rad(camera_angle)
	var offset: Vector3 = Vector3(
		cos(angle_rad) * camera_distance,
		camera_height,
		sin(angle_rad) * camera_distance
	)
	_camera.position = center + offset
	_camera.look_at(center, Vector3.UP)


func _add_boundary_marker(marker_position: Vector3, marker_scale: Vector3) -> void:
	var marker: MeshInstance3D = MeshInstance3D.new()
	marker.name = "BoundaryMarker"
	var box: BoxMesh = BoxMesh.new()
	box.size = Vector3.ONE
	marker.mesh = box
	marker.scale = marker_scale
	marker.position = marker_position
	marker.material_override = _material(Color(0.28, 0.38, 0.48, 0.65), true)
	_boundary_root.add_child(marker)


func _material(color: Color, transparent: bool) -> StandardMaterial3D:
	var material: StandardMaterial3D = StandardMaterial3D.new()
	material.albedo_color = color
	material.roughness = 0.78
	if transparent:
		material.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	return material


func _clear_children(root: Node) -> void:
	if root == null:
		return
	for child: Node in root.get_children():
		child.queue_free()


static func _static_float(value: Variant) -> float:
	if value is float:
		return float(value)
	if value is int:
		return float(value)
	var text: String = str(value).strip_edges()
	return float(text) if text.is_valid_float() else 0.0


func _coerce_int(value: Variant) -> int:
	if value is int:
		return int(value)
	if value is float:
		return int(round(float(value)))
	var text: String = str(value).strip_edges()
	return int(text) if text.is_valid_int() else 0
