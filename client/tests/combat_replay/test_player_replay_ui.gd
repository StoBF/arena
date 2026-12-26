extends SceneTree


const Mapper := preload("res://scripts/combat_replay/CombatAnimationMapper.gd")
const Loader := preload("res://scripts/combat_replay/CombatReplayLoader.gd")

func _initialize() -> void:
	call_deferred("_run")

func _run() -> void:
	var data: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(OS.get_environment("ARENA_REPLAY_JSON")))
	var manifest: Dictionary = data["initial_state"].duplicate(true)
	manifest["initial_state"] = data["initial_state"]
	manifest["summary"] = {"total_ticks": data["total_ticks"], "winner_team": data["winner_team"]}
	var package: Dictionary = Loader.new().load_replay_package(manifest, data["events"], [])
	assert(package.get("ok", false))
	var scene = load("res://scenes/debug/CombatReplayScene.tscn").instantiate()
	scene.manifest_fixture_path = ""
	root.add_child(scene)
	await process_frame
	await process_frame
	scene.inject_replay_package(package)
	var panel = scene._debug_panel
	var controller = scene._controller
	assert(not panel._advanced)
	assert(not panel.get_node("LastEventPanel").visible)
	assert(panel._header_label.text == "Battle replay")
	assert(panel._timeline.editable)
	assert(not panel._next_tick_btn.visible)
	var down_index: int = -1
	var up_index: int = -1
	for i in range(data["events"].size()):
		if data["events"][i]["event_type"] == "DOWNED" and down_index < 0: down_index = i
		if data["events"][i]["event_type"] == "GET_UP_START" and up_index < 0: up_index = i
	assert(down_index >= 0 and up_index > down_index)
	controller.seek_to_event_index(down_index)
	assert(scene._health_rows["b0"]["state"].text == "On the ground")
	assert(scene._battle_log_text.text.contains("knocked"), "Same-tick knockdown must appear in the battle log")
	var target_visual: Node = controller._applier._combatants_by_id["b0"]._visual_3d
	var player: AnimationPlayer = Mapper.new().find_animation_player(target_visual)
	assert(player.callback_mode_process == AnimationMixer.ANIMATION_CALLBACK_MODE_PROCESS_MANUAL)
	var paused_pose: float = player.current_animation_position
	await create_timer(0.08).timeout
	assert(is_equal_approx(player.current_animation_position, paused_pose), "Pausing must freeze the skeleton too")
	controller.set_replay_speed(2.0)
	assert(is_equal_approx(float(panel._speed_option.get_selected_metadata()), 2.0))
	controller.play()
	controller._process(0.2)
	controller.pause()
	assert(not player.is_playing(), "At 2x speed a 400ms fall completes in 200ms playback time")
	assert(scene._health_rows["b0"]["state"].text == "On the ground")
	await _capture("downed")
	controller.seek_to_event_index(up_index)
	assert(scene._health_rows["b0"]["state"].text == "Getting up")
	await _capture("get-up")
	panel.seek_seconds(0)
	assert(controller._current_tick == 0)
	assert(not scene._battle_log_text.text.contains("knocked"), "Seeking backwards clears future log entries")
	panel._set_advanced(true)
	assert(panel.get_node("LastEventPanel").visible)
	assert(panel._next_tick_btn.visible)
	panel._set_advanced(false)
	controller.seek_to_event_index(data["events"].size() - 1)
	assert(panel._play_pause_btn.text == "Watch again")
	await _capture("finished")
	panel._play_pause_btn.pressed.emit()
	assert(controller._is_playing and controller._current_tick == 0)
	controller.pause()
	assert(not controller._is_playing)
	assert(scene.size.x <= root.size.x, "Player layout must fit the viewport")
	print("[PlayerReplayUI] PASS friendly controls, timeline/backward seek, downed/get-up cards, complete battle log, details toggle, replay restart and animation pause/speed")
	scene.queue_free()
	await process_frame
	quit(0)

func _capture(label: String) -> void:
	for i in range(4): await process_frame
	var output: String = OS.get_environment("ARENA_UI_CAPTURE")
	if output != "":
		await RenderingServer.frame_post_draw
		root.get_texture().get_image().save_png(output + "-" + label + ".png")
