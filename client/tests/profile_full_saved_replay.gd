extends SceneTree
## Instrumented local full replay; independent profile and output required.

func _initialize() -> void:
	_run.call_deferred()

func _percentile(values: Array[float], fraction: float) -> float:
	return 0.0 if values.is_empty() else values[mini(values.size() - 1, int(floor((values.size() - 1) * fraction)))]

func _run() -> void:
	var input := OS.get_environment("CONTINUOUS_REPLAY_INPUT")
	var output := OS.get_environment("CONTINUOUS_REPLAY_OUTPUT")
	var width := int(OS.get_environment("REPLAY_PROFILE_WIDTH"))
	var height := int(OS.get_environment("REPLAY_PROFILE_HEIGHT"))
	if input.is_empty() or output.is_empty() or not FileAccess.file_exists(input) or width < 600 or height < 400:
		push_error("Missing profile input, output, or resolution")
		quit(2)
		return
	var raw: Variant = JSON.parse_string(FileAccess.get_file_as_string(input))
	if not raw is Dictionary:
		push_error("Invalid saved replay")
		quit(2)
		return
	DirAccess.make_dir_recursive_absolute(output)
	root.size = Vector2i(width, height)
	root.get_node("AppState").set_replay_launch_payload({"data_source": "backend.replay_endpoints", "replay_inputs": raw})
	var scene: Node = load("res://scenes/debug/CombatReplayScene.tscn").instantiate()
	root.add_child(scene)
	for i in range(120):
		await process_frame
	var controller: Node = scene.get("_controller")
	var package: Dictionary = controller._replay_package
	if package.is_empty():
		push_error("Replay failed to load")
		quit(1)
		return
	controller.set_replay_speed(1.0)
	controller._profile_applied_tokens.clear()
	controller.play()
	var started := Time.get_ticks_usec()
	var previous := started
	var durations: Array[float] = []
	var samples: Array[Dictionary] = []
	var monotonic := true
	var previous_applied := 0
	while controller._is_playing and Time.get_ticks_usec() - started < 360 * 1000000:
		await process_frame
		var now := Time.get_ticks_usec()
		var duration := float(now - previous) / 1000.0
		previous = now
		durations.append(duration)
		var current: int = controller._applied_event_count
		if current < previous_applied:
			monotonic = false
		previous_applied = current
		var sample: Dictionary = controller._profile_last_frame.duplicate()
		sample["frame_ms"] = duration
		sample["scene"] = scene._profile_last_state.duplicate()
		samples.append(sample)
	var completed: bool = not controller._is_playing and controller._applied_event_count == package.events.size() and monotonic
	var digest := HashingContext.new()
	digest.start(HashingContext.HASH_SHA256)
	for event: Dictionary in controller._events:
		digest.update(JSON.stringify(event).to_utf8_buffer())
	var applied_digest := HashingContext.new()
	applied_digest.start(HashingContext.HASH_SHA256)
	applied_digest.update("\n".join(controller._profile_applied_tokens).to_utf8_buffer())
	var result := {"scope": "Saved production-worker 5v5, full 1x replay, instrumented, no screenshots or live server",
		"resolution": [width, height], "renderer": RenderingServer.get_video_adapter_name(),
		"participants": package.initial_state.participants.size(), "total_events": package.events.size(),
		"applied_events": controller._applied_event_count, "monotonic_indices": monotonic,
		"events_sha256": digest.finish().hex_encode(), "applied_sequence_sha256": applied_digest.finish().hex_encode(),
		"applied_sequence_length": controller._profile_applied_tokens.size(), "battle_state": controller._applier.get_battle_state_snapshot(),
		"final_combatants": controller._applier.get_all_combatant_snapshots(),
		"replay_time_ms": controller._playback_time_ms, "completed": completed,
		"wall_seconds": float(Time.get_ticks_usec() - started) / 1000000.0, "frames": durations.size()}
	durations.sort()
	for key: String in ["p50", "p95", "p99", "max"]:
		var fraction: float = {"p50": 0.5, "p95": 0.95, "p99": 0.99, "max": 1.0}[key]
		result["frame_ms_" + key] = _percentile(durations, fraction)
	var file := FileAccess.open(output.path_join("result.json"), FileAccess.WRITE)
	file.store_string(JSON.stringify(result, "  "))
	file.close()
	file = FileAccess.open(output.path_join("samples.json"), FileAccess.WRITE)
	file.store_string(JSON.stringify(samples))
	file.close()
	print("PROFILE_REPLAY ", JSON.stringify({"completed": completed, "frames": durations.size(), "frame_ms_p95": result.frame_ms_p95}))
	scene.queue_free()
	await process_frame
	quit(0 if completed else 1)
