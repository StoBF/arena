extends "res://scripts/combat_replay/ReplayArenaController.gd"

# The checked local copy of the canonical server JSON supplies all solid geometry.
# Every additional mesh is presentation-only; it has no physics body.
const AuthoringRootScript := preload("res://scripts/arena_authoring/ArenaAuthoringRoot.gd")
const ObstacleScript := preload("res://scripts/arena_authoring/ArenaGameplayObstacle.gd")
var _material_cache: Dictionary = {}
var _box_mesh_cache: Dictionary = {}
const CAMERA_MAX_TRANSLATION_M_PER_S := 14.0
const CAMERA_MAX_ROTATION_DEG_PER_S := 45.0
const CAMERA_MIN_HEIGHT_M := 6.25
var _camera_playback_active := false
var _camera_auto_goal: Dictionary = {}
var _camera_last_update_usec := 0
# Only player Arena handoffs enable this director; editor, Raid and legacy
# fixture cameras keep their existing full-map and free-look semantics.
var _arena_shot := ""
var _arena_default_lens := 0.0

func _ready() -> void:
	var validated: Dictionary = ArenaRegistryScript.new().load_local_arena_definition(arena_id)
	if not bool(validated.get("ok", false)):
		push_error("Cannot construct arena %s: %s" % [arena_id, str(validated.get("error", "invalid definition"))])
		return
	var definition: Dictionary = validated["definition"]
	_build_from_definition(definition)
	super._ready()

func set_world_bounds(_replay_bounds: Dictionary) -> void:
	# New maps use exact JSON bounds, not the historical replay extent union.
	# A large motion extent must not silently enlarge the visible floor.
	_scene_bounds_cm = _read_authoring_bounds_cm()
	_world_bounds_cm = _scene_bounds_cm.duplicate(true)
	_update_floor_from_bounds()
	fit_camera_to_arena_bounds()

func set_camera_playback_active(active: bool) -> void:
	_camera_playback_active = active
	_camera_last_update_usec = Time.get_ticks_usec()

func _refresh_camera() -> void:
	# Presentation camera may travel outside the arena; keep it above the
	# tallest generated perimeter geometry, including during manual zoom.
	camera_height = maxf(camera_height, CAMERA_MIN_HEIGHT_M)
	super._refresh_camera()

func fit_camera_to_arena_bounds() -> void:
	# Frame the entire authoritative playfield, including tall model heads,
	# in the actual replay subviewport. The historic fixed 32m limit crops the
	# near edge of the larger maps. This override applies only to new arenas.
	_camera_auto_goal.clear()
	_has_camera_focus = false
	# View from the service-entrance side so the Lair's outer vault-door
	# facade does not occlude the boss at its positive-X spawn.
	camera_angle = -45.0
	var bounds := _active_bounds()
	var min_x := float(bounds.get("min_x_cm", -1000.0)) / 100.0
	var max_x := float(bounds.get("max_x_cm", 1000.0)) / 100.0
	var min_z := float(bounds.get("min_z_cm", -1000.0)) / 100.0
	var max_z := float(bounds.get("max_z_cm", 1000.0)) / 100.0
	camera_distance = maxf(maxf(max_x - min_x, max_z - min_z), 15.0)
	for attempt in range(140):
		camera_height = clampf(camera_distance * 0.58, CAMERA_MIN_HEIGHT_M, 28.0)
		_refresh_camera()
		if _camera == null or not is_instance_valid(_camera):
			return
		var viewport_size := get_presentation_viewport_rect().size
		if viewport_size.x < 10.0 or viewport_size.y < 10.0:
			viewport_size = Vector2(900, 620)
		var safe_rect := _overview_safe_rect(viewport_size)
		var fits := true
		for x in [min_x, max_x]:
			for z in [min_z, max_z]:
				for y in [0.0, 4.0]:
					var point := Vector3(x, y, z)
					if _camera.is_position_behind(point) or not safe_rect.has_point(_camera.unproject_position(point)):
						fits = false
		if fits or camera_distance >= presentation_max_distance:
			break
		camera_distance += 0.5
	# Treat this pose as a valid existing focus so the first playback event is
	# smoothed instead of using the legacy no-previous-focus instant path.
	_camera_focus_position = get_arena_center()
	_has_camera_focus = true

