extends Node3D

@export var arena_id: String = "arena_skirmish_v2"
@export var arena_version: int = 1
@export var arena_checksum: String = "sha256:0cde4c8ed68e37bba323ba094b11096703b3765dfdd4270999ae4f43eff7fffa"

@export var camera_distance: float = 11.0
@export var camera_height: float = 8.0
@export var camera_angle: float = 45.0
@export var min_distance: float = 5.0
@export var max_distance: float = 32.0
@export var min_pitch: float = -72.0
@export var max_pitch: float = -20.0
@export var pan_speed: float = 0.65
@export var rotate_speed: float = 0.28
@export var zoom_speed: float = 1.25

@export_node_path("Node3D") var combatant_root_path: NodePath = NodePath("CombatantRoot")
@export_node_path("Node3D") var projectile_root_path: NodePath = NodePath("ProjectileRoot")
@export_node_path("Node3D") var aoe_root_path: NodePath = NodePath("AoeRoot")
@export_node_path("Node3D") var debug_root_path: NodePath = NodePath("DebugRoot")
@export_node_path("Node3D") var camera_pivot_path: NodePath = NodePath("CameraRig/Pivot")
@export_node_path("SpringArm3D") var camera_spring_arm_path: NodePath = NodePath("CameraRig/Pivot/SpringArm3D")
@export_node_path("Camera3D") var camera_path: NodePath = NodePath("CameraRig/Pivot/SpringArm3D/Camera3D")
@export_node_path("Node3D") var team_a_spawn_root_path: NodePath = NodePath("SpawnPoints/TeamA")
@export_node_path("Node3D") var team_b_spawn_root_path: NodePath = NodePath("SpawnPoints/TeamB")
@export_node_path("MeshInstance3D") var floor_path: NodePath = NodePath("Floor")
@export_node_path("Node3D") var boundaries_path: NodePath = NodePath("Boundaries")
@export var expected_server_obstacle_ids: Array[String] = [
	"central_ruin_pillar",
	"north_broken_wall",
	"south_broken_wall",
]

var _world_bounds_cm: Dictionary = {}
var _scene_bounds_cm: Dictionary = {}
var _combatant_root: Node3D
var _projectile_root: Node3D
var _aoe_root: Node3D
var _debug_root: Node3D
var _camera_pivot: Node3D
var _camera_spring_arm: SpringArm3D
var _camera: Camera3D
var _team_a_spawn_root: Node3D
var _team_b_spawn_root: Node3D
var _floor: MeshInstance3D
var _boundaries: Node3D
var _camera_focus_position: Vector3 = Vector3.ZERO
var _has_camera_focus: bool = false
var _default_camera_distance: float = 11.0
var _default_camera_height: float = 8.0
var _default_camera_angle: float = 45.0
var _camera_pitch_deg: float = -45.0
var _right_dragging: bool = false
var _middle_dragging: bool = false
var _gameplay_obstacle_ids: Dictionary = {}


func _ready() -> void:
	_default_camera_distance = camera_distance
	_default_camera_height = camera_height
	_default_camera_angle = camera_angle
	_cache_nodes()
	_scene_bounds_cm = _read_authoring_bounds_cm()
	if _world_bounds_cm.is_empty() and not _scene_bounds_cm.is_empty():
		_world_bounds_cm = _scene_bounds_cm.duplicate(true)
	_log_bounds_status({})
	_scan_gameplay_obstacles({})
	_update_floor_from_bounds()
	fit_camera_to_arena_bounds()


func set_world_bounds(bounds: Dictionary) -> void:
	var replay_bounds: Dictionary = _normalize_bounds(bounds)
	if _scene_bounds_cm.is_empty():
		_scene_bounds_cm = _read_authoring_bounds_cm()
	_world_bounds_cm = _merge_bounds(_scene_bounds_cm, replay_bounds)
	_log_bounds_status(replay_bounds)
	_update_floor_from_bounds()
	fit_camera_to_arena_bounds()


