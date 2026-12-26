extends Node3D

const ArenaRegistryScript := preload("res://scripts/combat_replay/CombatArenaRegistry.gd")
const ReplayPresentationGeometryScript := preload("res://scripts/presentation/ReplayPresentationGeometry.gd")
const DEFAULT_CAMERA_ASPECT := 16.0 / 9.0

@export var arena_id: String = "arena_skirmish_v2"
@export var arena_version: int = 1
@export var arena_checksum: String = "sha256:3d0179bcc0ca92f538f13b4e0f028c05093d159700de3bc2c25bbf0c7a54dfc9"

@export var camera_distance: float = 11.0
@export var camera_height: float = 8.0
@export var camera_angle: float = 45.0
@export var min_distance: float = 5.0
@export var max_distance: float = 32.0
@export var presentation_min_distance: float = 8.0
@export var min_pitch: float = -72.0
@export var max_pitch: float = -20.0
@export var pan_speed: float = 0.65
@export var rotate_speed: float = 0.28
@export var zoom_speed: float = 1.25
@export var presentation_fov_deg: float = 55.0
@export var presentation_frame_margin: float = 1.18
@export var presentation_max_distance: float = 80.0
@export var presentation_focus_enabled: bool = true
@export var presentation_avoid_obstacles: bool = true
@export var presentation_debug_overlays_enabled: bool = false
@export var presentation_cluster_distance_m: float = 8.0
@export var presentation_labels_visible: bool = false
@export var presentation_overview_height_ratio: float = 0.86
@export var presentation_disable_spring_arm_collision: bool = true
@export var presentation_overview_distance: float = 80.0
@export var presentation_1v1_overview_distance: float = 70.0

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
	"center_left_ruin",
	"center_right_ruin",
	"north_broken_wall",
	"south_broken_wall",
]
@export var debug_geometry_overlay_visible: bool = false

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
var _debug_geometry_overlay_root: Node3D
var _last_presentation_frame: Dictionary = {}
var _last_presentation_focus: Dictionary = {}
var _presentation_readability_diagnostics: Dictionary = {}
var _vision_obstacle_rows: Array[Dictionary] = []
var _obstacle_diagnostics: Dictionary = {}
var _bounds_warning_emitted: bool = false


func _notification(what: int) -> void:
	if what == NOTIFICATION_POST_ENTER_TREE:
		# SpringArm enables its internal physics again on every tree entry.
		_sync_camera_pose_owner()


func _sync_camera_pose_owner() -> void:
	if not is_inside_tree():
		return
	if _camera_spring_arm == null or not is_instance_valid(_camera_spring_arm):
		_camera_spring_arm = get_node_or_null(camera_spring_arm_path) as SpringArm3D
	if _camera_spring_arm == null:
		return
	# A zero collision mask still lets SpringArm move its direct Camera3D child
	# every physics tick. Manual presentation supplies a different world pose;
	# give that pose a single owner instead of alternating at physics/draw cadence.
	var use_spring_physics := not presentation_disable_spring_arm_collision
	if _camera_spring_arm.is_physics_processing_internal() != use_spring_physics:
		_camera_spring_arm.set_physics_process_internal(use_spring_physics)


func _ready() -> void:
	_refresh_local_arena_contract()
	_default_camera_distance = camera_distance
	_default_camera_height = camera_height
	_default_camera_angle = camera_angle
	_cache_nodes()
	_scene_bounds_cm = _read_authoring_bounds_cm()
	if _world_bounds_cm.is_empty() and not _scene_bounds_cm.is_empty():
		_world_bounds_cm = _scene_bounds_cm.duplicate(true)
	_log_bounds_status({})
	_scan_gameplay_obstacles({})
	set_debug_geometry_overlay_visible(presentation_debug_overlays_enabled and debug_geometry_overlay_visible)
	_update_floor_from_bounds()
	fit_camera_to_arena_bounds()


func _refresh_local_arena_contract() -> void:
	var local: Dictionary = ArenaRegistryScript.new().load_local_arena_definition(arena_id)
	if bool(local.get("ok", false)):
		arena_version = int(local.get("arena_version", arena_version))
		arena_checksum = str(local.get("checksum", arena_checksum))
	else:
		push_warning("[ReplayArenaController] local arena contract unavailable: %s" % str(local.get("error", "unknown error")))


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
	var checksum_matches: bool = requested_checksum != "" and requested_checksum == arena_checksum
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


