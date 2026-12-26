extends SceneTree

const Registry = preload("res://scripts/combat_replay/CombatArenaRegistry.gd")
const OUT = "res://../artifacts/arena-art/synthetic-views/"
const CREATIVES = "res://../artifacts/arena-art/synthetic-creatives/"

func _initialize() -> void:
	call_deferred("_run")

func _run() -> void:
	var size := Vector2i(1920, 1080) if "large" in OS.get_cmdline_user_args() else Vector2i(1366, 768)
	root.size = size
	DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(OUT))
	for id: String in ["signal_ring_v1", "relay_station_v1", "vault_warden_lair_v1"]:
		var arena = Registry.new().load_arena_scene(id).instantiate()
		root.add_child(arena)
		var env := WorldEnvironment.new()
		env.environment = Environment.new()
		env.environment.background_mode = Environment.BG_COLOR
		env.environment.background_color = Color(0.08, 0.09, 0.11)
		env.environment.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
		env.environment.ambient_light_color = Color(0.72, 0.8, 0.85)
		env.environment.ambient_light_energy = 0.7
		arena.add_child(env)
		for board: MeshInstance3D in arena.get_node("Visuals/SponsorBoards").get_children():
			var img := Image.load_from_file(ProjectSettings.globalize_path(CREATIVES + str(board.get_meta("slot_id")) + ".png"))
			assert(img != null and img.get_size() == Vector2i(1024, 256))
			(board.material_override as StandardMaterial3D).albedo_texture = ImageTexture.create_from_image(img)
		# Colored capsules mark synthetic combatants; no server or replay is involved.
		for x: float in [-1.5, 1.5]:
			var actor := MeshInstance3D.new()
			var mesh := CapsuleMesh.new()
			mesh.radius = 0.45
			mesh.height = 2.0
			var material := StandardMaterial3D.new()
			material.albedo_color = Color(0.08, 0.75, 0.85) if x < 0 else Color(0.85, 0.45, 0.08)
			mesh.material = material
			actor.mesh = mesh
			actor.position = Vector3(x, 1, -3)
			arena.add_child(actor)
		arena.set_camera_current(true)
		await process_frame
		await RenderingServer.frame_post_draw
		_save(arena, id, "overview", size)
		var targets: Array = [AABB(Vector3(-2, 0, -3.5), Vector3(1, 2, 1)), AABB(Vector3(1, 0, -3.5), Vector3(1, 2, 1))]
		arena.frame_presentation_focus({"mode":"ACTION_FOCUS", "reason":"synthetic camera study"}, targets, true)
		await process_frame
		await RenderingServer.frame_post_draw
		_save(arena, id, "follow", size)
		arena.queue_free()
		await process_frame
	quit()

func _save(arena: Node3D, id: String, view: String, size: Vector2i) -> void:
	var path := OUT + "%s-%s-%dx%d.png" % [id, view, size.x, size.y]
	assert(root.get_texture().get_image().save_png(path) == OK)
	var camera := arena.get_node("CameraRig/Pivot/SpringArm3D/Camera3D") as Camera3D
	var projections := {}
	for board: Node3D in arena.get_node("Visuals/SponsorBoards").get_children():
		var projected := camera.unproject_position(board.global_position)
		projections[str(board.get_meta("slot_id"))] = {"x": projected.x, "y": projected.y, "behind": camera.is_position_behind(board.global_position)}
	var f := FileAccess.open(OUT + "%s-%s-%dx%d.json" % [id, view, size.x, size.y], FileAccess.WRITE)
	f.store_string(JSON.stringify({"synthetic": true, "viewport": [size.x, size.y], "board_centers": projections}, "  "))
	print("SYNTHETIC_VIEW %s" % path)
