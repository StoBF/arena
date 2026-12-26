extends SceneTree

const Loader = preload("res://scripts/combat_replay/CombatReplayLoader.gd")

func _initialize() -> void:
	call_deferred("_run")

func _stamp(controller, cid: String) -> Dictionary:
	var actor = controller._applier._combatants_by_id[cid]
	return {"zone": actor.last_hit_zone, "effects": actor._active_effects_by_key.duplicate(true), "hp": actor.hp, "position": actor.position_cm}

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
		if event["event_type"] == "DEBUFF_APPLIED" and event["payload"].get("localized_effect") == "LEG_HIT":
			index = i
			break
	assert(index >= 0)
	var event: Dictionary = data["events"][index]
	var cid: String = event["payload"]["target_id"]
	controller.seek_to_event_index(index)
	var stamp: Dictionary = _stamp(controller, cid)
	assert(stamp["zone"] == "LEGS" and not stamp["effects"].is_empty())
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
	assert(_stamp(controller, cid)["zone"] == "")
	controller.seek_to_event_index(index)
	assert(_stamp(controller, cid) == stamp)
	controller.set_replay_speed(1.0)
	controller.play()
	controller._process(0.1)
	controller.pause()
	assert(controller._applied_event_count == count and _stamp(controller, cid) == advanced)
	var state: Dictionary = {}
	for initial: Dictionary in data["initial_state"]["participants"]:
		if initial["combatant_id"] == cid: state = initial.duplicate(true)
	var checkpoint_effect: Dictionary = event["payload"].duplicate(true)
	checkpoint_effect["payload"] = {"hit_zone": checkpoint_effect["hit_zone"], "localized_effect": checkpoint_effect["localized_effect"]}
	checkpoint_effect.erase("hit_zone")
	checkpoint_effect.erase("localized_effect")
	state.merge({"hp": stamp["hp"], "state": "active", "last_hit_zone": "LEGS", "active_effects": [checkpoint_effect]}, true)
	controller._applier.restore_checkpoint(data["initial_state"], {"tick": event["tick"], "combatant_states": [state]}, {})
	var restored: Dictionary = _stamp(controller, cid)
	assert(restored["zone"] == "LEGS" and not restored["effects"].is_empty())
	assert(restored["effects"].values()[0]["hit_zone"] == "LEGS")
	controller.seek_to_event_index(data["events"].size() - 1)
	controller.seek_to_event_index(index)
	assert(_stamp(controller, cid) == stamp)
	print("[HitLocationUI] PASS pause, speed, backward/forward seek, zone/effect checkpoint")
	scene.queue_free()
	await process_frame
	quit(0)