func frame_presentation_bounds(bounds: Array, immediate: bool = true) -> Dictionary:
	var aspect: float = DEFAULT_CAMERA_ASPECT
	var viewport_rect := get_presentation_viewport_rect()
	if viewport_rect.size.x > 1.0 and viewport_rect.size.y > 1.0:
		aspect = viewport_rect.size.x / viewport_rect.size.y
	var frame: Dictionary = ReplayPresentationGeometryScript.calculate_camera_frame(
		bounds,
		presentation_fov_deg,
		aspect,
		presentation_frame_margin,
		max(min_distance, presentation_min_distance),
		max(presentation_max_distance, max_distance),
		0.0,
	)
	if not ReplayPresentationGeometryScript.is_valid_camera_frame(frame):
		push_warning("[ReplayArenaController] presentation frame invalid; retaining current camera")
		return _last_presentation_frame
	_last_presentation_frame = frame
	var target: Vector3 = frame.get("target", get_arena_center())
	if immediate or not _has_camera_focus:
		_camera_focus_position = target
	else:
		_camera_focus_position = _camera_focus_position.lerp(target, 0.18)
	_has_camera_focus = true
	var target_distance: float = clamp(float(frame.get("distance", camera_distance)), min_distance, max(presentation_max_distance, max_distance))
	if immediate:
		camera_distance = target_distance
	else:
		camera_distance = lerp(camera_distance, target_distance, 0.18)
	camera_height = clamp(max(camera_distance * 0.58, 4.0), 4.0, 28.0)
	_refresh_camera()
	return frame


func frame_combatants(bounds: Array, immediate: bool = true, focus: Dictionary = {}) -> Dictionary:
	if presentation_focus_enabled and not focus.is_empty():
		return frame_presentation_focus(focus, bounds, immediate)
	return frame_presentation_bounds(bounds, immediate)


func frame_presentation_focus(focus_input: Dictionary, bounds: Array, immediate: bool = true) -> Dictionary:
	var focus: Dictionary = focus_input.get("focus", focus_input) as Dictionary
	var requested_bounds: Array = focus_input.get("bounds", bounds) as Array
	if requested_bounds.is_empty():
		requested_bounds = bounds
	# Action focus must keep the full actor and target visible.  The ordinary
	# tactical margin is intentionally compact; large presentation-only models
	# (such as raid bosses) need a deterministic extra safety margin rather than
	# an actor-specific camera or any change to their authoritative positions.
	var action_margin := presentation_frame_margin
	if str(focus.get("mode", "")) == "ACTION_FOCUS":
		action_margin = maxf(action_margin, 2.35)
	var frame := _frame_presentation_bounds_with_margin(requested_bounds, immediate, action_margin)
	if frame.is_empty():
		return frame
	_last_presentation_focus = focus.duplicate(true)
	var target: Vector3 = frame.get("target", get_arena_center())
	var focus_points: Array[Vector2] = []
	for raw_bound: Variant in requested_bounds:
		if raw_bound is AABB:
			var bound: AABB = raw_bound as AABB
			focus_points.append(Vector2(bound.get_center().x, bound.get_center().z))
	var overview_distance: float = presentation_overview_distance
	if focus_points.size() == 2:
		overview_distance = min(overview_distance, presentation_1v1_overview_distance)
	var readability_distance: float = float(frame.get("distance", camera_distance))
	if str(focus.get("mode", "")) == "TACTICAL_OVERVIEW":
		readability_distance = max(readability_distance, overview_distance)
	var chosen_yaw := _choose_readable_camera_yaw(target, readability_distance, focus, focus_points)
	camera_angle = chosen_yaw
	if str(focus.get("mode", "")) == "TACTICAL_OVERVIEW":
		camera_distance = max(float(frame.get("distance", camera_distance)), overview_distance)
		camera_height = clamp(camera_distance * presentation_overview_height_ratio, 8.0, 28.0)
	_refresh_camera()
	_presentation_readability_diagnostics = {
		"mode": str(focus.get("mode", "TACTICAL_OVERVIEW")),
		"focus_ids": focus.get("focus_ids", []),
		"reason": str(focus.get("reason", "")),
		"camera_yaw_deg": chosen_yaw,
		"camera_pitch_deg": _camera_pitch_deg,
		"camera_distance": camera_distance,
		"camera_target": _camera_focus_position,
		"living_bounds_world": _presentation_bounds_snapshot(requested_bounds),
		"camera_global_position": _camera.global_position if _camera != null and is_instance_valid(_camera) else Vector3.ZERO,
		"occlusion": _camera_occlusion_diagnostics(target, camera_distance, chosen_yaw, focus_points),
		"focus_screen_points": _focus_screen_points(focus_points),
		"dwell_until_tick": int(focus.get("mode_until_tick", 0)),
	}
	return frame


