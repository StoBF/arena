@tool
extends RefCounted

const PENDING_CHECKSUM := "sha256:0000000000000000000000000000000000000000000000000000000000000000"
const ArenaGameplayContractScript := preload("res://scripts/arena_authoring/ArenaGameplayContract.gd")


func export_arena(root: Node) -> Dictionary:
	if root == null:
		return {"ok": false, "error": "Missing ArenaAuthoringRoot."}

	var definition: Dictionary = ArenaGameplayContractScript.new().finalize_definition(_build_definition(root))
	var warnings: Array[String] = _build_warnings(definition, root)
	var json_text: String = JSON.stringify(definition, "\t", false, true)
	var export_path: String = str(root.get("export_server_json_path"))
	var absolute_path: String = _resolve_output_path(export_path)
	if absolute_path.strip_edges() == "":
		return {"ok": false, "error": "Export path is empty."}
	var err: int = _write_text(absolute_path, json_text)
	if err != OK:
		return {"ok": false, "error": "Failed to write %s err=%d" % [absolute_path, err]}

	var generated_path: String = _resolve_output_path("res://generated/arenas/%s.json" % str(root.get("arena_id")))
	var generated_err: int = _write_text(generated_path, json_text)

	return {
		"ok": true,
		"path": absolute_path,
		"generated_path": generated_path if generated_err == OK else "",
		"arena_id": str(definition.get("arena_id", "")),
		"arena_version": int(definition.get("arena_version", 0)),
		"bounds": _as_dictionary(definition.get("bounds", {})),
		"spawn_zones": _as_array(definition.get("spawn_zones", [])).size(),
		"obstacles": _as_array(definition.get("obstacles", [])).size(),
		"blocking_obstacles": _count_obstacles_with_tag(_as_array(definition.get("obstacles", [])), "blocking"),
		"vision_blocking_obstacles": _count_obstacles_with_tag(_as_array(definition.get("obstacles", [])), "vision_blocking"),
		"terrain_zones": _as_array(definition.get("terrain_zones", [])).size(),
		"cover_zones": _as_array(definition.get("cover_zones", [])).size(),
		"elevation_zones": _as_array(definition.get("elevation_zones", [])).size(),
		"water_zones": _as_array(definition.get("water_zones", [])).size(),
		"hazard_zones": _as_array(definition.get("hazard_zones", [])).size(),
		"jumpable_barriers": _as_array(definition.get("jumpable_barriers", [])).size(),
		"search_waypoints": _as_array(definition.get("search_waypoints", [])).size(),
		"zone_count": _as_array(definition.get("terrain_zones", [])).size()
			+ _as_array(definition.get("cover_zones", [])).size()
			+ _as_array(definition.get("elevation_zones", [])).size()
			+ _as_array(definition.get("water_zones", [])).size()
			+ _as_array(definition.get("hazard_zones", [])).size()
			+ _as_array(definition.get("search_waypoints", [])).size(),
		"checksum": str(definition.get("checksum", "")),
		"checksum_status": "computed",
		"warnings": warnings,
	}


