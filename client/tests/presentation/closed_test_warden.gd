extends SceneTree
const Model := preload("res://scenes/presentation/RaidBossVaultWarden.tscn")
const Registry := preload("res://scripts/combat_replay/RaidBossVisualRegistry.gd")
var samples: Array = []
func _initialize() -> void:
	call_deferred("_run")

func _run() -> void:
	root.size = Vector2i(1366, 768)
	var scene := Node3D.new()
	root.add_child(scene)
	var env := WorldEnvironment.new()
	env.environment = Environment.new()
	env.environment.background_mode = Environment.BG_COLOR
	env.environment.background_color = Color("c2c4ca")
	env.environment.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	env.environment.ambient_light_color = Color("d6e4ff")
	env.environment.ambient_light_energy = 0.75
	scene.add_child(env)
	var light := DirectionalLight3D.new()
	light.rotation_degrees = Vector3(-38, -30, 0)
	light.light_energy = 1.8
	light.shadow_enabled = true
	scene.add_child(light)
	var floor_mesh := MeshInstance3D.new()
	var plane := PlaneMesh.new()
	plane.size = Vector2(200, 200)
	floor_mesh.mesh = plane
	var floor_mat := StandardMaterial3D.new()
	floor_mat.albedo_color = Color("999ba1")
	floor_mesh.material_override = floor_mat
	scene.add_child(floor_mesh)
	var before := Time.get_ticks_usec()
	var boss: Node3D = Model.instantiate()
	scene.add_child(boss)
	var load_ms := (Time.get_ticks_usec() - before) / 1000.0
	boss.set_preview_pose()
	var camera := Camera3D.new()
	camera.projection = Camera3D.PROJECTION_ORTHOGONAL
	camera.size = 4.1
	scene.add_child(camera)
	camera.current = true
	for view: Dictionary in [{"name": "front", "at": Vector3(0, 1.8, 8)}, {"name": "profile", "at": Vector3(8, 1.8, 0)}, {"name": "three-quarter", "at": Vector3(5, 2.8, 7)}, {"name": "back", "at": Vector3(0, 1.8, -8)}]:
		camera.position = view.at
		camera.look_at(Vector3(0, 1.6, 0))
		await process_frame
		await RenderingServer.frame_post_draw
		root.get_texture().get_image().save_png("res://../artifacts/closed-test/visual/warden-" + str(view.name) + ".png")
	var status: Dictionary = boss.get_presentation_status()
	assert(int(status.triangle_count) <= 25000)
	assert(int(status.material_count) == 4)
	assert(int(status.texture_count) == 0)
	assert(Registry.resolve_snapshot({"snapshot_diagnostics": {"actor_type": "raid_boss", "canonical_boss_code": "mvp_vault_warden", "presentation_boss_key": "raid_boss.oscar_creature_v1"}}).visual_key == "raid_boss.vault_warden_v1")
	boss.configure_from_snapshot({})
	for action: String in ["idle", "move", "basic_jab", "hit_head", "death"]:
		boss.play_action(action, {"event_time_ms": 1000, "duration_ms": 1200})
		boss.advance_replay_animation_to(1500)
		var pose: Transform3D = boss._bones.torso.transform
		await process_frame
		await process_frame
		assert(pose.is_equal_approx(boss._bones.torso.transform), "paused replay pose must not advance on wall clock")
		assert(int(boss.get_presentation_status().mesh_count) == int(status.mesh_count))
		boss.reset_for_replay_seek()
		assert(boss._bones.rig.transform.is_equal_approx(boss._rest.rig))
	for i: int in range(120):
		var start := Time.get_ticks_usec()
		await process_frame
		samples.append((Time.get_ticks_usec() - start) / 1000.0)
	samples.sort()
	status.load_ms = load_ms
	status.frame_p50_ms = samples[60]
	status.frame_p95_ms = samples[114]
	status.video_memory_bytes = Performance.get_monitor(Performance.RENDER_VIDEO_MEM_USED)
	status.texture_memory_bytes = Performance.get_monitor(Performance.RENDER_TEXTURE_MEM_USED)
	var file := FileAccess.open("res://../artifacts/closed-test/visual/warden-metrics.json", FileAccess.WRITE)
	file.store_string(JSON.stringify(status, "\t"))
	print("[ClosedTestWarden] PASS ", JSON.stringify(status))
	scene.queue_free()
	await process_frame
	quit(0)