func _overview_safe_rect(viewport_size: Vector2) -> Rect2:
	var left_edge := viewport_size.x * 0.08
	var right_edge := viewport_size.x * 0.92
	# The SubViewportContainer and HUD panels share ArenaSurface. Use their
	# actual laid-out rectangles, not a fixed pixel assumption.
	var viewport_container := get_viewport().get_parent() as Control
	var surface := viewport_container.get_parent() as Control if viewport_container != null else null
	if surface != null:
		var left_panel := surface.get_node_or_null("TeamAHealthPanel") as Control
		var right_panel := surface.get_node_or_null("TeamBHealthPanel") as Control
		if left_panel != null and left_panel.is_visible_in_tree():
			left_edge = maxf(left_edge, left_panel.get_global_rect().end.x - viewport_container.global_position.x + 8.0)
		if right_panel != null and right_panel.is_visible_in_tree():
			right_edge = minf(right_edge, right_panel.get_global_rect().position.x - viewport_container.global_position.x - 8.0)
	if right_edge <= left_edge:
		return Rect2(Vector2(viewport_size.x * 0.08, viewport_size.y * 0.08), viewport_size * 0.84)
	return Rect2(Vector2(left_edge, viewport_size.y * 0.08), Vector2(right_edge - left_edge, viewport_size.y * 0.84))

func is_arena_broadcast() -> bool:
	return _arena_shot != ""


func set_arena_shot(shot: String) -> void:
	if shot not in ["", "auto", "action", "overview", "manual"]:
		return
	if _arena_default_lens == 0.0:
		_arena_default_lens = presentation_fov_deg
	_arena_shot = shot
	# The player uses compact screen-space roster badges, not overlapping
	# billboard names. A closer lens retains the original obstacle height.
	presentation_labels_visible = false
	if shot in ["auto", "action"]:
		presentation_fov_deg = 36.0
	elif shot != "manual":
		presentation_fov_deg = _arena_default_lens
	_camera_auto_goal.clear()
	if shot == "overview":
		fit_camera_to_arena_bounds()


func _arena_subject_shot(bounds: Array, immediate: bool, focus: Dictionary) -> Dictionary:
	if _arena_shot in ["manual", "overview"]:
		return _last_presentation_frame
	# Keep both sides in frame during the approach. For ten fighters, include
	# the whole living formation until an explicit "Action" camera is chosen.
	var subjects: Array = bounds if _arena_shot == "action" else focus.get("living_bounds", bounds)
	if subjects.is_empty():
		subjects = bounds
	if subjects.is_empty():
		return {}
	var area: AABB = subjects[0]
	for i in range(1, subjects.size()):
		area = area.merge(subjects[i])
	var midpoint := area.get_center()
	var screen_size := get_presentation_viewport_rect().size
	if screen_size.x < 10.0 or screen_size.y < 10.0:
		screen_size = Vector2(900, 620)
	var safe_aspect := _overview_safe_rect(screen_size).size.x / screen_size.y
	# The sides spawn along X. A fixed side-on axis avoids yaw oscillation as
	# initiative changes; a little elevation reveals opponents stacked in depth.
	var yaw := 0.0
	var depth := area.size.z * 0.5
	var half_width := area.size.x * 0.5 + 0.32
	var half_height := area.size.y * 0.5 + depth * 0.72 + 0.34
	var aperture := tan(deg_to_rad(presentation_fov_deg * 0.5))
	if subjects.size() <= 2:
		# In a duel the cards occupy only the top corners, not the whole
		# screen height; the central contact can use more horizontal space.
		safe_aspect = maxf(safe_aspect, 0.72 * screen_size.x / screen_size.y)
	var radius := maxf(half_width / maxf(safe_aspect, 0.25), half_height / 0.78) / aperture + depth
	# Frustum depth is measured along the inclined lens, not in the XZ
	# plane. Reusing the radius for both had overestimated the subject fit.
	var distance := clampf(radius / sqrt(1.0 + 0.8 * 0.8), min_distance, presentation_max_distance)
	var height := clampf(distance * 0.8, CAMERA_MIN_HEIGHT_M, 28.0)
	_camera_auto_goal = {"angle":yaw, "distance":distance, "height":height, "focus":midpoint}
	if immediate or not _has_camera_focus:
		camera_distance = distance
		camera_height = height
		camera_angle = yaw
		_camera_focus_position = midpoint
		_has_camera_focus = true
		_refresh_camera()
	_last_presentation_frame = {"distance":distance, "target":midpoint}
	_presentation_readability_diagnostics = {"mode":"ARENA_" + _arena_shot.to_upper(),
		"subject_count":subjects.size(), "camera_target":midpoint, "camera_distance":camera_distance,
		"camera_yaw_deg":camera_angle, "camera_global_position":_camera.global_position}
	return _last_presentation_frame


func zoom_camera(delta_distance: float) -> void:
	if _arena_shot != "":
		set_arena_shot("manual")
	# The complete overview may require more than the legacy 32m max.
	# Keep manual zoom continuous from that pose instead of snapping to 32m.
	camera_distance = clampf(camera_distance + delta_distance, min_distance, presentation_max_distance)
	camera_height = _height_from_pitch(_camera_pitch_deg, camera_distance)
	_refresh_camera()