func _build_definition(root: Node) -> Dictionary:
	var markers: Array[Node] = []
	_collect_marker_nodes(_arena_root_node(root), markers)

	var spawn_zones: Array[Dictionary] = []
	var obstacles: Array[Dictionary] = []
	var terrain_zones: Array[Dictionary] = []
	var cover_zones: Array[Dictionary] = []
	var elevation_zones: Array[Dictionary] = []
	var water_zones: Array[Dictionary] = []
	var hazard_zones: Array[Dictionary] = []
	var jumpable_barriers: Array[Dictionary] = []
	var search_waypoints: Array[Dictionary] = []

	for marker: Node in markers:
		var exported: Dictionary = marker.call("to_arena_json", root) as Dictionary
		if exported.is_empty():
			continue
		match str(marker.call("get_arena_marker_kind")):
			"spawn_zone":
				spawn_zones.append(exported)
			"obstacle":
				obstacles.append(exported)
			"terrain_zone":
				match str(exported.get("_zone_type", "terrain")):
					"cover":
						exported.erase("_zone_type")
						cover_zones.append(exported)
					"elevation":
						exported.erase("_zone_type")
						elevation_zones.append(exported)
					"water":
						exported.erase("_zone_type")
						water_zones.append(exported)
					"hazard":
						exported.erase("_zone_type")
						hazard_zones.append(exported)
					_:
						exported.erase("_zone_type")
						terrain_zones.append(exported)
			"jumpable_barrier":
				jumpable_barriers.append(exported)
			"search_waypoint":
				search_waypoints.append(exported)

	_sort_by_id(spawn_zones)
	_sort_by_id(obstacles)
	_sort_by_id(terrain_zones)
	_sort_by_id(cover_zones)
	_sort_by_id(elevation_zones)
	_sort_by_id(water_zones)
	_sort_by_id(hazard_zones)
	_sort_by_id(jumpable_barriers)
	_sort_by_id(search_waypoints)

	return {
		"arena_id": str(root.get("arena_id")),
		"arena_version": int(root.get("arena_version")),
		"checksum": PENDING_CHECKSUM,
		"units": str(root.get("units")),
		"bounds": {
			"min_x": int(root.get("bounds_min_x_cm")),
			"max_x": int(root.get("bounds_max_x_cm")),
			"min_z": int(root.get("bounds_min_z_cm")),
			"max_z": int(root.get("bounds_max_z_cm")),
		},
		"spawn_zones": spawn_zones,
		"obstacles": obstacles,
		"terrain_zones": terrain_zones,
		"cover_zones": cover_zones,
		"elevation_zones": elevation_zones,
		"water_zones": water_zones,
		"hazard_zones": hazard_zones,
		"jumpable_barriers": jumpable_barriers,
		"search_waypoints": search_waypoints,
		"client_metadata": {
			"godot_scene": str(_arena_root_node(root).scene_file_path),
			"authoring_source": "godot",
			"checksum_note": "Run Server/scripts/update_arena_checksum.py after export.",
		},
	}


func _collect_marker_nodes(root: Node, out: Array[Node]) -> void:
	for child: Node in root.get_children():
		if child.has_method("get_arena_marker_kind") and child.has_method("to_arena_json"):
			out.append(child)
		_collect_marker_nodes(child, out)


func _sort_by_id(rows: Array[Dictionary]) -> void:
	rows.sort_custom(func(a: Dictionary, b: Dictionary) -> bool: return str(a.get("id", "")) < str(b.get("id", "")))


func _build_warnings(definition: Dictionary, root: Node) -> Array[String]:
	var warnings: Array[String] = []
	var spawn_zones: Array = _as_array(definition.get("spawn_zones", []))
	var obstacles: Array = _as_array(definition.get("obstacles", []))
	var water_zones: Array = _as_array(definition.get("water_zones", []))
	var hazard_zones: Array = _as_array(definition.get("hazard_zones", []))
	var all_shapes: Array = []
	for group_name: String in ["spawn_zones", "obstacles", "terrain_zones", "cover_zones", "elevation_zones", "water_zones", "hazard_zones", "jumpable_barriers", "search_waypoints"]:
		all_shapes.append_array(_as_array(definition.get(group_name, [])))

	var bounds: Dictionary = _as_dictionary(definition.get("bounds", {}))
	var min_x: int = int(bounds.get("min_x", 0))
	var max_x: int = int(bounds.get("max_x", 0))
	var min_z: int = int(bounds.get("min_z", 0))
	var max_z: int = int(bounds.get("max_z", 0))
	if min_x >= max_x or min_z >= max_z:
		warnings.append("Bounds are invalid: %s" % JSON.stringify(bounds))
	if abs(max_x - min_x) < 1000 or abs(max_z - min_z) < 700:
		warnings.append("Arena bounds look small for tactical combat: %s" % JSON.stringify(bounds))

	if spawn_zones.size() < 2:
		warnings.append("Fewer than 2 spawn zones exported.")
	var blocking_count: int = _count_obstacles_with_tag(obstacles, "blocking")
	var vision_count: int = _count_obstacles_with_tag(obstacles, "vision_blocking")
	if blocking_count <= 0:
		warnings.append("No blocking obstacles exported.")
	if vision_count < 2:
		warnings.append("Fewer than 2 vision_blocking obstacles exported.")
	if _as_array(definition.get("search_waypoints", [])).size() < 3:
		warnings.append("Fewer than 3 search waypoints exported.")

	var seen_ids: Dictionary = {}
	for raw_shape: Variant in all_shapes:
		var shape: Dictionary = _as_dictionary(raw_shape)
		var shape_id: String = str(shape.get("id", "")).strip_edges()
		if shape_id == "":
			warnings.append("A gameplay shape has an empty id.")
			continue
		if seen_ids.has(shape_id):
			warnings.append("Duplicate gameplay id exported: %s" % shape_id)
		seen_ids[shape_id] = true

	for raw_water: Variant in water_zones:
		var water: Dictionary = _as_dictionary(raw_water)
		if not water.has("movement_cost_multiplier"):
			warnings.append("Water zone %s has no movement_cost_multiplier." % str(water.get("id", "?")))

	for raw_hazard: Variant in hazard_zones:
		var hazard: Dictionary = _as_dictionary(raw_hazard)
		var tags: Array = _as_array(hazard.get("tags", []))
		if int(hazard.get("damage", 0)) > 0 and not (tags.has("hazard.fire") or tags.has("fire") or tags.has("area_damage")):
			warnings.append("Hazard zone %s has damage but lacks hazard/fire/area_damage tag." % str(hazard.get("id", "?")))
		if int(hazard.get("tick_interval", 0)) <= 0:
			warnings.append("Hazard zone %s has tick_interval <= 0." % str(hazard.get("id", "?")))

	for raw_spawn: Variant in spawn_zones:
		var spawn: Dictionary = _as_dictionary(raw_spawn)
		for raw_hazard_overlap: Variant in hazard_zones:
			var overlap_hazard: Dictionary = _as_dictionary(raw_hazard_overlap)
			if _shape_bounds_overlap(spawn, overlap_hazard):
				warnings.append("Spawn zone %s overlaps hazard zone %s." % [
					str(spawn.get("id", "?")),
					str(overlap_hazard.get("id", "?")),
				])

	warnings.append_array(_visual_prop_warnings(root, seen_ids))
	warnings.append_array(_scene_contract_warnings(root, bounds))
	return warnings


