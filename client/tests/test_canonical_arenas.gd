extends SceneTree
const Registry = preload("res://scripts/combat_replay/CombatArenaRegistry.gd")
var failed := 0
func _initialize() -> void:
	call_deferred("_run")
func check(value: bool, label: String) -> void:
	if not value:
		failed += 1
		push_error(label)
func _run() -> void:
	var registry = Registry.new()
	for id in ["signal_ring_v1", "relay_station_v1", "vault_warden_lair_v1"]:
		var definition_result: Dictionary = registry.load_local_arena_definition(id)
		check(bool(definition_result.get("ok", false)), "invalid definition %s" % id)
		if not bool(definition_result.get("ok", false)):
			continue
		var definition: Dictionary = definition_result["definition"]
		var scene: PackedScene = registry.load_arena_scene(id)
		check(scene != null, "missing scene %s" % id)
		if scene == null:
			continue
		var arena = scene.instantiate()
		root.add_child(arena)
		await process_frame
		check(arena.get_arena_id() == id, "scene id %s" % id)
		check(arena.validate_against_manifest({"arena_id": id, "arena_version": 1, "arena_checksum": definition.checksum}), "scene checksum %s" % id)
		check(arena.server_cm_to_world_position({"x": 100, "z": -200}) == Vector3(1, 0, -2), "coordinate conversion %s" % id)
		arena.set_world_bounds({"min_x": -9999, "max_x": 9999, "min_z": -9999, "max_z": 9999})
		var floor_size: Vector2 = (arena.get_node("Visuals/Floor").mesh as PlaneMesh).size
		check(is_equal_approx(floor_size.x, float(definition.bounds.max_x - definition.bounds.min_x) / 100.0) and is_equal_approx(floor_size.y, float(definition.bounds.max_z - definition.bounds.min_z) / 100.0), "authoritative floor bounds %s" % id)
		var solids = arena.get_node("Visuals/CanonicalSolidVisuals")
		var all_meshes: Array[Node] = []
		_collect_meshes(arena, all_meshes)
		print("ARENA_BUDGET %s instances=%d box_mesh_resources=%d materials=%d" % [id, all_meshes.size(), arena.get("_box_mesh_cache").size(), arena.get("_material_cache").size()])
		check(solids.get_child_count() == definition.obstacles.size() * 2, "solid plus in-footprint trim count %s" % id)
		for ob: Dictionary in definition.obstacles:
			var node := solids.get_node_or_null(NodePath(str(ob.id))) as MeshInstance3D
			check(node != null, "missing solid %s" % str(ob.id))
			if node == null: continue
			var expected_center = Vector3((float(ob.min_x)+float(ob.max_x))/200.0, node.position.y, (float(ob.min_z)+float(ob.max_z))/200.0)
			var size: Vector3 = (node.mesh as BoxMesh).size
			check(node.position == expected_center and is_equal_approx(size.x, (float(ob.max_x)-float(ob.min_x))/100.0) and is_equal_approx(size.z, (float(ob.max_z)-float(ob.min_z))/100.0), "solid alignment %s" % str(ob.id))
		check(not registry.validate_replay_arena(id, 99, str(definition.checksum)).ok, "unknown revision rejected %s" % id)
		# Recorded camera regressions found automatic focus jumping 14m/75deg
		# in one draw. The camera must move at bounded real-time speed and pause.
		var camera := arena.get_node("CameraRig/Pivot/SpringArm3D/Camera3D") as Camera3D
		var world_bounds: Array = [AABB(Vector3(-2.0, 0, -1.0), Vector3(1.0, 2.0, 1.0)), AABB(Vector3(2.0, 0, 1.0), Vector3(1.0, 2.0, 1.0))]
		arena.frame_combatants(world_bounds, true, {})
		var original: Transform3D = camera.global_transform
		arena.frame_combatants(world_bounds, false, {"focus":{"mode":"TACTICAL_OVERVIEW"}, "bounds":world_bounds})
		check(camera.global_transform.is_equal_approx(original), "automatic target does not snap %s" % id)
		arena.set_camera_playback_active(true)
		arena._process(1.0 / 60.0)
		var adjusted: Transform3D = camera.global_transform
		check(original.origin.distance_to(adjusted.origin) <= 14.0 / 60.0 + 0.0001, "camera translation bounded %s" % id)
		check(rad_to_deg(original.basis.get_rotation_quaternion().angle_to(adjusted.basis.get_rotation_quaternion())) <= 45.0 / 60.0 + 0.05, "camera rotation bounded %s" % id)
		check(adjusted.origin.y >= 6.25, "camera clears authored perimeter height %s" % id)
		arena.set_camera_playback_active(false)
		arena._process(1.0 / 60.0)
		check(camera.global_transform.is_equal_approx(adjusted), "paused camera remains fixed %s" % id)
		# Cross the old 32m clamp in both directions with small wheel steps.
		# Each requested 0.25m step must remain locally continuous in world pose.
		arena.camera_distance = 33.0
		arena.camera_height = 20.0
		arena._refresh_camera()
		for change: float in [-0.25, -0.25, -0.25, -0.25, -0.25, 0.25, 0.25, 0.25, 0.25, 0.25]:
			var before_distance: float = arena.camera_distance
			var before_transform: Transform3D = camera.global_transform
			arena.zoom_camera(change)
			check(is_equal_approx(arena.camera_distance, before_distance + change), "zoom distance continuous %s" % id)
			check(camera.global_position.distance_to(before_transform.origin) < 0.5, "zoom world step bounded %s" % id)
			check(rad_to_deg(before_transform.basis.get_rotation_quaternion().angle_to(camera.global_transform.basis.get_rotation_quaternion())) < 1.0, "zoom angle continuous %s" % id)
		arena.queue_free()
		await process_frame
	print("CANONICAL_ARENAS_TEST failures=%d" % failed)
	quit(0 if failed == 0 else 1)

func _collect_meshes(node: Node, result: Array[Node]) -> void:
	if node is MeshInstance3D:
		result.append(node)
	for child: Node in node.get_children():
		_collect_meshes(child, result)