func frame_combatants(bounds: Array, immediate: bool = true, focus: Dictionary = {}) -> Dictionary:
	if _arena_shot != "" and is_instance_valid(_camera):
		return _arena_subject_shot(bounds, immediate, focus)
	# The legacy focus director can request a 90-degree yaw and an overview
	# distance in a single event. Calculate that target with the existing
	# readability rules, but apply it gradually on replay frames.
	var previous_angle: float = camera_angle
	var previous_distance: float = camera_distance
	var previous_height: float = camera_height
	var previous_focus: Vector3 = _camera_focus_position
	var previous_has_focus: bool = _has_camera_focus
	var camera_valid := _camera != null and is_instance_valid(_camera)
	var previous_transform := _camera.global_transform if camera_valid else Transform3D.IDENTITY
	if immediate:
		fit_camera_to_arena_bounds()
		return {"mode": "canonical_overview"}
	var result: Dictionary = super.frame_combatants(bounds, immediate, focus)
	if immediate or not previous_has_focus or not camera_valid:
		_camera_auto_goal.clear()
		camera_height = maxf(camera_height, CAMERA_MIN_HEIGHT_M)
		_refresh_camera()
		return result
	var wanted_angle := camera_angle
	if not _camera_auto_goal.is_empty() and absf(_shortest_angle_delta(previous_angle, float(_camera_auto_goal.get("angle", previous_angle)))) > 0.5:
		# Hold an in-progress turn instead of choosing a different side every tick.
		wanted_angle = float(_camera_auto_goal["angle"])
	_camera_auto_goal = {"angle": wanted_angle, "distance": camera_distance,
		"height": maxf(camera_height, CAMERA_MIN_HEIGHT_M), "focus": _camera_focus_position}
	camera_angle = previous_angle
	camera_distance = previous_distance
	camera_height = maxf(previous_height, CAMERA_MIN_HEIGHT_M)
	_camera_focus_position = previous_focus
	_has_camera_focus = previous_has_focus
	# super updated the camera synchronously; restore its exact visible pose
	# before the next draw, including when many events occur in one frame.
	_camera.global_transform = previous_transform
	return result

func _process(delta: float) -> void:
	# Godot's smoothed frame delta can exceed the actual time between two
	# rendered frames after a stall. Limit travel by monotonic wall time too.
	var now_usec := Time.get_ticks_usec()
	var real_delta := maxf(0.0, float(now_usec - _camera_last_update_usec) / 1000000.0) if _camera_last_update_usec > 0 else 0.0
	_camera_last_update_usec = now_usec
	if not _camera_playback_active or _camera_auto_goal.is_empty() or _camera == null or not is_instance_valid(_camera):
		return
	# Also cap each rendered step: a long stall followed by a quick frame must
	# not become a large visible jump even if wall-clock scheduling shifts.
	var step := clampf(minf(delta, real_delta), 0.0, 1.0 / 60.0)
	if step <= 0.0:
		return
	var previous := _camera.global_transform
	var angle_delta := _shortest_angle_delta(camera_angle, float(_camera_auto_goal["angle"]))
	camera_angle += clampf(angle_delta, -CAMERA_MAX_ROTATION_DEG_PER_S * step, CAMERA_MAX_ROTATION_DEG_PER_S * step)
	camera_distance = move_toward(camera_distance, float(_camera_auto_goal["distance"]), 8.0 * step)
	camera_height = maxf(CAMERA_MIN_HEIGHT_M, move_toward(camera_height, float(_camera_auto_goal["height"]), 6.0 * step))
	_camera_focus_position = _camera_focus_position.move_toward(_camera_auto_goal["focus"], 5.0 * step)
	_refresh_camera()
	var requested := _camera.global_transform
	# All authored obstacles are <= 1.8m and perimeter scenery <= 5.6m.
	# Maintain the camera above those heights throughout the bounded transition.
	var safe_position := previous.origin.move_toward(requested.origin, CAMERA_MAX_TRANSLATION_M_PER_S * step)
	safe_position.y = maxf(CAMERA_MIN_HEIGHT_M, safe_position.y)
	var old_rotation := previous.basis.get_rotation_quaternion()
	# The position may lag far behind the requested orbit because it has its
	# own travel bound. Aim from that actual position: rotating toward the
	# requested pose instead can turn the lens away from the arena for seconds.
	var aimed := Transform3D(previous.basis, safe_position)
	var aim_direction := _camera_focus_position - safe_position
	if aim_direction.length_squared() > 0.000001:
		var aim_up := Vector3.UP
		if absf(aim_direction.normalized().dot(aim_up)) > 0.999:
			# An interpolated position may pass directly above its focus. Keep a
			# valid, continuous up reference instead of a collinear look-at basis.
			aim_up = previous.basis.y
			if absf(aim_direction.normalized().dot(aim_up)) > 0.999:
				aim_up = previous.basis.x
		aimed = aimed.looking_at(_camera_focus_position, aim_up)
	var new_rotation := aimed.basis.get_rotation_quaternion()
	var rotation_distance := old_rotation.angle_to(new_rotation)
	var fraction := 1.0 if rotation_distance <= 0.000001 else minf(1.0, deg_to_rad(CAMERA_MAX_ROTATION_DEG_PER_S) * step / rotation_distance)
	_camera.global_transform = Transform3D(Basis(old_rotation.slerp(new_rotation, fraction)).orthonormalized(), safe_position)
	_presentation_readability_diagnostics["camera_yaw_deg"] = camera_angle
	_presentation_readability_diagnostics["camera_distance"] = camera_distance
	_presentation_readability_diagnostics["camera_global_position"] = safe_position