func _count_obstacles_with_tag(obstacles: Array, tag: String) -> int:
	var count: int = 0
	for raw_obstacle: Variant in obstacles:
		var obstacle: Dictionary = _as_dictionary(raw_obstacle)
		var tags: Array = _as_array(obstacle.get("tags", []))
		if tags.has(tag):
			count += 1
	return count


func _shape_bounds_overlap(a: Dictionary, b: Dictionary) -> bool:
	var a_bounds: Dictionary = _shape_bounds(a)
	var b_bounds: Dictionary = _shape_bounds(b)
	if a_bounds.is_empty() or b_bounds.is_empty():
		return false
	return (
		int(a_bounds.get("min_x", 0)) <= int(b_bounds.get("max_x", 0))
		and int(a_bounds.get("max_x", 0)) >= int(b_bounds.get("min_x", 0))
		and int(a_bounds.get("min_z", 0)) <= int(b_bounds.get("max_z", 0))
		and int(a_bounds.get("max_z", 0)) >= int(b_bounds.get("min_z", 0))
	)


func _shape_bounds(shape: Dictionary) -> Dictionary:
	match str(shape.get("shape", "")):
		"rect":
			return {
				"min_x": int(shape.get("min_x", 0)),
				"max_x": int(shape.get("max_x", 0)),
				"min_z": int(shape.get("min_z", 0)),
				"max_z": int(shape.get("max_z", 0)),
			}
		"circle":
			var center_x: int = int(shape.get("center_x", 0))
			var center_z: int = int(shape.get("center_z", 0))
			var radius: int = int(shape.get("radius", 0))
			return {
				"min_x": center_x - radius,
				"max_x": center_x + radius,
				"min_z": center_z - radius,
				"max_z": center_z + radius,
			}
		_:
			return {}


func _visual_prop_warnings(root: Node, gameplay_ids: Dictionary) -> Array[String]:
	var warnings: Array[String] = []
	var arena_root: Node = _arena_root_node(root)
	var visuals: Node = arena_root.get_node_or_null(NodePath("Visuals"))
	if visuals == null:
		return warnings
	var prop_nodes: Array[Node] = []
	_collect_visual_prop_nodes(visuals, prop_nodes)
	for prop: Node in prop_nodes:
		var normalized_name: String = _normalize_id(str(prop.name))
		if normalized_name == "":
			continue
		var matched: bool = false
		for raw_id: Variant in gameplay_ids.keys():
			var gameplay_id: String = _normalize_id(str(raw_id))
			if gameplay_id == normalized_name or gameplay_id.contains(normalized_name) or normalized_name.contains(gameplay_id):
				matched = true
				break
		if not matched:
			warnings.append("Visual prop '%s' has no matching gameplay marker id; it is decorative only." % str(prop.name))
	return warnings


