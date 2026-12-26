extends SceneTree
## Timing probe for an existing saved replay, not a live or authenticated run.

func _initialize() -> void:
	_run.call_deferred()

func _percentile(values: Array[float], fraction: float) -> float:
	if values.is_empty():
		return 0.0
	return values[mini(values.size() - 1, int(floor((values.size() - 1) * fraction)))]

func _run() -> void:
	var input := OS.get_environment("CONTINUOUS_REPLAY_INPUT")
	var output := OS.get_environment("CONTINUOUS_REPLAY_OUTPUT")
	if input.is_empty() or output.is_empty() or not FileAccess.file_exists(input):
		push_error("Missing continuous replay input/output")
		quit(2)
		return
	var raw: Variant = JSON.parse_string(FileAccess.get_file_as_string(input))
	if not raw is Dictionary:
		push_error("Invalid saved replay")
		quit(2)
		return
	DirAccess.make_dir_recursive_absolute(output)
	root.size = Vector2i(1366, 768)
	root.get_node("AppState").set_replay_launch_payload({"data_source": "backend.replay_endpoints", "replay_inputs": raw})
	var scene: Node = load("res://scenes/debug/CombatReplayScene.tscn").instantiate()
	root.add_child(scene)
	for i in range(15):
		await process_frame
	var controller: Node = scene.get("_controller")
	var package: Dictionary = controller._replay_package
	if package.is_empty():
		push_error("Replay failed to load")
		quit(1)
		return
	controller.set_replay_speed(1.0)
	controller.play()
	var started := Time.get_ticks_usec()
	var previous := started
	var durations: Array[float] = []
	var snapshots := 0
	var budget_usec := 360 * 1000000
	while controller._is_playing and Time.get_ticks_usec() - started < budget_usec:
		await process_frame
		var now := Time.get_ticks_usec()
		durations.append(float(now - previous) / 1000.0)
		previous = now
		if snapshots < 4 and controller._playback_time_ms >= snapshots * 45000.0:
			await RenderingServer.frame_post_draw
			var screenshot := root.get_texture().get_image()
			if screenshot != null:
				screenshot.save_png(output.path_join("continuous-%02d.png" % snapshots))
			snapshots += 1
	var completed: bool = not controller._is_playing and controller._applied_event_count == package.events.size()
	durations.sort()
	var result := {
		"scope": "Saved synthetic 10-hero production-worker replay in Godot; no live server, ad delivery, or visual flicker proof",
		"continuous_at_speed": 1.0,
		"participants": package.initial_state.participants.size(),
		"total_events": package.events.size(),
		"applied_events": controller._applied_event_count,
		"replay_time_ms": controller._playback_time_ms,
		"wall_seconds": float(Time.get_ticks_usec() - started) / 1000000.0,
		"frames": durations.size(),
		"frame_ms_p50": _percentile(durations, 0.5),
		"frame_ms_p95": _percentile(durations, 0.95),
		"frame_ms_p99": _percentile(durations, 0.99),
		"frame_ms_max": 0.0 if durations.is_empty() else durations.back(),
		"screenshots": snapshots,
		"completed": completed,
	}
	var file := FileAccess.open(output.path_join("result.json"), FileAccess.WRITE)
	file.store_string(JSON.stringify(result, "  "))
	file.close()
	print("CONTINUOUS_SAVED_REPLAY ", JSON.stringify(result))
	scene.queue_free()
	await process_frame
	quit(0 if completed else 1)