func get_arena_id() -> String:
	return arena_id


func get_arena_version() -> int:
	return arena_version


func get_arena_checksum() -> String:
	return arena_checksum


func validate_against_manifest(manifest: Dictionary) -> bool:
	var requested_id: String = str(manifest.get("arena_id", ""))
	var requested_version: int = int(manifest.get("arena_version", 0))
	var requested_checksum: String = str(manifest.get("arena_checksum", ""))
	var id_matches: bool = requested_id == "" or requested_id == arena_id
	var version_matches: bool = requested_version <= 0 or requested_version == arena_version
	var checksum_matches: bool = requested_checksum == "" or requested_checksum == arena_checksum
	return id_matches and version_matches and checksum_matches


func reset_dynamic_nodes() -> void:
	_clear_children(get_combatant_root())
	_clear_children(get_projectile_root())
	_clear_children(get_aoe_root())
	_clear_children(get_debug_root())


func get_combatant_root() -> Node3D:
	_combatant_root = _node3d_or_create(combatant_root_path, "CombatantRoot", _combatant_root)
	return _combatant_root


func get_projectile_root() -> Node3D:
	_projectile_root = _node3d_or_create(projectile_root_path, "ProjectileRoot", _projectile_root)
	return _projectile_root


func get_aoe_root() -> Node3D:
	_aoe_root = _node3d_or_create(aoe_root_path, "AoeRoot", _aoe_root)
	return _aoe_root


func get_debug_root() -> Node3D:
	_debug_root = _node3d_or_create(debug_root_path, "DebugRoot", _debug_root)
	return _debug_root


func get_spawn_transform(team_id: String, slot_index: int) -> Transform3D:
	var spawn_root: Node3D = _spawn_root_for_team(team_id)
	if spawn_root == null:
		return _safe_node_transform(self)

	var slot_name: String = "Slot_%d" % max(0, slot_index)
	var slot_node: Node3D = spawn_root.get_node_or_null(NodePath(slot_name)) as Node3D
	if slot_node != null:
		return _safe_node_transform(slot_node)

	var children: Array = spawn_root.get_children()
	if children.is_empty():
		return _safe_node_transform(spawn_root)
	var safe_index: int = int(clamp(slot_index, 0, children.size() - 1))
	var fallback_slot: Node3D = children[safe_index] as Node3D
	return _safe_node_transform(fallback_slot) if fallback_slot != null else _safe_node_transform(spawn_root)


func server_cm_to_world_position(pos: Dictionary) -> Vector3:
	var x_cm: float = _coerce_float(pos.get("x", pos.get("x_cm", pos.get("position_x_cm", 0.0))))
	var z_cm: float = _coerce_float(pos.get("z", pos.get("z_cm", pos.get("position_z_cm", 0.0))))
	return Vector3(x_cm / 100.0, 0.0, z_cm / 100.0)


func server_vector2_cm_to_world_position(pos_cm: Vector2) -> Vector3:
	return server_cm_to_world_position({"x": pos_cm.x, "z": pos_cm.y})


func world_to_server_cm_position(pos: Vector3) -> Dictionary:
	return {
		"x": int(round(pos.x * 100.0)),
		"z": int(round(pos.z * 100.0)),
	}


func set_camera_current(enabled: bool) -> void:
	if _camera == null or not is_instance_valid(_camera):
		_camera = get_node_or_null(camera_path) as Camera3D
	if _camera == null or not is_instance_valid(_camera):
		if enabled:
			push_warning("[ReplayArenaController] camera_current=true skipped path=<invalid_camera>")
		return
	if not _camera.is_inside_tree():
		if enabled:
			push_warning("[ReplayArenaController] camera_current=true skipped path=<not_in_tree>")
		return

	_camera.current = enabled
	print("[ReplayArenaController] camera_current=%s path=%s" % [str(enabled), str(_safe_camera_path(_camera))])