func _frame_presentation_bounds_with_margin(bounds: Array, immediate: bool, margin: float) -> Dictionary:
	var aspect: float = DEFAULT_CAMERA_ASPECT
	var viewport_rect := get_presentation_viewport_rect()
	if viewport_rect.size.x > 1.0 and viewport_rect.size.y > 1.0:
		aspect = viewport_rect.size.x / viewport_rect.size.y
	var frame: Dictionary = ReplayPresentationGeometryScript.calculate_camera_frame(
		bounds,
		presentation_fov_deg,
		aspect,
		margin,
		max(min_distance, presentation_min_distance),
		max(presentation_max_distance, max_distance),
		0.0,
	)
	if not ReplayPresentationGeometryScript.is_valid_camera_frame(frame):
		push_warning("[ReplayArenaController] presentation frame invalid; retaining current camera")
		return _last_presentation_frame
	_last_presentation_frame = frame
	var target: Vector3 = frame.get("target", get_arena_center())
	if immediate or not _has_camera_focus:
		_camera_focus_position = target
	else:
		_camera_focus_position = _camera_focus_position.lerp(target, 0.18)
	_has_camera_focus = true
	var target_distance: float = clamp(float(frame.get("distance", camera_distance)), min_distance, max(presentation_max_distance, max_distance))
	if immediate:
		camera_distance = target_distance
	else:
		camera_distance = lerp(camera_distance, target_distance, 0.18)
	camera_height = clamp(max(camera_distance * 0.58, 4.0), 4.0, 28.0)
	_refresh_camera()
	return frame


func _presentation_bounds_snapshot(bounds: Array) -> Array[Dictionary]:
	var result: Array[Dictionary] = []
	for raw_bound: Variant in bounds:
		if raw_bound is AABB:
			var bound: AABB = raw_bound as AABB
			result.append({"position": bound.position, "size": bound.size})
	return result


func get_presentation_camera_frame() -> Dictionary:
	return _last_presentation_frame.duplicate(true)


func get_presentation_readability_diagnostics() -> Dictionary:
	return _presentation_readability_diagnostics.duplicate(true)


func _focus_screen_points(points: Array[Vector2]) -> Array[Vector2]:
	var projected: Array[Vector2] = []
	if _camera == null or not is_instance_valid(_camera):
		return projected
	for point: Vector2 in points:
		projected.append(_camera.unproject_position(Vector3(point.x, 1.0, point.y)))
	return projected


func are_presentation_labels_visible() -> bool:
	return presentation_labels_visible or OS.get_environment("ARENA_REPLAY_DEBUG_LABELS") == "1"


func get_presentation_viewport_rect() -> Rect2:
	if _camera != null and is_instance_valid(_camera) and _camera.get_viewport() != null:
		return Rect2(Vector2.ZERO, _camera.get_viewport().size)
	return Rect2(Vector2.ZERO, Vector2(900, 620))


func project_presentation_label_anchor(visual: Node) -> Vector2:
	if visual == null or not is_instance_valid(visual) or _camera == null or not is_instance_valid(_camera):
		return Vector2.ZERO
	var anchor := (visual as Node3D).global_position + Vector3(0.0, 2.25, 0.0)
	if visual.has_method("get_presentation_label_anchor_world"):
		var requested_anchor: Variant = visual.call("get_presentation_label_anchor_world")
		if requested_anchor is Vector3:
			anchor = requested_anchor as Vector3
	return _camera.unproject_position(anchor)


func presentation_screen_offset_to_world(world_position: Vector3, pixel_offset: Vector2) -> Vector3:
	if _camera == null or not is_instance_valid(_camera):
		return Vector3(pixel_offset.x * 0.01, -pixel_offset.y * 0.01, 0.0)
	var viewport_size: Vector2 = get_presentation_viewport_rect().size
	var distance: float = max(1.0, _camera.global_position.distance_to(world_position))
	var world_per_pixel: float = (2.0 * distance * tan(deg_to_rad(presentation_fov_deg) * 0.5)) / max(1.0, viewport_size.y)
	var basis := _camera.global_transform.basis
	return basis.x * pixel_offset.x * world_per_pixel - basis.y * pixel_offset.y * world_per_pixel