func _build_from_definition(definition: Dictionary) -> void:
	var bounds: Dictionary = definition["bounds"]
	var root := Node3D.new()
	root.name = "AuthoringRoot"
	root.set_script(AuthoringRootScript)
	root.set("arena_id", arena_id)
	for axis in ["min_x", "max_x", "min_z", "max_z"]:
		root.set("bounds_%s_cm" % axis, int(bounds[axis]))
	add_child(root)
	var markers := Node3D.new()
	markers.name = "CanonicalObstacleMarkers"
	add_child(markers)
	var blocker_color := Color(0.17, 0.22, 0.25)
	var floor_color := Color(0.11, 0.15, 0.18)
	var accent_color := Color(0.06, 0.48, 0.57)
	if arena_id == "relay_station_v1":
		blocker_color = Color(0.19, 0.20, 0.18)
		floor_color = Color(0.12, 0.14, 0.14)
		accent_color = Color(0.59, 0.34, 0.10)
	elif arena_id == "vault_warden_lair_v1":
		blocker_color = Color(0.12, 0.13, 0.15)
		floor_color = Color(0.105, 0.115, 0.13)
		accent_color = Color(0.04, 0.48, 0.47)
	get_node("Visuals/Floor").material_override = _floor_material(floor_color)
	var solids := Node3D.new()
	solids.name = "CanonicalSolidVisuals"
	get_node("Visuals").add_child(solids)
	var detail := Node3D.new()
	detail.name = "CanonicalSolidDetailNonBlocking"
	get_node("Visuals").add_child(detail)
	expected_server_obstacle_ids.clear()
	for item: Dictionary in definition.get("obstacles", []):
		if str(item.get("shape", "")) != "rect" or not item.get("tags", []).has("blocking"):
			push_error("Unsupported canonical solid on %s" % arena_id)
			continue
		var x0 := float(item["min_x"])
		var x1 := float(item["max_x"])
		var z0 := float(item["min_z"])
		var z1 := float(item["max_z"])
		var center := Vector3((x0 + x1) / 200.0, 0.0, (z0 + z1) / 200.0)
		var height := 0.30 if arena_id == "signal_ring_v1" else 1.8
		var visual := _box(str(item["id"]), Vector3((x1 - x0) / 100.0, height, (z1 - z0) / 100.0), center + Vector3(0, height / 2.0, 0), blocker_color)
		solids.add_child(visual)
		visual.set_meta("gameplay_geometry", "blocking; derived from canonical arena JSON")
		# Trim remains entirely inside the solid footprint; it is visual only.
		var trim := _box("EdgeTrim", Vector3((x1 - x0) / 100.0 * 0.9, 0.055, (z1 - z0) / 100.0 * 0.9), center + Vector3(0, height + 0.03, 0), accent_color.darkened(0.45))
		solids.add_child(trim)
		_dress_canonical_solid(detail, center, (x1 - x0) / 100.0, (z1 - z0) / 100.0, height, accent_color)
		var marker := Node3D.new()
		marker.set_script(ObstacleScript)
		marker.name = "Marker_%s" % str(item["id"])
		marker.set("obstacle_id", str(item["id"]))
		marker.set("shape", "rect")
		marker.set("size_cm", Vector2i(int(x1 - x0), int(z1 - z0)))
		var tags: Array[String] = []
		for tag: Variant in item.get("tags", []):
			tags.append(str(tag))
		marker.set("tags", tags)
		markers.add_child(marker)
		marker.position = center
		expected_server_obstacle_ids.append(str(item["id"]))
	_build_spawns(definition)
	_build_perimeter_decoration(bounds, accent_color)

