extends SceneTree
## Real PNG/HTTP metadata through the normal replay scene. Input is a saved
## production-worker battle; this harness controls replay rather than a mouse.
var output := OS.get_environment("ARENA_AD_OUTPUT")
var failures: Array[String] = []

func _initialize() -> void:
	_run.call_deferred()

func check(ok: bool, message: String) -> void:
	if not ok:
		failures.append(message)
		push_error(message)

func _capture(name: String) -> void:
	await process_frame
	await RenderingServer.frame_post_draw
	root.get_texture().get_image().save_png(output.path_join(name + ".png"))

func _seek(controller: Node, milliseconds: float) -> void:
	var target := 0
	for index in range(controller._events.size()):
		target = index
		if float(controller._events[index].get("time_ms", 0.0)) >= milliseconds:
			break
	controller.seek_to_event_index(target)
	await process_frame

func _run() -> void:
	root.size = Vector2i(1366, 768)
	var app := root.get_node("AppState")
	app.store_tokens(OS.get_environment("ARENA_AD_TOKEN"), "", true)
	var inputs: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(OS.get_environment("ARENA_AD_REPLAY")))
	app.set_replay_launch_payload({"data_source":"backend.replay_endpoints", "room_id":int(OS.get_environment("ARENA_AD_ROOM")), "replay_inputs":inputs})
	var replay: Node = load("res://scenes/debug/CombatReplayScene.tscn").instantiate()
	root.add_child(replay)
	var boards: Node
	for i in range(1200):
		await create_timer(0.05).timeout
		boards = replay.get("_physical_boards")
		if is_instance_valid(boards) and boards.diagnostics.asset_requests >= 2 and not boards._busy:
			break
	if not is_instance_valid(boards):
		check(false, "normal replay did not configure physical boards")
		quit(1)
		return
	var controller: Node = replay.get("_controller")
	controller.pause()
	var slot: Dictionary = boards._slots.signal_north_west
	var first := OS.get_environment("ARENA_AD_FIRST")
	var second := OS.get_environment("ARENA_AD_SECOND")
	await _seek(controller, 0.0)
	check(slot.digest == first, "first image renders at battle time zero")
	await _capture("01-first-image")
	await _seek(controller, 15000.0)
	check(slot.digest == second, "second image renders after battle time 15 seconds")
	await _capture("02-second-image")
	var paused_digest: String = slot.digest
	await create_timer(0.5).timeout
	check(slot.digest == paused_digest, "paused replay keeps the same image")
	await _seek(controller, 30000.0)
	check(slot.digest == first, "battle time 30 seconds loops to first image")
	await _seek(controller, 15000.0)
	check(slot.digest == second and boards.diagnostics.asset_requests == 2, "seek reuses both checked textures")
	var ready := FileAccess.open(output.path_join("ready.json"), FileAccess.WRITE)
	ready.store_string(JSON.stringify({"first":first, "second":second, "failures":failures, "time_ms":controller._playback_time_ms, "diagnostics":boards.diagnostics}))
	ready.close()
	for i in range(1200):
		if FileAccess.file_exists(output.path_join("withdrawn.signal")):
			break
		await create_timer(0.05).timeout
	check(FileAccess.file_exists(output.path_join("withdrawn.signal")), "withdrawal signal received")
	await boards.refresh()
	# A periodic metadata refresh may already own the single-flight request.
	# Calling refresh then queues a follow-up; wait for its actual result.
	for i in range(1200):
		if slot.digest.is_empty() and not boards._busy:
			break
		await create_timer(0.05).timeout
	check(slot.digest.is_empty() and slot.material.albedo_texture == slot.texture, "withdrawal restores the intentional same-board fallback")
	await _capture("03-withdrawn-fallback")
	await _seek(controller, 0.0)
	check(slot.digest.is_empty(), "seeking cannot reauthorize cached withdrawn artwork")
	app.clear_tokens()
	check(slot.digest.is_empty(), "logout clears board authorization")
	var result := {"passed":failures.is_empty(), "failures":failures, "asset_requests":boards.diagnostics.asset_requests,
		"metadata_requests":boards.diagnostics.metadata_requests, "event_count":inputs.events.size(), "input_source":"real persisted production-worker replay",
		"scope":"production replay scene, real HTTP PNG and metadata, controlled playback; no physical mouse"}
	var file := FileAccess.open(output.path_join("result.json"), FileAccess.WRITE)
	file.store_string(JSON.stringify(result, "  "))
	file.close()
	replay.queue_free()
	await process_frame
	print("ADVERTISING_RENDER ", JSON.stringify(result))
	quit(0 if failures.is_empty() else 1)