func reset_camera() -> void:
	_has_camera_focus = false
	camera_angle = _default_camera_angle
	fit_camera_to_arena_bounds()


func fit_camera_to_arena_bounds() -> void:
	var bounds: Dictionary = _active_bounds()
	var width_m: float = max(1.0, (_coerce_float(bounds.get("max_x_cm", 1000.0)) - _coerce_float(bounds.get("min_x_cm", 0.0))) / 100.0)
	var depth_m: float = max(1.0, (_coerce_float(bounds.get("max_z_cm", 600.0)) - _coerce_float(bounds.get("min_z_cm", 0.0))) / 100.0)
	var max_dim: float = max(width_m, depth_m)
	camera_distance = clamp(max(max_dim * 1.35, _default_camera_distance), min_distance, max_distance)
	camera_height = clamp(max(camera_distance * 0.58, _default_camera_height), 4.0, 28.0)
	_has_camera_focus = false
	print("[ReplayArenaController] camera_fit bounds_cm=%s width_m=%.2f depth_m=%.2f distance=%.2f height=%.2f" % [
		JSON.stringify(bounds),
		width_m,
		depth_m,
		camera_distance,
		camera_height,
	])
	_refresh_camera()


func zoom_camera(delta_distance: float) -> void:
	camera_distance = clamp(camera_distance + delta_distance, min_distance, max_distance)
	camera_height = clamp(camera_height + (delta_distance * 0.55), 2.0, 28.0)
	_refresh_camera()


func set_camera_focus_position(world_position: Vector3) -> void:
	_camera_focus_position = world_position
	_has_camera_focus = true
	_refresh_camera()


func clear_camera_focus() -> void:
	_has_camera_focus = false
	_refresh_camera()


func handle_replay_camera_input(event: InputEvent, mouse_over_arena: bool) -> bool:
	var mouse_button: InputEventMouseButton = event as InputEventMouseButton
	if mouse_button != null:
		if mouse_button.button_index == MOUSE_BUTTON_RIGHT:
			_right_dragging = mouse_button.pressed and mouse_over_arena
			return mouse_over_arena
		if mouse_button.button_index == MOUSE_BUTTON_MIDDLE:
			_middle_dragging = mouse_button.pressed and mouse_over_arena
			return mouse_over_arena
		if mouse_over_arena and mouse_button.pressed and mouse_button.button_index == MOUSE_BUTTON_WHEEL_UP:
			zoom_camera(-zoom_speed)
			return true
		if mouse_over_arena and mouse_button.pressed and mouse_button.button_index == MOUSE_BUTTON_WHEEL_DOWN:
			zoom_camera(zoom_speed)
			return true

	var mouse_motion: InputEventMouseMotion = event as InputEventMouseMotion
	if mouse_motion != null:
		if _right_dragging:
			camera_angle -= mouse_motion.relative.x * rotate_speed
			camera_height = clamp(camera_height + mouse_motion.relative.y * 0.05, 2.0, 28.0)
			_refresh_camera()
			return true
		if _middle_dragging:
			_pan_camera(Vector2(-mouse_motion.relative.x, -mouse_motion.relative.y) * 0.025 * pan_speed)
			return true

	var key_event: InputEventKey = event as InputEventKey
	if key_event != null and key_event.pressed and not key_event.echo:
		match key_event.keycode:
			KEY_R:
				reset_camera()
				return true
			KEY_W:
				_pan_camera(Vector2(0.0, -pan_speed))
				return true
			KEY_S:
				_pan_camera(Vector2(0.0, pan_speed))
				return true
			KEY_A:
				_pan_camera(Vector2(-pan_speed, 0.0))
				return true
			KEY_D:
				_pan_camera(Vector2(pan_speed, 0.0))
				return true
			KEY_Q, KEY_PAGEUP:
				zoom_camera(-zoom_speed)
				return true
			KEY_E, KEY_PAGEDOWN:
				zoom_camera(zoom_speed)
				return true
	return false


