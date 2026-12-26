extends SceneTree

const Loader = preload("res://scripts/combat_replay/CombatReplayLoader.gd")

func _initialize() -> void:
	call_deferred("_run")

func _stamp(controller, cid: String) -> Dictionary:
	var actor = controller._applier._combatants_by_id[cid]
	return {"trauma": actor.zone_trauma.duplicate(true), "injuries": actor.injuries.duplicate(true), "hp": actor.hp, "position": actor.position_cm}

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
	var upgrade := -1
	for i in range(data["events"].size()):
		var event: Dictionary = data["events"][i]
		if event["event_type"] == "INJURY_APPLIED" and index < 0: index = i
		if event["event_type"] == "INJURY_WORSENED" and upgrade < 0: upgrade = i
	assert(index >= 0 and upgrade > index)
	var event: Dictionary = data["events"][index]
	var cid: String = event["payload"]["target_id"]
	controller.seek_to_event_index(index)
	var stamp: Dictionary = _stamp(controller, cid)
	assert(not stamp["injuries"].is_empty())
	var panel = scene.find_child("CombatReplayDebugPanel", true, false)
	if panel == null:
		panel = scene.find_child("DebugPanel", true, false)
	assert(panel != null)
	var card: String = panel._format_combatant(controller._applier._combatants_by_id[cid].get_debug_snapshot(), int(event["tick"]))
	assert("injury (Minor)" in card and "trauma" not in card.to_lower())
	var frozen: float = controller._playback_time_ms
	controller._process(1.0)
	assert(controller._playback_time_ms == frozen and _stamp(controller, cid) == stamp)
	controller.set_replay_speed(2.0)
	controller.play()
	controller._process(0.05)
	controller.pause()
	var advanced: Dictionary = _stamp(controller, cid)
	var count: int = controller._applied_event_count
	controller.seek_to_event_index(0)
	assert(_stamp(controller, cid)["injuries"].is_empty())
	controller.seek_to_event_index(index)
	assert(_stamp(controller, cid) == stamp)
	controller.set_replay_speed(1.0)
	controller.play()
	controller._process(0.1)
	controller.pause()
	assert(controller._applied_event_count == count and _stamp(controller, cid) == advanced)
	controller.seek_to_event_index(upgrade)
	var upgraded_id: String = data["events"][upgrade]["payload"]["target_id"]
	var upgraded: Dictionary = _stamp(controller, upgraded_id)
	controller.seek_to_event_index(index)
	assert(_stamp(controller, cid) == stamp)
	controller.seek_to_event_index(upgrade)
	assert(_stamp(controller, upgraded_id) == upgraded)
	controller.seek_to_event_index(data["events"].size() - 1)
	for state in data["final_combatant_states"]:
		var actor = controller._applier._combatants_by_id[state["combatant_id"]]
		assert(actor.injuries == state["injuries"] and actor.zone_trauma == state["zone_trauma"])
	print("[TraumaUI] PASS pause, speed, backward/forward seek across application and upgrade")
	scene.queue_free()
	await process_frame
	quit(0)