func fit_camera_to_arena_bounds() -> void:
	var bounds: Dictionary = _active_bounds()
	var width_m: float = max(1.0, (_coerce_float(bounds.get("max_x_cm", 1000.0)) - _coerce_float(bounds.get("min_x_cm", 0.0))) / 100.0)
	var depth_m: float = max(1.0, (_coerce_float(bounds.get("max_z_cm", 600.0)) - _coerce_float(bounds.get("min_z_cm", 0.0))) / 100.0)
	var max_dim: float = max(width_m, depth_m)
	camera_distance = clamp(max(max_dim * 1.35, _default_camera_distance), min_distance, max_distance)
	camera_height = clamp(max(camera_distance * 0.58, _default_camera_height), 4.0, 28.0)
	_camera_pitch_deg = _pitch_from_height(camera_height, camera_distance)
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
	camera_height = _height_from_pitch(_camera_pitch_deg, camera_distance)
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
			_camera_pitch_deg = clamp(_camera_pitch_deg - mouse_motion.relative.y * rotate_speed, min_pitch, max_pitch)
			camera_height = _height_from_pitch(_camera_pitch_deg, camera_distance)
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
	_refresh_debug_geometry_overlay(manifest)


func set_debug_geometry_overlay_visible(visible: bool) -> void:
	debug_geometry_overlay_visible = visible
	if _debug_geometry_overlay_root != null and is_instance_valid(_debug_geometry_overlay_root):
		_debug_geometry_overlay_root.visible = visible


func toggle_debug_geometry_overlay() -> bool:
	set_debug_geometry_overlay_visible(not debug_geometry_overlay_visible)
	return debug_geometry_overlay_visible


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
	_sync_camera_pose_owner()

	var center: Vector3 = _camera_focus_position if _has_camera_focus else get_arena_center()
	var safe_distance: float = max(1.0, camera_distance)
	camera_height = clamp(camera_height, 2.0, 28.0)
	var pitch_deg: float = _pitch_from_height(camera_height, safe_distance)
	_camera_pitch_deg = pitch_deg
	if _camera_pivot != null:
		_camera_pivot.global_position = center
		_camera_pivot.rotation_degrees = Vector3(0.0, camera_angle, 0.0)
	if _camera_spring_arm != null:
		if presentation_disable_spring_arm_collision:
			# SpringArm collision is a third, frame-dependent occlusion system;
			# Replay uses deterministic authoring-proxy scoring above instead.
			_camera_spring_arm.collision_mask = 0
		_camera_spring_arm.position = Vector3.ZERO
		_camera_spring_arm.rotation_degrees = Vector3(pitch_deg, 0.0, 0.0)
		preload("res://scripts/debug/ReplayTemporalTrace.gd").writer(_camera_spring_arm, "spring_length", safe_distance, "ReplayArenaController._refresh_camera:rig_length")
		_camera_spring_arm.spring_length = safe_distance
	_camera.position = Vector3.ZERO
	_camera.rotation = Vector3.ZERO
	# Keep the rendered lens in lockstep with the deterministic presentation-frame
	# calculation.  Otherwise the frame is sized for `presentation_fov_deg` while
	# Camera3D keeps the authored scene FOV, which can crop a tall raid boss.
	_camera.fov = presentation_fov_deg
	_camera.near = 0.05
	var frame_far: float = float(_last_presentation_frame.get("far", 0.0))
	_camera.far = max(120.0, frame_far + safe_distance)
	if presentation_disable_spring_arm_collision:
		# Manual presentation owns the world pose; the rig retains its controls
		# while _sync_camera_pose_owner prevents a second physics pose writer.
		var yaw := deg_to_rad(camera_angle)
		var desired_position := center + Vector3(sin(yaw) * safe_distance, camera_height, cos(yaw) * safe_distance)
		preload("res://scripts/debug/ReplayTemporalTrace.gd").writer(_camera, "global_position", desired_position, "ReplayArenaController._refresh_camera:direct_world_pose")
		_camera.global_position = desired_position
		_camera.look_at(center, Vector3.UP)