func validate_gameplay_obstacles(manifest: Dictionary = {}) -> void:
	_scan_gameplay_obstacles(manifest)


func get_arena_center() -> Vector3:
	var bounds: Dictionary = _active_bounds()
	var min_x_cm: float = _coerce_float(bounds.get("min_x_cm", 0.0))
	var max_x_cm: float = _coerce_float(bounds.get("max_x_cm", 1000.0))
	var min_z_cm: float = _coerce_float(bounds.get("min_z_cm", 0.0))
	var max_z_cm: float = _coerce_float(bounds.get("max_z_cm", 600.0))
	return Vector3(
		((min_x_cm + max_x_cm) * 0.5) / 100.0,
		0.0,
		((min_z_cm + max_z_cm) * 0.5) / 100.0
	)


func _pan_camera(delta: Vector2) -> void:
	var focus: Vector3 = _camera_focus_position if _has_camera_focus else get_arena_center()
	var yaw: float = deg_to_rad(camera_angle)
	var right: Vector3 = Vector3(cos(yaw), 0.0, -sin(yaw))
	var forward: Vector3 = Vector3(sin(yaw), 0.0, cos(yaw))
	_camera_focus_position = focus + (right * delta.x) + (forward * delta.y)
	_has_camera_focus = true
	_refresh_camera()


func _cache_nodes() -> void:
	_combatant_root = _node3d_or_create(combatant_root_path, "CombatantRoot", _combatant_root)
	_projectile_root = _node3d_or_create(projectile_root_path, "ProjectileRoot", _projectile_root)
	_aoe_root = _node3d_or_create(aoe_root_path, "AoeRoot", _aoe_root)
	_debug_root = _node3d_or_create(debug_root_path, "DebugRoot", _debug_root)
	_camera_pivot = get_node_or_null(camera_pivot_path) as Node3D
	_camera_spring_arm = get_node_or_null(camera_spring_arm_path) as SpringArm3D
	_camera = get_node_or_null(camera_path) as Camera3D
	_team_a_spawn_root = get_node_or_null(team_a_spawn_root_path) as Node3D
	_team_b_spawn_root = get_node_or_null(team_b_spawn_root_path) as Node3D
	_floor = get_node_or_null(floor_path) as MeshInstance3D
	_boundaries = get_node_or_null(boundaries_path) as Node3D


func _node3d_or_create(path: NodePath, fallback_name: String, cached: Node3D) -> Node3D:
	if cached != null and is_instance_valid(cached):
		return cached

	var existing: Node3D = get_node_or_null(path) as Node3D
	if existing != null:
		return existing

	var found: Node3D = find_child(fallback_name, true, false) as Node3D
	if found != null:
		return found

	var created: Node3D = Node3D.new()
	created.name = fallback_name
	add_child(created)
	return created


func _spawn_root_for_team(team_id: String) -> Node3D:
	var normalized: String = team_id.strip_edges().to_lower()
	if normalized in ["a", "team_a", "teama", "0"]:
		if _team_a_spawn_root == null or not is_instance_valid(_team_a_spawn_root):
			_team_a_spawn_root = get_node_or_null(team_a_spawn_root_path) as Node3D
		return _team_a_spawn_root
	if normalized in ["b", "team_b", "teamb", "1"]:
		if _team_b_spawn_root == null or not is_instance_valid(_team_b_spawn_root):
			_team_b_spawn_root = get_node_or_null(team_b_spawn_root_path) as Node3D
		return _team_b_spawn_root
	return null