func _dress_canonical_solid(parent: Node3D, center: Vector3, width: float, depth: float, height: float, accent: Color) -> void:
	# All detailing is on or within the visible canonical solid footprint.
	# It has no body, collision, navigation, selection or combat semantics.
	if arena_id == "signal_ring_v1":
		for offset in [-0.30, 0.30]:
			parent.add_child(_box("TraversalMarker", Vector3(width * 0.62, 0.025, 0.035), center + Vector3(0, height + 0.065, depth * offset), accent.darkened(0.2)))
	elif arena_id == "relay_station_v1":
		for offset in [-0.28, 0.0, 0.28]:
			parent.add_child(_box("RelayCasingRib", Vector3(width * 0.06, height * 0.84, 0.035), center + Vector3(width * offset, height * 0.43, -depth / 2.0 + 0.02), Color(0.40, 0.38, 0.31)))
		parent.add_child(_box("RelayIndicator", Vector3(width * 0.56, 0.06, 0.035), center + Vector3(0, height * 0.72, -depth / 2.0 + 0.02), accent.darkened(0.22)))
	else:
		for offset in [-0.32, 0.32]:
			parent.add_child(_box("BasaltButtressSeam", Vector3(width * 0.07, height * 0.82, 0.035), center + Vector3(width * offset, height * 0.43, -depth / 2.0 + 0.02), Color(0.34, 0.31, 0.27)))
		parent.add_child(_box("BasaltCap", Vector3(width * 0.68, 0.035, depth * 0.72), center + Vector3(0, height + 0.075, 0), Color(0.27, 0.27, 0.27)))

func _build_spawns(definition: Dictionary) -> void:
	for zone: Dictionary in definition.get("spawn_zones", []):
		var side := str(zone.get("team", "A")).to_upper()
		var spawn_root := get_node("SpawnPoints/Team%s" % side)
		var center_x := (float(zone["min_x"]) + float(zone["max_x"])) / 200.0
		var center_z := (float(zone["min_z"]) + float(zone["max_z"])) / 200.0
		var spread: int = max(80, min(180, int((int(zone["max_z"]) - int(zone["min_z"])) / 5)))
		var offsets := [0, -1, 1, -2, 2]
		for i in range(5):
			var marker := Marker3D.new()
			marker.name = "Slot_%d" % i
			spawn_root.add_child(marker)
			marker.position = Vector3(center_x, 0, center_z + float(offsets[i] * spread) / 100.0)