func _scene_contract_warnings(root: Node, bounds: Dictionary) -> Array[String]:
	var warnings: Array[String] = []
	var arena_root: Node = _arena_root_node(root)
	if arena_root is Node3D:
		var arena_root_3d: Node3D = arena_root as Node3D
		if arena_root_3d.scale.distance_to(Vector3.ONE) > 0.001:
			warnings.append("Arena root scale is not 1,1,1; server cm conversion expects identity root scale.")

	var expected_width: float = float(int(bounds.get("max_x", 0)) - int(bounds.get("min_x", 0))) / max(1.0, float(root.get("godot_units_to_cm")))
	var expected_depth: float = float(int(bounds.get("max_z", 0)) - int(bounds.get("min_z", 0))) / max(1.0, float(root.get("godot_units_to_cm")))
	var floor: MeshInstance3D = arena_root.get_node_or_null(NodePath("Visuals/Floor")) as MeshInstance3D
	if floor != null:
		var actual_size: Vector2 = _floor_size(floor)
		if abs(actual_size.x - expected_width) > 0.05 or abs(actual_size.y - expected_depth) > 0.05:
			warnings.append("Floor dimensions %s do not match AuthoringRoot bounds %.2fx%.2f Godot units." % [
				str(actual_size),
				expected_width,
				expected_depth,
			])

	for path_text: String in [
		"RuntimeRoots",
		"RuntimeRoots/CombatantRoot",
		"RuntimeRoots/ProjectileRoot",
		"RuntimeRoots/AoeRoot",
		"RuntimeRoots/DebugRoot",
	]:
		var node: Node3D = arena_root.get_node_or_null(NodePath(path_text)) as Node3D
		if node == null:
			continue
		if node.position.length() > 0.001 or node.rotation.length() > 0.001 or node.scale.distance_to(Vector3.ONE) > 0.001:
			warnings.append("%s transform is not identity; runtime roots must not offset authoritative server positions." % path_text)
	return warnings


func _floor_size(floor: MeshInstance3D) -> Vector2:
	var plane: PlaneMesh = floor.mesh as PlaneMesh
	if plane != null:
		return Vector2(abs(plane.size.x * floor.scale.x), abs(plane.size.y * floor.scale.z))
	var box: BoxMesh = floor.mesh as BoxMesh
	if box != null:
		return Vector2(abs(box.size.x * floor.scale.x), abs(box.size.z * floor.scale.z))
	return Vector2.ZERO


func _collect_visual_prop_nodes(root: Node, out: Array[Node]) -> void:
	for child: Node in root.get_children():
		if child is MeshInstance3D and _is_under_prop_group(child):
			out.append(child)
		_collect_visual_prop_nodes(child, out)


func _is_under_prop_group(node: Node) -> bool:
	var current: Node = node.get_parent()
	while current != null:
		var name_text: String = str(current.name).to_lower()
		if name_text.contains("props") or name_text.contains("ruins"):
			return true
		current = current.get_parent()
	return false


func _normalize_id(value: String) -> String:
	var text: String = value.strip_edges().to_lower()
	var output: String = ""
	for i: int in range(text.length()):
		var ch: String = text.substr(i, 1)
		var code: int = ch.unicode_at(0)
		if (code >= 97 and code <= 122) or (code >= 48 and code <= 57):
			output += ch
	return output


func _arena_root_node(authoring_root: Node) -> Node:
	var parent: Node = authoring_root.get_parent()
	return parent if parent != null else authoring_root


func _resolve_output_path(path: String) -> String:
	var text: String = path.strip_edges()
	if text.begins_with("res://") or text.begins_with("user://"):
		return ProjectSettings.globalize_path(text)
	if text.is_absolute_path():
		return text
	return ProjectSettings.globalize_path("res://" + text)


func _write_text(path: String, text: String) -> int:
	var dir_path: String = path.get_base_dir()
	var dir_err: int = DirAccess.make_dir_recursive_absolute(dir_path)
	if dir_err != OK:
		return dir_err
	var file: FileAccess = FileAccess.open(path, FileAccess.WRITE)
	if file == null:
		return FileAccess.get_open_error()
	file.store_string(text)
	file.close()
	return OK


func _as_array(value: Variant) -> Array:
	if value is Array:
		return value as Array
	return []


func _as_dictionary(value: Variant) -> Dictionary:
	if value is Dictionary:
		return value as Dictionary
	return {}
