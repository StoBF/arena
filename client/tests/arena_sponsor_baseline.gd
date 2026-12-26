extends SceneTree
const Registry = preload("res://scripts/combat_replay/CombatArenaRegistry.gd")
const OUT = "res://../artifacts/arena-sponsorship/baseline/"
func _initialize() -> void:
	call_deferred("_run")
func _run() -> void:
	var size := Vector2i(1920, 1080) if "large" in OS.get_cmdline_user_args() else Vector2i(1366, 768)
	root.size = size
	DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(OUT))
	for id in ["signal_ring_v1", "relay_station_v1", "vault_warden_lair_v1"]:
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
		arena.set_camera_current(true)
		await process_frame
		await RenderingServer.frame_post_draw
		var path := OUT + "%s-%dx%d.png" % [id, size.x, size.y]
		var error := root.get_texture().get_image().save_png(path)
		assert(error == OK)
		print("CAPTURE_OK %s" % path)
		arena.queue_free()
		await process_frame
	quit()