func _build_perimeter_decoration(bounds: Dictionary, accent: Color) -> void:
	var decor := Node3D.new()
	decor.name = "DecorationNonBlocking"
	decor.set_meta("gameplay_geometry", "decorative only; no physics or server collision")
	get_node("Visuals").add_child(decor)
	var xmin := float(bounds["min_x"]) / 100.0
	var xmax := float(bounds["max_x"]) / 100.0
	var zmin := float(bounds["min_z"]) / 100.0
	var zmax := float(bounds["max_z"]) / 100.0
	var wall_color := Color(0.12, 0.15, 0.18) if arena_id != "vault_warden_lair_v1" else Color(0.10, 0.10, 0.12)
	# Raised walls sit outside the authoritative bounds. The thin inner lines
	# mark the exact allowed boundary and never obstruct the playing surface.
	for z in [zmin - 0.17, zmax + 0.17]:
		decor.add_child(_box("BoundaryWall", Vector3(xmax - xmin + 0.7, 1.0, 0.3), Vector3((xmin + xmax) / 2.0, 0.5, z), wall_color))
		decor.add_child(_box("BoundaryLight", Vector3(xmax - xmin, 0.025, 0.06), Vector3((xmin + xmax) / 2.0, 0.03, z + (0.2 if z < 0 else -0.2)), accent))
	for x in [xmin - 0.17, xmax + 0.17]:
		decor.add_child(_box("EndWall", Vector3(0.3, 1.0, zmax - zmin), Vector3(x, 0.5, (zmin + zmax) / 2.0), wall_color))
	if arena_id == "vault_warden_lair_v1":
		# Circular sealed door and service tunnel are outside the playable box.
		decor.add_child(_disc("SealedVaultDoor", 2.7, 0.35, Vector3(xmax + 0.33, 2.8, 0), Color(0.23, 0.23, 0.24)))
		decor.add_child(_disc("DoorInnerPlate", 1.95, 0.16, Vector3(xmax + 0.10, 2.8, 0), Color(0.31, 0.28, 0.24)))
		decor.add_child(_disc("DormantChargingRecess", 0.60, 0.06, Vector3(xmax + 0.04, 2.8, 0), accent.darkened(0.35)))
		decor.add_child(_disc("DoorOuterPlate", 1.95, 0.16, Vector3(xmax + 0.56, 2.8, 0), Color(0.31, 0.28, 0.24)))
		decor.add_child(_disc("DoorOuterRecess", 0.60, 0.12, Vector3(xmax + 0.68, 2.8, 0), accent.darkened(0.35)))
		var vault_ring := _ring("VaultSealRing", 2.35, 0.09, Vector3(xmax + 0.02, 2.8, 0), accent.darkened(0.12))
		vault_ring.rotation_degrees.z = 90
		decor.add_child(vault_ring)
		var vault_rim := _ring("VaultSealOuterRim", 2.65, 0.10, Vector3(xmax + 0.01, 2.8, 0), Color(0.32, 0.27, 0.20))
		vault_rim.rotation_degrees.z = 90
		decor.add_child(vault_rim)
		for z in [-6.0, 6.0]:
			for x in [-9.0, -4.5, 0.0, 4.5, 9.0]:
				var wall_z := zmin - 0.34 if z < 0 else zmax + 0.34
				decor.add_child(_box("BasaltWallPier", Vector3(1.2, 2.6, 0.5), Vector3(x, 1.3, wall_z), Color(0.16, 0.16, 0.18)))
		for z in [-3.2, 3.2]:
			decor.add_child(_box("ServiceTunnelSupport", Vector3(3.0, 3.5, 0.45), Vector3(xmin - 1.7, 1.75, z), Color(0.18, 0.19, 0.20)))
		decor.add_child(_box("ServiceTunnelLintel", Vector3(3.0, 0.4, 6.8), Vector3(xmin - 1.7, 3.5, 0), Color(0.18, 0.19, 0.20)))
		# Irregular basalt facade rises behind the far walls, outside the field.
		for x in [-11.5, -8.5, -5.5, -2.5, 0.5, 3.5, 6.5, 9.5, 12.5]:
			var column := _box("BasaltColumn", Vector3(2.7, 3.8, 1.0), Vector3(x, 1.9, zmin - 0.9), Color(0.15, 0.15, 0.17))
			decor.add_child(column)
			decor.add_child(_box("ChiseledStoneBand", Vector3(2.4, 0.15, 0.10), Vector3(x, 2.2, zmin - 0.35), Color(0.29, 0.28, 0.27)))
			decor.add_child(_box("VaultCyanConduit", Vector3(2.0, 0.05, 0.08), Vector3(x, 0.40, zmin - 0.34), accent.darkened(0.2)))
		for z in [-5.4, 5.4]:
			decor.add_child(_box("DoorBasaltButtress", Vector3(0.8, 5.0, 2.0), Vector3(xmax + 0.55, 2.5, z), Color(0.17, 0.17, 0.19)))
		decor.add_child(_box("VaultDoorLintel", Vector3(0.8, 0.7, 12.8), Vector3(xmax + 0.55, 5.25, 0), Color(0.21, 0.20, 0.20)))
		for z in [-2.7, 2.7]:
			decor.add_child(_box("ServiceTunnelUpright", Vector3(0.45, 3.8, 0.5), Vector3(xmin - 0.35, 1.9, z), Color(0.29, 0.27, 0.24)))
		decor.add_child(_box("ServiceTunnelFrontArch", Vector3(0.45, 0.45, 5.8), Vector3(xmin - 0.35, 3.8, 0), Color(0.29, 0.27, 0.24)))
		# The recessed entry is a dark, noninteractive facade outside the field.
		decor.add_child(_box("EntryShadow", Vector3(0.07, 3.1, 4.9), Vector3(xmin - 2.7, 1.55, 0), Color(0.035, 0.045, 0.05)))
		for z in [-2.45, 2.45]:
			decor.add_child(_box("EntryWarmLamp", Vector3(0.09, 1.2, 0.08), Vector3(xmin - 2.64, 1.7, z), Color(0.55, 0.33, 0.12)))
	elif arena_id == "relay_station_v1":
		for z in [zmin - 0.45, zmax + 0.45]:
			decor.add_child(_box("UpperRelayConduit", Vector3(xmax - xmin, 0.18, 0.18), Vector3(0, 3.2, z), accent))
		for x in [-12.0, -6.0, 0.0, 6.0, 12.0]:
			for z in [zmin - 0.4, zmax + 0.4]:
				decor.add_child(_box("RelayRib", Vector3(0.35, 3.0, 0.5), Vector3(x, 1.5, z), Color(0.35, 0.32, 0.25)))
		for x in [-13.5, -9.0, -4.5, 0.0, 4.5, 9.0, 13.5]:
			decor.add_child(_box("IndustrialWallPanel", Vector3(4.0, 3.2, 0.6), Vector3(x, 1.6, zmin - 0.8), Color(0.19, 0.21, 0.21)))
			decor.add_child(_box("PanelWarningBand", Vector3(3.0, 0.18, 0.12), Vector3(x, 2.4, zmin - 0.43), Color(0.68, 0.42, 0.12)))
			for level in [0.7, 1.0, 1.3]:
				decor.add_child(_box("PanelVent", Vector3(2.0, 0.09, 0.12), Vector3(x, level, zmin - 0.43), Color(0.10, 0.12, 0.12)))
		for x in [-11.0, 0.0, 11.0]:
			decor.add_child(_box("GantryPost", Vector3(0.5, 5.0, 0.6), Vector3(x, 2.5, zmin - 1.25), Color(0.39, 0.35, 0.28)))
		decor.add_child(_box("GantryBeam", Vector3(24.0, 0.5, 0.7), Vector3(0, 5.0, zmin - 1.25), Color(0.39, 0.35, 0.28)))
		# Braces and remote ductwork sit behind the long wall; no walkway
		# extends over the simulation area or across the camera's view.
		for x in [-10.0, -5.0, 0.0, 5.0, 10.0]:
			for tilt in [-1.0, 1.0]:
				var brace := _box("GantryDiagonalBrace", Vector3(0.14, 2.6, 0.16), Vector3(x + tilt * 0.55, 3.6, zmin - 1.34), Color(0.30, 0.29, 0.24))
				brace.rotation_degrees.z = tilt * 28.0
				decor.add_child(brace)
		for y in [1.6, 2.0, 2.4]:
			decor.add_child(_box("RemoteDuct", Vector3(26.0, 0.13, 0.14), Vector3(0, y, zmin - 1.5), Color(0.16, 0.20, 0.20)))
	else:
		for x in [-8.5, 8.5]:
			decor.add_child(_box("OrbitalSignalMast", Vector3(0.25, 2.6, 0.25), Vector3(x, 1.3, zmin - 0.35), accent))
		for z in [zmin - 0.4, zmax + 0.4]:
			for x in [-7.0, -3.5, 0.0, 3.5, 7.0]:
				decor.add_child(_box("DeckBulkhead", Vector3(2.8, 0.8, 0.35), Vector3(x, 0.4, z), Color(0.24, 0.31, 0.36)))
		# Keep the distant masts outside the two authored board sightlines.
		for x in [-8.5, 8.5]:
			decor.add_child(_box("AntennaPedestal", Vector3(1.8, 1.2, 1.6), Vector3(x, 0.6, zmin - 1.3), Color(0.24, 0.29, 0.33)))
			decor.add_child(_box("SignalAntenna", Vector3(0.22, 4.5, 0.22), Vector3(x, 3.0, zmin - 1.3), Color(0.41, 0.48, 0.52)))
			decor.add_child(_disc("AntennaDish", 0.9, 0.12, Vector3(x, 4.5, zmin - 1.3), accent.darkened(0.4)))
		for x in [-7.0, -3.5, 0.0, 3.5, 7.0]:
			decor.add_child(_box("OrbitalEquipment", Vector3(2.8, 1.5, 0.8), Vector3(x, 0.75, zmin - 1.2), Color(0.18, 0.24, 0.29)))
			decor.add_child(_box("EquipmentStatus", Vector3(1.8, 0.09, 0.08), Vector3(x, 1.12, zmin - 0.75), accent.darkened(0.2)))
		# A distant orbital arc reads as scenery, entirely beyond the wall.
		var horizon := _ring("DistantOrbitalHorizon", 8.4, 0.10, Vector3(0, -3.7, zmin - 5.0), Color(0.11, 0.28, 0.34))
		horizon.rotation_degrees.x = 90
		decor.add_child(horizon)
		var orbit := _ring("DistantOrbitalRim", 7.8, 0.04, Vector3(0, -3.7, zmin - 5.05), Color(0.18, 0.36, 0.39))
		orbit.rotation_degrees.x = 90
		decor.add_child(orbit)
		for x in [-8.0, -4.0, 0.0, 4.0, 8.0]:
			decor.add_child(_box("DistantDockLight", Vector3(0.28, 0.06, 0.06), Vector3(x, 3.5 + absf(x) * 0.08, zmin - 4.95), accent.darkened(0.25)))