func _choose_readable_camera_yaw(target: Vector3, distance: float, focus: Dictionary, focus_points: Array[Vector2] = []) -> float:
	if not presentation_avoid_obstacles or _vision_obstacle_rows.is_empty():
		return camera_angle
	if str(focus.get("mode", "")) == "TACTICAL_OVERVIEW" and focus_points.size() == 2:
		var current_view := _camera_occlusion_diagnostics(target, distance, camera_angle, focus_points)
		if int(current_view.get("blocker_count", 0)) == 0:
			return camera_angle
	var candidates: Array[float] = []
	for delta in [0.0, 45.0, -45.0, 90.0, -90.0, 180.0]:
		candidates.append(fposmod(camera_angle + float(delta) + 360.0, 360.0))
	var best_yaw := candidates[0]
	var best_score := INF
	for candidate: float in candidates:
		var diagnostics := _camera_occlusion_diagnostics(target, distance, candidate, focus_points)
		var blockers := int(diagnostics.get("blocker_count", 0))
		var continuity := absf(_shortest_angle_delta(camera_angle, candidate))
		var tactical := str(focus.get("mode", "")) == "TACTICAL_OVERVIEW"
		var continuity_weight := 0.05 if tactical else 1.0
		var depth_spread := _focus_depth_spread(target, distance, candidate, focus_points)
		var score := float(blockers * 1000) + (continuity * continuity_weight) + (depth_spread * 5.0)
		if score < best_score:
			best_score = score
			best_yaw = candidate
	return best_yaw


func _focus_depth_spread(target: Vector3, distance: float, yaw_deg: float, points: Array[Vector2]) -> float:
	if points.size() < 2:
		return 0.0
	var yaw := deg_to_rad(yaw_deg)
	var forward := Vector2(-sin(yaw), -cos(yaw)).normalized()
	var minimum := INF
	var maximum := -INF
	for point: Vector2 in points:
		var depth := Vector2(point.x - target.x, point.y - target.z).dot(forward)
		minimum = min(minimum, depth)
		maximum = max(maximum, depth)
	return maximum - minimum


func _camera_occlusion_diagnostics(target: Vector3, distance: float, yaw_deg: float, focus_points: Array[Vector2] = []) -> Dictionary:
	var yaw := deg_to_rad(yaw_deg)
	var camera_xz := Vector2(target.x + sin(yaw) * distance, target.z + cos(yaw) * distance)
	var target_xz := Vector2(target.x, target.z)
	var points: Array[Vector2] = focus_points.duplicate()
	if points.is_empty():
		points.append(target_xz)
	var blocked_ids: Array[String] = []
	for row: Dictionary in _vision_obstacle_rows:
		var bounds := _debug_shape_bounds(row)
		if bounds.is_empty():
			continue
		var rect := Rect2(
			_coerce_float(bounds.get("min_x", 0.0)) / 100.0 - 0.35,
			_coerce_float(bounds.get("min_z", 0.0)) / 100.0 - 0.35,
			(_coerce_float(bounds.get("max_x", 0.0)) - _coerce_float(bounds.get("min_x", 0.0))) / 100.0 + 0.70,
			(_coerce_float(bounds.get("max_z", 0.0)) - _coerce_float(bounds.get("min_z", 0.0))) / 100.0 + 0.70,
		)
		var obstacle_id := str(row.get("id", row.get("obstacle_id", "obstacle")))
		for point: Vector2 in points:
			if _segment_intersects_rect(camera_xz, point, rect):
				blocked_ids.append(obstacle_id)
				break
	blocked_ids.sort()
	return {"blocker_count": blocked_ids.size(), "blocked_ids": blocked_ids, "camera_xz": camera_xz, "target_xz": target_xz}


func _segment_intersects_rect(start: Vector2, end: Vector2, rect: Rect2) -> bool:
	# A focal point inside an authoring proxy is not itself an occlusion; only
	# geometry between the camera and the focal point should penalize a view.
	if rect.has_point(end):
		return false
	var direction := end - start
	var t_min := 0.0
	var t_max := 1.0
	for axis in [0, 1]:
		var origin := start.x if axis == 0 else start.y
		var delta := direction.x if axis == 0 else direction.y
		var minimum := rect.position.x if axis == 0 else rect.position.y
		var maximum := rect.end.x if axis == 0 else rect.end.y
		if is_zero_approx(delta):
			if origin < minimum or origin > maximum:
				return false
			continue
		var inverse := 1.0 / delta
		var t1 := (minimum - origin) * inverse
		var t2 := (maximum - origin) * inverse
		if t1 > t2:
			var swap := t1
			t1 = t2
			t2 = swap
		t_min = max(t_min, t1)
		t_max = min(t_max, t2)
		if t_min > t_max:
			return false
	return true


