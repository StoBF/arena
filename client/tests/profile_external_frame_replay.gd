extends SceneTree
## Independent frame-phase observer for a saved replay. Wall intervals do not
## distinguish GPU execution from driver waiting or operating-system scheduling.

var _scene: Node
var _controller: Node
var _active := false
var _start_process_us := 0
var _previous_process_us := 0
var _previous_post_draw_us := 0
var _first_physics_us := 0
var _physics_calls := 0
var _pre_draw_us := 0
var _frame: Dictionary = {}
var _samples: Array[Dictionary] = []
var _observer_us := 0
var _observer_max_us := 0
var _previous_actor_clock_parts: Dictionary = {}

func _initialize() -> void:
	var output := OS.get_environment("CONTINUOUS_REPLAY_OUTPUT")
	if not output.is_empty():
		var pid_file := FileAccess.open(output.path_join("godot-pid.txt"), FileAccess.WRITE)
		if pid_file != null:
			pid_file.store_string(str(OS.get_process_id()))
			pid_file.close()
	process_frame.connect(_on_process_frame)
	physics_frame.connect(_on_physics_frame)
	RenderingServer.frame_pre_draw.connect(_on_pre_draw)
	RenderingServer.frame_post_draw.connect(_on_post_draw)
	_run.call_deferred()

func _observer_cost(start: int) -> void:
	var cost := Time.get_ticks_usec() - start
	_observer_us += cost
	_observer_max_us = maxi(_observer_max_us, cost)

func _on_physics_frame() -> void:
	if not _active:
		return
	var now := Time.get_ticks_usec()
	if _first_physics_us == 0:
		_first_physics_us = now
	_physics_calls += 1
	_observer_cost(now)

func _on_process_frame() -> void:
	if not _active:
		return
	var now := Time.get_ticks_usec()
	_start_process_us = now
	_frame = {"process_us": now, "process_interval_us": now - _previous_process_us if _previous_process_us else 0,
		"previous_post_to_process_us": now - _previous_post_draw_us if _previous_post_draw_us else 0,
		"post_to_first_physics_us": _first_physics_us - _previous_post_draw_us if _first_physics_us and _previous_post_draw_us else -1,
		"first_physics_to_process_us": now - _first_physics_us if _first_physics_us else -1,
		"physics_signals": _physics_calls}
	_previous_process_us = now
	_first_physics_us = 0
	_physics_calls = 0
	_observer_cost(now)

func _on_pre_draw() -> void:
	if not _active or _start_process_us == 0:
		return
	var now := Time.get_ticks_usec()
	_pre_draw_us = now
	_frame["process_to_pre_draw_us"] = now - _start_process_us
	_frame["controller"] = _controller._profile_last_frame.duplicate()
	_frame["scene"] = _scene._profile_last_state.duplicate()
	var clock_parts := {"transform_us": 0, "animation_us": 0, "logic_us": 0}
	for actor: Node in _controller._applier._combatants_by_id.values():
		var visual: Node = actor.get_3d_visual()
		if visual != null:
			clock_parts.transform_us += visual._profile_clock_transform_us
			clock_parts.animation_us += visual._profile_clock_animation_us
			clock_parts.logic_us += visual._profile_clock_logic_us
	var delta_parts := {}
	for key: String in clock_parts:
		delta_parts[key] = clock_parts[key] - int(_previous_actor_clock_parts.get(key, clock_parts[key]))
	_previous_actor_clock_parts = clock_parts
	_frame["actor_clock_parts_us"] = delta_parts
	_observer_cost(now)

func _on_post_draw() -> void:
	if not _active or _pre_draw_us == 0:
		return
	var now := Time.get_ticks_usec()
	_frame["pre_to_post_draw_us"] = now - _pre_draw_us
	_frame["post_draw_us"] = now
	_samples.append(_frame)
	_previous_post_draw_us = now
	_pre_draw_us = 0
	_observer_cost(now)

func _percentile(values: Array[float], fraction: float) -> float:
	return 0.0 if values.is_empty() else values[mini(values.size() - 1, int(floor((values.size() - 1) * fraction)))]