func _update_floor_from_bounds() -> void:
	if _floor == null or not is_instance_valid(_floor):
		_floor = get_node_or_null(floor_path) as MeshInstance3D
	if _floor == null:
		return

	var bounds: Dictionary = _active_bounds()
	var min_x_cm: float = _coerce_float(bounds.get("min_x_cm", 0.0))
	var max_x_cm: float = _coerce_float(bounds.get("max_x_cm", 1000.0))
	var min_z_cm: float = _coerce_float(bounds.get("min_z_cm", 0.0))
	var max_z_cm: float = _coerce_float(bounds.get("max_z_cm", 600.0))
	var width_m: float = max(1.0, (max_x_cm - min_x_cm) / 100.0)
	var depth_m: float = max(1.0, (max_z_cm - min_z_cm) / 100.0)
	var center: Vector3 = get_arena_center()

	_floor.position = center
	_floor.scale = Vector3.ONE
	var plane: PlaneMesh = _floor.mesh as PlaneMesh
	if plane != null:
		plane.size = Vector2(width_m, depth_m)

	_update_boundary_markers(center, width_m, depth_m, min_x_cm, max_x_cm, min_z_cm, max_z_cm)


func _update_boundary_markers(
	center: Vector3,
	width_m: float,
	depth_m: float,
	min_x_cm: float,
	max_x_cm: float,
	min_z_cm: float,
	max_z_cm: float,
) -> void:
	if _boundaries == null or not is_instance_valid(_boundaries):
		_boundaries = get_node_or_null(boundaries_path) as Node3D
	if _boundaries == null:
		return

	_update_boundary_mesh("North", Vector3(center.x, 0.03, min_z_cm / 100.0), Vector3(width_m, 0.04, 0.04))
	_update_boundary_mesh("South", Vector3(center.x, 0.03, max_z_cm / 100.0), Vector3(width_m, 0.04, 0.04))
	_update_boundary_mesh("West", Vector3(min_x_cm / 100.0, 0.03, center.z), Vector3(0.04, 0.04, depth_m))
	_update_boundary_mesh("East", Vector3(max_x_cm / 100.0, 0.03, center.z), Vector3(0.04, 0.04, depth_m))


func _update_boundary_mesh(node_name: String, marker_position: Vector3, marker_scale: Vector3) -> void:
	var marker: MeshInstance3D = _boundaries.get_node_or_null(NodePath(node_name)) as MeshInstance3D
	if marker == null:
		return
	marker.position = marker_position
	marker.scale = marker_scale


func _refresh_camera() -> void:
	if _camera == null or not is_instance_valid(_camera):
		_camera = get_node_or_null(camera_path) as Camera3D
	if _camera == null:
		return
	if _camera_pivot == null or not is_instance_valid(_camera_pivot):
		_camera_pivot = get_node_or_null(camera_pivot_path) as Node3D
	if _camera_spring_arm == null or not is_instance_valid(_camera_spring_arm):
		_camera_spring_arm = get_node_or_null(camera_spring_arm_path) as SpringArm3D

	var center: Vector3 = _camera_focus_position if _has_camera_focus else get_arena_center()
	var safe_distance: float = max(1.0, camera_distance)
	var height_ratio: float = clamp(camera_height / safe_distance, 0.05, 0.95)
	var pitch_deg: float = clamp(-rad_to_deg(asin(height_ratio)), min_pitch, max_pitch)
	_camera_pitch_deg = pitch_deg
	if _camera_pivot != null:
		_camera_pivot.global_position = center
		_camera_pivot.rotation_degrees = Vector3(0.0, camera_angle, 0.0)
	if _camera_spring_arm != null:
		_camera_spring_arm.position = Vector3.ZERO
		_camera_spring_arm.rotation_degrees = Vector3(pitch_deg, 0.0, 0.0)
		_camera_spring_arm.spring_length = safe_distance
	_camera.position = Vector3.ZERO
	_camera.rotation = Vector3.ZERO
	_camera.near = 0.05
	_camera.far = 120.0