func _shortest_angle_delta(from_deg: float, to_deg: float) -> float:
	return fposmod(to_deg - from_deg + 540.0, 360.0) - 180.0


func _pitch_from_height(height: float, distance: float) -> float:
	var safe_distance: float = max(1.0, distance)
	var height_ratio: float = clamp(height / safe_distance, 0.05, 0.95)
	return clamp(-rad_to_deg(asin(height_ratio)), min_pitch, max_pitch)


func _height_from_pitch(pitch_deg: float, distance: float) -> float:
	var safe_distance: float = max(1.0, distance)
	var safe_pitch: float = clamp(pitch_deg, min_pitch, max_pitch)
	return clamp(sin(deg_to_rad(abs(safe_pitch))) * safe_distance, 2.0, 28.0)


func _scan_gameplay_obstacles(manifest: Dictionary = {}) -> void:
	_gameplay_obstacle_ids.clear()
	_obstacle_diagnostics.clear()
	var nodes: Array[Node] = []
	_collect_gameplay_obstacle_nodes(self, nodes)
	for node: Node in nodes:
		if not node.has_method("get_obstacle_authoring_info"):
			continue
		var info: Dictionary = node.call("get_obstacle_authoring_info") as Dictionary
		var obstacle_id: String = str(info.get("obstacle_id", "")).strip_edges()
		if obstacle_id == "":
			_obstacle_diagnostics["missing_id:%s" % str(node.name)] = "malformed_marker"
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
			_obstacle_diagnostics["scene_extra:%s" % str(scene_id)] = "presentation_metadata_extra"
	for server_id: String in server_ids:
		if not _gameplay_obstacle_ids.has(server_id):
			_obstacle_diagnostics["server_missing:%s" % server_id] = "presentation_marker_missing"
	_vision_obstacle_rows.clear()
	for row: Dictionary in _scene_gameplay_geometry_rows():
		if str(row.get("_kind", "")) == "obstacle":
			_vision_obstacle_rows.append(row)
	print("[ReplayArenaController] obstacle_diagnostics classification=presentation_metadata_only values=%s" % JSON.stringify(_obstacle_diagnostics))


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


func _refresh_debug_geometry_overlay(manifest: Dictionary = {}) -> void:
	var debug_root: Node3D = get_debug_root()
	if debug_root == null or not is_instance_valid(debug_root):
		return
	_debug_geometry_overlay_root = debug_root.get_node_or_null(NodePath("ServerGeometryOverlay")) as Node3D
	if _debug_geometry_overlay_root == null:
		_debug_geometry_overlay_root = Node3D.new()
		_debug_geometry_overlay_root.name = "ServerGeometryOverlay"
		debug_root.add_child(_debug_geometry_overlay_root)
	_clear_children(_debug_geometry_overlay_root)
	_debug_geometry_overlay_root.visible = debug_geometry_overlay_visible

	var rows: Array[Dictionary] = _scene_gameplay_geometry_rows()
	var obstacle_count: int = 0
	var water_count: int = 0
	var hazard_count: int = 0
	var cover_count: int = 0
	var search_count: int = 0
	for row: Dictionary in rows:
		var kind: String = str(row.get("_kind", ""))
		var zone_type: String = str(row.get("_zone_type", ""))
		if kind == "obstacle":
			obstacle_count += 1
			_draw_debug_shape(_debug_geometry_overlay_root, row, Color(1.0, 0.2, 0.12, 0.28), 0.08)
		elif zone_type == "water":
			water_count += 1
			_draw_debug_shape(_debug_geometry_overlay_root, row, Color(0.15, 0.45, 1.0, 0.22), 0.04)
		elif zone_type == "hazard":
			hazard_count += 1
			_draw_debug_shape(_debug_geometry_overlay_root, row, Color(1.0, 0.35, 0.05, 0.28), 0.06)
		elif zone_type == "cover":
			cover_count += 1
			_draw_debug_shape(_debug_geometry_overlay_root, row, Color(0.1, 0.85, 0.25, 0.20), 0.05)
		elif kind == "search_waypoint":
			search_count += 1
			_draw_debug_shape(_debug_geometry_overlay_root, row, Color(1.0, 1.0, 0.15, 0.35), 0.1)
	print("[ReplayArenaController] server_geometry_overlay source=scene_authoring_proxy obstacles=%d water=%d hazard=%d cover=%d search_waypoints=%d visible=%s manifest_has_geometry=%s" % [
		obstacle_count,
		water_count,
		hazard_count,
		cover_count,
		search_count,
		str(debug_geometry_overlay_visible),
		str(_server_obstacle_ids_from_manifest(manifest).size() > 0),
	])