func _floor_material(base: Color) -> ShaderMaterial:
	var shader := Shader.new()
	shader.code = """shader_type spatial;
uniform vec4 base_color : source_color = vec4(0.2, 0.2, 0.2, 1.0);
uniform float cells_x = 12.0;
uniform float cells_y = 10.0;
uniform bool show_service_lane = false;
uniform sampler2D warden_floor : source_color, repeat_enable, filter_linear_mipmap;
void fragment() {
    vec2 tile = UV * vec2(cells_x, cells_y);
    vec2 edge = min(fract(tile), vec2(1.0) - fract(tile));
    float seams = 1.0 - smoothstep(0.012, 0.035, min(edge.x, edge.y));
    float panels = mod(floor(tile.x) + floor(tile.y), 2.0);
    // Static etched plating detail is a material only, never authored geometry.
    float grain = fract(sin(dot(floor(UV * vec2(1300.0, 1100.0)), vec2(12.9898, 78.233))) * 43758.5453);
    vec2 inset = abs(fract(tile) - vec2(0.5));
    float inset_border = (1.0 - smoothstep(0.003, 0.012, abs(max(inset.x, inset.y) - 0.40))) * 0.055;
    vec3 floor_color = base_color.rgb * (0.94 + panels * 0.05 - seams * 0.28 - inset_border + (grain - 0.5) * 0.025);
    if (show_service_lane) {
        // A static generated albedo adds stone detail without affecting
        // positions, occlusion, physics, or the replay event stream.
        floor_color = mix(floor_color, texture(warden_floor, UV * vec2(2.8, 2.4)).rgb * 0.65, 0.78);
    }
    if (show_service_lane && UV.x < 0.24 && abs(UV.y - 0.5) < 0.19) {
        float rail = 1.0 - smoothstep(0.005, 0.012, abs(abs(UV.y - 0.5) - 0.17));
        floor_color = mix(floor_color * 1.25, vec3(0.10, 0.46, 0.45), rail);
    }
    if (show_service_lane) {
        // The dormant vault charging seal is painted on the floor and has
        // no collision, elevation or special relationship to boss mechanics.
        vec2 seal = (UV - vec2(0.86, 0.5)) * vec2(1.17, 1.0);
        float radius = length(seal);
        float ring = 1.0 - smoothstep(0.003, 0.007, abs(radius - 0.075));
        float inner_ring = 1.0 - smoothstep(0.003, 0.007, abs(radius - 0.055));
        floor_color = mix(floor_color, vec3(0.10, 0.31, 0.32), max(ring, inner_ring) * 0.7);
    }
    ALBEDO = floor_color;
    ROUGHNESS = 0.88;
}
"""
	var material := ShaderMaterial.new()
	material.shader = shader
	material.set_shader_parameter("base_color", base)
	material.set_shader_parameter("show_service_lane", arena_id == "vault_warden_lair_v1")
	if arena_id == "vault_warden_lair_v1":
		material.set_shader_parameter("warden_floor", load("res://assets/arena_materials/warden_floor_generated.png"))
	return material