func _scan_gameplay_obstacles(manifest: Dictionary = {}) -> void:
	_gameplay_obstacle_ids.clear()
	var nodes: Array[Node] = []
	_collect_gameplay_obstacle_nodes(self, nodes)
	for node: Node in nodes:
		if not node.has_method("get_obstacle_authoring_info"):
			continue
		var info: Dictionary = node.call("get_obstacle_authoring_info") as Dictionary
		var obstacle_id: String = str(info.get("obstacle_id", "")).strip_edges()
		if obstacle_id == "":
			push_warning("[ReplayArenaController] Gameplay obstacle marker missing obstacle_id node=%s" % str(node.name))
			continue
		_gameplay_obstacle_ids[obstacle_id] = info
	print("[ReplayArenaController] gameplay_obstacles scene_ids=%s count=%d note=Godot markers are authoring validation only; server arena JSON remains authoritative." % [
		str(_gameplay_obstacle_ids.keys()),
		_gameplay_obstacle_ids.size(),
	])
	var server_ids: Array[String] = _server_obstacle_ids_from_manifest(manifest)
	if server_ids.is_empty():
		for id_value: String in expected_server_obstacle_ids:
			if id_value.strip_edges() != "":
				server_ids.append(id_value.strip_edges())
	if server_ids.is_empty():
		print("[ReplayArenaController] gameplay_obstacles server_ids unavailable; cannot compare scene markers to server arena JSON in client runtime.")
		return
	print("[ReplayArenaController] gameplay_obstacles expected_server_ids=%s" % str(server_ids))
	for scene_id: Variant in _gameplay_obstacle_ids.keys():
		if not server_ids.has(str(scene_id)):
			push_warning("[ReplayArenaController] Scene gameplay obstacle id '%s' is not present in server arena metadata." % str(scene_id))
	for server_id: String in server_ids:
		if not _gameplay_obstacle_ids.has(server_id):
			push_warning("[ReplayArenaController] Server gameplay obstacle id '%s' has no Godot marker in this scene." % server_id)


func _collect_gameplay_obstacle_nodes(root: Node, out: Array[Node]) -> void:
	for child: Node in root.get_children():
		if child.has_method("get_obstacle_authoring_info"):
			out.append(child)
		_collect_gameplay_obstacle_nodes(child, out)


func _server_obstacle_ids_from_manifest(manifest: Dictionary) -> Array[String]:
	var ids: Array[String] = []
	var source: Variant = manifest.get("arena_obstacles", manifest.get("obstacles", []))
	if source is Array:
		var obstacles: Array = source as Array
		for raw_obstacle: Variant in obstacles:
			if raw_obstacle is Dictionary:
				var obstacle: Dictionary = raw_obstacle as Dictionary
				var obstacle_id: String = str(obstacle.get("id", obstacle.get("obstacle_id", ""))).strip_edges()
				if obstacle_id != "":
					ids.append(obstacle_id)
	return ids


func _clear_children(root: Node) -> void:
	if root == null:
		return
	for child: Node in root.get_children():
		child.queue_free()


func _safe_node_transform(node: Node3D) -> Transform3D:
	if node == null:
		return Transform3D.IDENTITY
	if node.is_inside_tree():
		return node.global_transform
	return node.transform


func _coerce_float(value: Variant) -> float:
	if value is float:
		return float(value)
	if value is int:
		return float(value)
	var text: String = str(value).strip_edges()
	return float(text) if text.is_valid_float() else 0.0


func _safe_camera_path(camera: Camera3D) -> String:
	if camera == null or not is_instance_valid(camera):
		return "<invalid_camera>"
	if not camera.is_inside_tree():
		return "<not_in_tree>"
	return str(camera.get_path())


func _active_bounds() -> Dictionary:
	if not _world_bounds_cm.is_empty():
		return _world_bounds_cm
	if not _scene_bounds_cm.is_empty():
		return _scene_bounds_cm
	return {
		"min_x_cm": 0.0,
		"max_x_cm": 1000.0,
		"min_z_cm": 0.0,
		"max_z_cm": 600.0,
	}