func _run() -> void:
	var input := OS.get_environment("CONTINUOUS_REPLAY_INPUT")
	var output := OS.get_environment("CONTINUOUS_REPLAY_OUTPUT")
	var width := int(OS.get_environment("REPLAY_PROFILE_WIDTH"))
	var height := int(OS.get_environment("REPLAY_PROFILE_HEIGHT"))
	if input.is_empty() or output.is_empty() or not FileAccess.file_exists(input) or width < 600 or height < 400:
		push_error("Missing replay input, output, or resolution")
		quit(2)
		return
	var raw: Variant = JSON.parse_string(FileAccess.get_file_as_string(input))
	if not raw is Dictionary:
		push_error("Invalid saved replay")
		quit(2)
		return
	root.size = Vector2i(width, height)
	root.get_node("AppState").set_replay_launch_payload({"data_source": "backend.replay_endpoints", "replay_inputs": raw})
	_scene = load("res://scenes/debug/CombatReplayScene.tscn").instantiate()
	root.add_child(_scene)
	for i in range(120):
		await process_frame
	_controller = _scene.get("_controller")
	var package: Dictionary = _controller._replay_package
	if package.is_empty():
		push_error("Replay failed to load")
		quit(1)
		return
	_controller.set_replay_speed(1.0)
	_controller._profile_applied_tokens.clear()
	var clock_unix_s := Time.get_unix_time_from_system()
	var clock_ticks_us := Time.get_ticks_usec()
	_controller.play()
	_active = true
	var started := Time.get_ticks_usec()
	var monotonic := true
	var previous_applied := 0
	var until_ms := float(OS.get_environment("REPLAY_PROFILE_UNTIL_MS"))
	while _controller._is_playing and Time.get_ticks_usec() - started < 360 * 1000000:
		await process_frame
		var current: int = _controller._applied_event_count
		if current < previous_applied:
			monotonic = false
		previous_applied = current
		if until_ms > 0.0 and _controller._playback_time_ms >= until_ms:
			break
	_active = false
	var completed: bool = not _controller._is_playing and _controller._applied_event_count == package.events.size() and monotonic
	var digest := HashingContext.new()
	digest.start(HashingContext.HASH_SHA256)
	for event: Dictionary in _controller._events:
		digest.update(JSON.stringify(event).to_utf8_buffer())
	var applied_digest := HashingContext.new()
	applied_digest.start(HashingContext.HASH_SHA256)
	applied_digest.update("\n".join(_controller._profile_applied_tokens).to_utf8_buffer())
	var durations: Array[float] = []
	for sample: Dictionary in _samples:
		if int(sample.process_interval_us) > 0:
			durations.append(float(sample.process_interval_us) / 1000.0)
	durations.sort()
	var result := {"scope": "Saved worker 5v5; frame wall intervals are phase boundaries, not CPU or GPU execution durations",
		"resolution": [width, height], "renderer": RenderingServer.get_video_adapter_name(),
		"render_method": RenderingServer.get_current_rendering_method(), "render_driver": RenderingServer.get_current_rendering_driver_name(),
		"participants": package.initial_state.participants.size(), "total_events": package.events.size(),
		"applied_events": _controller._applied_event_count, "monotonic_indices": monotonic,
		"events_sha256": digest.finish().hex_encode(), "applied_sequence_sha256": applied_digest.finish().hex_encode(),
		"applied_sequence_length": _controller._profile_applied_tokens.size(), "battle_state": _controller._applier.get_battle_state_snapshot(),
		"final_combatants": _controller._applier.get_all_combatant_snapshots(),
		"replay_time_ms": _controller._playback_time_ms, "completed": completed,
		"wall_seconds": float(Time.get_ticks_usec() - started) / 1000000.0, "frames": durations.size(),
		"clock_unix_s": clock_unix_s, "clock_ticks_us": clock_ticks_us,
		"observer_callback_total_us": _observer_us, "observer_callback_max_us": _observer_max_us}
	result["partial_attribution_until_ms"] = until_ms
	for key: String in ["p50", "p95", "p99", "max"]:
		var fraction: float = {"p50": 0.5, "p95": 0.95, "p99": 0.99, "max": 1.0}[key]
		result["frame_ms_" + key] = _percentile(durations, fraction)
	var file := FileAccess.open(output.path_join("result.json"), FileAccess.WRITE)
	file.store_string(JSON.stringify(result, "  "))
	file.close()
	file = FileAccess.open(output.path_join("samples.json"), FileAccess.WRITE)
	file.store_string(JSON.stringify(_samples))
	file.close()
	print("EXTERNAL_PROFILE_REPLAY ", JSON.stringify({"completed": completed, "frames": durations.size(), "frame_ms_p95": result.frame_ms_p95}))
	_scene.queue_free()
	await process_frame
	quit(0 if completed or (until_ms > 0.0 and monotonic) else 1)