func _disc(label: String, radius: float, depth: float, pos: Vector3, color: Color) -> MeshInstance3D:
	var node := MeshInstance3D.new()
	node.name = label
	var mesh := CylinderMesh.new()
	mesh.top_radius = radius
	mesh.bottom_radius = radius
	mesh.height = depth
	mesh.radial_segments = 32
	mesh.material = _material(color)
	node.mesh = mesh
	node.rotation_degrees = Vector3(0, 0, 90)
	node.position = pos
	return node

func _ring(label: String, radius: float, width: float, pos: Vector3, color: Color) -> MeshInstance3D:
	var node := MeshInstance3D.new()
	node.name = label
	var mesh := TorusMesh.new()
	mesh.inner_radius = radius - width
	mesh.outer_radius = radius
	mesh.rings = 48
	mesh.ring_segments = 8
	mesh.material = _material(color)
	node.mesh = mesh
	node.position = pos
	return node

func _material(color: Color) -> StandardMaterial3D:
	var key := color.to_html()
	if _material_cache.has(key):
		return _material_cache[key]
	var mat := StandardMaterial3D.new()
	mat.albedo_color = color
	mat.roughness = 0.8
	_material_cache[key] = mat
	return mat

func _box(label: String, size: Vector3, position_value: Vector3, color: Color) -> MeshInstance3D:
	var node := MeshInstance3D.new()
	node.name = label
	var key := "%s:%s" % [str(size), color.to_html()]
	var mesh: BoxMesh = _box_mesh_cache.get(key)
	if mesh == null:
		mesh = BoxMesh.new()
		mesh.size = size
		mesh.material = _material(color)
		_box_mesh_cache[key] = mesh
	node.mesh = mesh
	node.position = position_value
	return node