func _read_authoring_bounds_cm() -> Dictionary:
	var authoring_root: Node = get_node_or_null(NodePath("AuthoringRoot"))
	if authoring_root == null:
		return {}
	return {
		"min_x_cm": _coerce_float(authoring_root.get("bounds_min_x_cm")),
		"max_x_cm": _coerce_float(authoring_root.get("bounds_max_x_cm")),
		"min_z_cm": _coerce_float(authoring_root.get("bounds_min_z_cm")),
		"max_z_cm": _coerce_float(authoring_root.get("bounds_max_z_cm")),
	}


func _normalize_bounds(bounds: Dictionary) -> Dictionary:
	if bounds.is_empty():
		return {}
	return {
		"min_x_cm": _coerce_float(bounds.get("min_x_cm", bounds.get("min_x", 0.0))),
		"max_x_cm": _coerce_float(bounds.get("max_x_cm", bounds.get("max_x", 0.0))),
		"min_z_cm": _coerce_float(bounds.get("min_z_cm", bounds.get("min_z", 0.0))),
		"max_z_cm": _coerce_float(bounds.get("max_z_cm", bounds.get("max_z", 0.0))),
	}


func _merge_bounds(scene_bounds: Dictionary, replay_bounds: Dictionary) -> Dictionary:
	if scene_bounds.is_empty():
		return replay_bounds.duplicate(true)
	if replay_bounds.is_empty():
		return scene_bounds.duplicate(true)
	return {
		"min_x_cm": min(_coerce_float(scene_bounds.get("min_x_cm", 0.0)), _coerce_float(replay_bounds.get("min_x_cm", 0.0))),
		"max_x_cm": max(_coerce_float(scene_bounds.get("max_x_cm", 0.0)), _coerce_float(replay_bounds.get("max_x_cm", 0.0))),
		"min_z_cm": min(_coerce_float(scene_bounds.get("min_z_cm", 0.0)), _coerce_float(replay_bounds.get("min_z_cm", 0.0))),
		"max_z_cm": max(_coerce_float(scene_bounds.get("max_z_cm", 0.0)), _coerce_float(replay_bounds.get("max_z_cm", 0.0))),
	}


func _log_bounds_status(replay_bounds: Dictionary) -> void:
	var active: Dictionary = _active_bounds()
	print("[ReplayArenaController] bounds scene_cm=%s replay_cm=%s active_cm=%s root_scale=%s" % [
		JSON.stringify(_scene_bounds_cm),
		JSON.stringify(replay_bounds),
		JSON.stringify(active),
		str(scale),
	])
	print("[ReplayArenaController] floor_visual %s" % _floor_visual_size_text())
	if scale != Vector3.ONE:
		push_warning("[ReplayArenaController] Arena root scale is not Vector3.ONE; visual framing may differ from server cm coordinates.")
	if not _scene_bounds_cm.is_empty() and not replay_bounds.is_empty():
		var scene_width: float = _coerce_float(_scene_bounds_cm.get("max_x_cm", 0.0)) - _coerce_float(_scene_bounds_cm.get("min_x_cm", 0.0))
		var replay_width: float = _coerce_float(replay_bounds.get("max_x_cm", 0.0)) - _coerce_float(replay_bounds.get("min_x_cm", 0.0))
		if replay_width > scene_width + 1.0:
			push_warning("[ReplayArenaController] Replay bounds exceed scene authoring bounds; camera will frame merged bounds.")


func _floor_visual_size_text() -> String:
	if _floor == null or not is_instance_valid(_floor):
		_floor = get_node_or_null(floor_path) as MeshInstance3D
	if _floor == null:
		return "missing"
	var plane: PlaneMesh = _floor.mesh as PlaneMesh
	if plane != null:
		return "plane_size=%s scale=%s position=%s" % [str(plane.size), str(_floor.scale), str(_floor.position)]
	var box: BoxMesh = _floor.mesh as BoxMesh
	if box != null:
		return "box_size=%s scale=%s position=%s" % [str(box.size), str(_floor.scale), str(_floor.position)]
	return "mesh=%s scale=%s position=%s" % [str(_floor.mesh), str(_floor.scale), str(_floor.position)]
