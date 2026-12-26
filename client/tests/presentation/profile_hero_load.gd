extends SceneTree
## Fresh-process graphical benchmark. No login, network, or gameplay writes.

func _initialize() -> void:
	call_deferred("_run")

func _run() -> void:
	var output := OS.get_environment("ARENA_HERO_PROFILE_OUTPUT")
	if output.is_empty():
		quit(2)
		return
	var world := Node3D.new()
	root.add_child(world)
	var camera := Camera3D.new()
	world.add_child(camera)
	camera.position = Vector3(0, 2.0, 6)
	camera.look_at(Vector3(0, 0.9, 0))
	camera.current = true
	var light := DirectionalLight3D.new()
	world.add_child(light)
	light.rotation_degrees = Vector3(-40, -30, 0)
	await process_frame
	await RenderingServer.frame_post_draw
	var scene := load("res://scenes/presentation/Hero3D.tscn") as PackedScene
	var samples: Array[Dictionary] = []
	for index in range(2):
		var started := Time.get_ticks_usec()
		var hero := scene.instantiate() as Node3D
		hero.position.x = -0.8 if index == 0 else 0.8
		world.add_child(hero)
		var ready_us := Time.get_ticks_usec()
		hero.call("play_action", "idle")
		await process_frame
		await RenderingServer.frame_post_draw
		samples.append({"actor": index + 1, "ready_ms": (ready_us - started) / 1000.0,
			"first_draw_ms": (Time.get_ticks_usec() - started) / 1000.0,
			"status": hero.call("get_presentation_status")})
	for index in range(30):
		await process_frame
	var metrics := {"samples": samples,
		"texture_bytes": Performance.get_monitor(Performance.RENDER_TEXTURE_MEM_USED),
		"video_bytes": Performance.get_monitor(Performance.RENDER_VIDEO_MEM_USED),
		"static_bytes": Performance.get_monitor(Performance.MEMORY_STATIC),
		"objects": Performance.get_monitor(Performance.OBJECT_COUNT)}
	var file := FileAccess.open(output, FileAccess.WRITE)
	file.store_string(JSON.stringify(metrics, "\t"))
	file.close()
	print("[HeroLoadProfile] PASS ", JSON.stringify(metrics))
	world.free()
	await process_frame
	quit(0)
