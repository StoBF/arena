extends SceneTree

const Loader = preload("res://scripts/combat_replay/CombatReplayLoader.gd")
const Compatibility = preload("res://scripts/combat_replay/ReplayCompatibility.gd")

func _initialize() -> void:
	call_deferred("_run")

func _stamp(controller, panel) -> Dictionary:
	var result := {}
	for cid in controller._applier._combatants_by_id:
		var actor = controller._applier._combatants_by_id[cid]
		result[cid] = {"trauma": actor.zone_trauma.duplicate(true), "injuries": actor.injuries.duplicate(true),
			"hp": actor.hp, "position": actor.position_cm, "injury_labels": []}
		for zone in ["HEAD", "TORSO", "ARMS", "LEGS"]:
			result[cid]["injury_labels"].append(actor.injury_label(zone))
		# The actual UI formatter must reflect each reconstructed injury.
		var card: String = panel._format_combatant(actor.get_debug_snapshot(), controller._current_tick)
		for zone in actor.injuries:
			assert(actor.injury_label(zone) in card, "UI lost injury label")
	return result

func _run() -> void:
	var data: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(OS.get_environment("ARENA_REPLAY_JSON")))
	var manifest: Dictionary = data["initial_state"].duplicate(true)
	manifest["initial_state"] = data["initial_state"]
	manifest["summary"] = {"total_ticks": data["total_ticks"], "winner_team": data["winner_team"]}
	for field in ["replay_schema_version", "event_schema_version", "checkpoint_schema_version", "arena_schema_version"]:
		manifest[field] = 1
	manifest["engine_version"] = "combat-v2"
	var package: Dictionary = Loader.new().load_replay_package(manifest, data["events"], [])
	if not package.get("ok", false):
		push_error("[NaturalContract] rejected: %s" % str(package))
		quit(1)
		return
	assert(package["events"].size() == data["events"].size())
	var checkpoints := {0: true, data["events"].size() - 1: true}
	var critical_trauma := 0
	for i in range(package["events"].size()):
		var normalized: Dictionary = package["events"][i]
		var original: Dictionary = data["events"][i]
		assert(normalized["seq"] == original["seq"] and normalized["tick"] == original["tick"])
		assert(normalized["payload"] == original["payload"], "Loader changed gameplay payload")
		assert(Compatibility.new().event_policy(original["event_type"]) != "unknown")
		if original["event_type"] in ["INJURY_APPLIED", "INJURY_WORSENED"]:
			checkpoints[i] = true
		if original["event_type"] == "TRAUMA_CHANGED" and original["payload"].get("critical", false):
			critical_trauma += 1
	var scene = load("res://scenes/debug/CombatReplayScene.tscn").instantiate()
	scene.manifest_fixture_path = ""
	root.add_child(scene)
	await process_frame
	scene.inject_replay_package(package)
	var controller = scene._controller
	controller.set_process(false)
	var panel = scene.find_child("CombatReplayDebugPanel", true, false)
	if panel == null: panel = scene.find_child("DebugPanel", true, false)
	assert(panel != null)
	controller.reset_replay()
	var initial: Dictionary = _stamp(controller, panel)
	controller.play()
	controller._process(0.1)
	controller.pause()
	assert(controller._applied_event_count > 0, "Initial playback applied nothing")
	controller.reset_replay()
	var linear := {}
	for i in range(package["events"].size()):
		controller._apply_next_event()
		if checkpoints.has(i):
			controller._sync_visual_time()
			linear[i] = _stamp(controller, panel)
	for state in data["final_combatant_states"]:
		var actor = controller._applier._combatants_by_id[state["combatant_id"]]
		assert(actor.zone_trauma == state["zone_trauma"] and actor.injuries == state["injuries"])
		assert(actor.hp == state["hp"] and actor.position_cm == Vector2(state["position_x_cm"], state["position_z_cm"]))
	var indices: Array = checkpoints.keys()
	indices.sort()
	indices.reverse()
	for i in indices:
		controller.seek_to_event_index(i)
		assert(_stamp(controller, panel) == linear[i], "Backward seek differs from linear")
	indices.reverse()
	for i in indices:
		controller.seek_to_event_index(i)
		assert(_stamp(controller, panel) == linear[i], "Forward seek differs from linear")
	# Playing after the end exercises the player's restart path.
	controller.play()
	controller.pause()
	assert(_stamp(controller, panel) == initial, "Restart retained trauma")
	controller.seek_to_event_index(package["events"].size() - 1)
	assert(_stamp(controller, panel) == linear[package["events"].size() - 1])
	print("[NaturalContract] PASS real Loader, payload/order, linear/seek/restart/UI; critical trauma=%d" % critical_trauma)
	scene.queue_free()
	await process_frame
	quit(0)
