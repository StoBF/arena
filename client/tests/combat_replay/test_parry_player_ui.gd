extends SceneTree

const Loader = preload("res://scripts/combat_replay/CombatReplayLoader.gd")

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
	scene.inject_replay_package(package)
	var controller = scene._controller
	controller.set_process(false)
	var seen: Dictionary = {}
	for i in range(data["events"].size()):
		var event: Dictionary = data["events"][i]
		var kind: String = event["event_type"]
		if kind not in ["PARRY_START", "PARRY", "PARRY_FAILED"] or seen.has(kind): continue
		seen[kind] = true
		controller.seek_to_event_index(i)
		var cid: String = event["actor_combatant_id"]
		assert(scene._health_rows[cid]["state"].text == ("Parrying" if kind == "PARRY_START" else "Recovering"))
		assert(scene._battle_log_text.text.to_lower().contains("parr"))
		var frozen_time: float = controller._playback_time_ms
		controller.pause()
		controller._process(1.0)
		assert(controller._playback_time_ms == frozen_time)
		controller.set_replay_speed(2.0)
		controller.play()
		controller._process(0.05)
		controller.pause()
		var fast_count: int = controller._applied_event_count
		var fast_time: float = controller._playback_time_ms
		controller.seek_to_event_index(0)
		controller.seek_to_event_index(i)
		controller.set_replay_speed(1.0)
		controller.play()
		controller._process(0.1)
		controller.pause()
		assert(controller._applied_event_count == fast_count)
		assert(is_equal_approx(controller._playback_time_ms, fast_time))
	assert(seen.size() == 3)
	controller.seek_to_event_index(0)
	for actor in controller._applier._combatants_by_id.values():
		assert(actor.parry_active_until_tick == 0 and actor.parry_recovery_until_tick == 0)
	# Checkpoint poses use server state, including failed versus successful recovery.
	var state: Dictionary = data["final_combatant_states"][0].duplicate(true)
	state["hp"] = 100
	state["state"] = "ready"
	state["is_downed"] = false
	state["control_state"] = "none"
	state["parry_target_id"] = null
	state["parry_recovery_until_tick"] = 13
	for outcome in ["success", "failed"]:
		state["last_parry_outcome"] = outcome
		controller._applier.restore_checkpoint(data["initial_state"], {"tick": 10, "combatant_states": [state]}, {})
		var actor = controller._applier._combatants_by_id[state["combatant_id"]]
		assert(actor.current_action == "parry_" + outcome)
	print("[ParryUI] PASS labels/log, pause, 1x/2x timing, backward seek and recovery checkpoints")
	scene.queue_free()
	await process_frame
	quit(0)
