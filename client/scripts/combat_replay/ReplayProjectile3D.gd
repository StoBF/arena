extends Node3D

const CombatReplayArena3DScript := preload("res://scripts/combat_replay/CombatReplayArena3D.gd")

var projectile_id: String = ""
var source_combatant_id: String = ""
var target_combatant_id: String = ""
var start_time_ms: float = 0.0
var end_time_ms: float = 0.0
var spawn_cm: Vector2 = Vector2.ZERO
var impact_cm: Vector2 = Vector2.ZERO
var color: Color = Color(1.0, 0.45, 0.08, 1.0)

var _progress: float = 0.0
var _sphere: MeshInstance3D
var _trail: MeshInstance3D
var _trail_mesh: ImmediateMesh
var _light: OmniLight3D
var _arena_controller: Node


func _ready() -> void:
	_build_visuals()
	update_for_time(start_time_ms)


func configure_from_data(data: Dictionary) -> void:
	projectile_id = str(data.get("projectile_id", ""))
	source_combatant_id = str(data.get("source_combatant_id", ""))
	target_combatant_id = str(data.get("target_combatant_id", ""))
	start_time_ms = float(data.get("start_time_ms", 0.0))
	end_time_ms = max(start_time_ms, float(data.get("end_time_ms", start_time_ms)))
	spawn_cm = _coerce_vector2(data.get("spawn_cm", spawn_cm), spawn_cm)
	impact_cm = _coerce_vector2(data.get("impact_cm", impact_cm), impact_cm)
	color = _coerce_color(data.get("color", color), color)
	_build_visuals()
	if _sphere != null:
		_sphere.material_override = _material(color, true, true)
	if _light != null:
		_light.light_color = color
	update_for_time(start_time_ms)


func set_arena_controller(arena_controller: Node) -> void:
	_arena_controller = arena_controller
	update_for_time(start_time_ms)


func set_world_path(start_cm: Vector2, end_cm: Vector2) -> void:
	spawn_cm = start_cm
	impact_cm = end_cm
	update_for_time(start_time_ms)


func update_for_time(current_time_ms: float) -> void:
	if current_time_ms < start_time_ms:
		visible = false
		return
	var duration_ms: float = max(1.0, end_time_ms - start_time_ms)
	_progress = clamp((current_time_ms - start_time_ms) / duration_ms, 0.0, 1.0)
	visible = current_time_ms <= end_time_ms
	var current_cm: Vector2 = spawn_cm.lerp(impact_cm, _progress)
	global_position = _server_vector2_cm_to_world_position(current_cm) + Vector3(0.0, 1.05, 0.0)
	_refresh_trail(current_cm)


func force_complete() -> void:
	_progress = 1.0
	visible = true
	global_position = _server_vector2_cm_to_world_position(impact_cm) + Vector3(0.0, 1.05, 0.0)
	_refresh_trail(impact_cm)


func _build_visuals() -> void:
	if _sphere != null:
		return
	_sphere = MeshInstance3D.new()
	_sphere.name = "Fireball"
	var sphere: SphereMesh = SphereMesh.new()
	sphere.radius = 0.16
	sphere.height = 0.32
	_sphere.mesh = sphere
	_sphere.material_override = _material(color, true, true)
	add_child(_sphere)

	_trail_mesh = ImmediateMesh.new()
	_trail = MeshInstance3D.new()
	_trail.name = "Trail"
	_trail.mesh = _trail_mesh
	_trail.material_override = _material(Color(1.0, 0.22, 0.06, 0.45), true, true)
	add_child(_trail)

	_light = OmniLight3D.new()
	_light.name = "Glow"
	_light.light_color = color
	_light.light_energy = 0.7
	_light.omni_range = 2.2
	add_child(_light)


func _refresh_trail(current_cm: Vector2) -> void:
	if _trail_mesh == null:
		return
	var start_position: Vector3 = _server_vector2_cm_to_world_position(spawn_cm) + Vector3(0.0, 1.05, 0.0)
	var current_position: Vector3 = _server_vector2_cm_to_world_position(current_cm) + Vector3(0.0, 1.05, 0.0)
	var local_start: Vector3 = start_position - global_position
	var local_current: Vector3 = current_position - global_position
	_trail_mesh.clear_surfaces()
	_trail_mesh.surface_begin(Mesh.PRIMITIVE_LINES)
	_trail_mesh.surface_add_vertex(local_start)
	_trail_mesh.surface_add_vertex(local_current)
	_trail_mesh.surface_end()


func _material(material_color: Color, transparent: bool, emissive: bool) -> StandardMaterial3D:
	var material: StandardMaterial3D = StandardMaterial3D.new()
	material.albedo_color = material_color
	material.roughness = 0.32
	if transparent:
		material.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	if emissive:
		material.emission_enabled = true
		material.emission = Color(material_color.r, material_color.g, material_color.b, 1.0)
		material.emission_energy_multiplier = 1.6
	return material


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
