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
	var index := -1
	for i in range(data["events"].size()):
		var event: Dictionary = data["events"][i]
		if event["event_type"] == "ATTACK_START" and event["payload"].get("authorized_chain_transition", false):
			index = i
			break
	assert(index >= 0)
	var event: Dictionary = data["events"][index]
	var cid: String = event["actor_combatant_id"]
	controller.seek_to_event_index(index)
	assert(controller._applier._combatants_by_id[cid].chain_depth == 2)
	var frozen: float = controller._playback_time_ms
	controller._process(1.0)
	assert(controller._playback_time_ms == frozen)
	controller.set_replay_speed(2.0)
	controller.play()
	controller._process(0.05)
	controller.pause()
	var count: int = controller._applied_event_count
	var time: float = controller._playback_time_ms
	controller.seek_to_event_index(0)
	for actor in controller._applier._combatants_by_id.values():
		assert(actor.chain_depth == 0 and actor.initiative_until_tick == 0)
	controller.seek_to_event_index(index)
	controller.set_replay_speed(1.0)
	controller.play()
	controller._process(0.1)
	controller.pause()
	assert(controller._applied_event_count == count and is_equal_approx(controller._playback_time_ms, time))
	var state: Dictionary = {}
	for initial: Dictionary in data["initial_state"]["participants"]:
		if initial["combatant_id"] == cid: state = initial.duplicate(true)
	state.merge({"hp": 100, "state": "active", "chain_depth": 2, "attack_phase": "startup", "initiative_until_tick": int(event["tick"]) + 4, "initiative_reason": "successful_hit"}, true)
	var checkpoint: Dictionary = {"tick": event["tick"], "combatant_states": [state]}
	controller._applier.restore_checkpoint(data["initial_state"], checkpoint, {})
	controller._applier.rebuild_attack_presentation(data["events"], index + 1, checkpoint)
	var actor = controller._applier._combatants_by_id[cid]
	assert(actor.chain_depth == 2 and actor.initiative_reason == "successful_hit")
	var late: Dictionary = event.duplicate(true)
	late["event_type"] = "ATTACK"
	late["tick"] = event["payload"]["active_tick"]
	assert(not controller._applier._should_play_attack_visual(late), "Checkpoint lost lifecycle deduplication")
	print("[ChainUI] PASS pause, speed, backward seek, initiative/chain checkpoint, no active restart")
	scene.queue_free()
	await process_frame
	quit(0)