func _scene_gameplay_geometry_rows() -> Array[Dictionary]:
	var rows: Array[Dictionary] = []
	var authoring_root: Node = _authoring_root_node()
	if authoring_root == null:
		return rows
	var nodes: Array[Node] = []
	_collect_marker_nodes(self, nodes)
	for node: Node in nodes:
		if not node.has_method("to_arena_json") or not node.has_method("get_arena_marker_kind"):
			continue
		var row: Dictionary = node.call("to_arena_json", authoring_root) as Dictionary
		if row.is_empty():
			continue
		row["_kind"] = str(node.call("get_arena_marker_kind"))
		rows.append(row)
	return rows


func _collect_marker_nodes(root: Node, out: Array[Node]) -> void:
	for child: Node in root.get_children():
		if child.has_method("get_arena_marker_kind") and child.has_method("to_arena_json"):
			out.append(child)
		_collect_marker_nodes(child, out)


func _authoring_root_node() -> Node:
	return get_node_or_null(NodePath("AuthoringRoot"))


func _draw_debug_shape(root: Node3D, row: Dictionary, color: Color, y_offset: float) -> void:
	var bounds: Dictionary = _debug_shape_bounds(row)
	if bounds.is_empty():
		return
	var min_x: float = _coerce_float(bounds.get("min_x", 0.0))
	var max_x: float = _coerce_float(bounds.get("max_x", 0.0))
	var min_z: float = _coerce_float(bounds.get("min_z", 0.0))
	var max_z: float = _coerce_float(bounds.get("max_z", 0.0))
	var mesh: BoxMesh = BoxMesh.new()
	mesh.size = Vector3(max(0.05, (max_x - min_x) / 100.0), 0.03, max(0.05, (max_z - min_z) / 100.0))
	var material: StandardMaterial3D = StandardMaterial3D.new()
	material.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	material.albedo_color = color
	material.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	mesh.material = material
	var instance: MeshInstance3D = MeshInstance3D.new()
	instance.name = "Debug_%s" % str(row.get("id", "shape"))
	instance.mesh = mesh
	instance.position = Vector3((min_x + max_x) / 200.0, y_offset, (min_z + max_z) / 200.0)
	root.add_child(instance)


func _debug_shape_bounds(row: Dictionary) -> Dictionary:
	match str(row.get("shape", "")):
		"rect":
			return {
				"min_x": _coerce_float(row.get("min_x", 0.0)),
				"max_x": _coerce_float(row.get("max_x", 0.0)),
				"min_z": _coerce_float(row.get("min_z", 0.0)),
				"max_z": _coerce_float(row.get("max_z", 0.0)),
			}
		"circle":
			var center_x: float = _coerce_float(row.get("center_x", 0.0))
			var center_z: float = _coerce_float(row.get("center_z", 0.0))
			var radius: float = max(1.0, _coerce_float(row.get("radius", row.get("radius_cm", 100.0))))
			return {
				"min_x": center_x - radius,
				"max_x": center_x + radius,
				"min_z": center_z - radius,
				"max_z": center_z + radius,
			}
		"segment":
			var x1: float = _coerce_float(row.get("x1", 0.0))
			var x2: float = _coerce_float(row.get("x2", 0.0))
			var z1: float = _coerce_float(row.get("z1", 0.0))
			var z2: float = _coerce_float(row.get("z2", 0.0))
			var half: float = max(1.0, _coerce_float(row.get("thickness_cm", 20.0)) * 0.5)
			return {
				"min_x": min(x1, x2) - half,
				"max_x": max(x1, x2) + half,
				"min_z": min(z1, z2) - half,
				"max_z": max(z1, z2) + half,
			}
	return {}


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
		if replay_width > scene_width + 1.0 and not _bounds_warning_emitted:
			push_warning("[ReplayArenaController] Replay bounds exceed scene authoring bounds; camera will frame merged bounds.")
			_bounds_warning_emitted = true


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
