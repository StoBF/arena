extends SceneTree

const Applier = preload("res://scripts/combat_replay/CombatEventApplier.gd")

func _initialize() -> void:
	call_deferred("_run")

func _run() -> void:
	var path := OS.get_environment("ARENA_REPLAY_JSON")
	var data: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(path))
	var surface := Control.new()
	var container := Control.new()
	surface.add_child(container)
	root.add_child(surface)
	var applier = Applier.new()
	applier.configure(surface, container)
	applier.reset_replay(data["initial_state"], {})
	await process_frame
	var actors: Dictionary = {}
	for actor in container.get_children():
		actors[str(actor.combatant_id)] = actor
	var probe = Applier.new()
	probe._tick_duration_ms = applier._tick_duration_ms
	var starts: Dictionary = {}
	var commits := 0
	for event in data["events"]:
		var payload: Dictionary = event.get("payload", {})
		var kind := str(event["event_type"])
		if payload.has("active_tick") and kind in ["BASIC_ATTACK_START", "ATTACK_START", "ATTACK", "MISS", "DODGE"]:
			var key := "%s:%s:%s" % [event["actor_combatant_id"], payload.get("target_id"), payload["active_tick"]]
			var should_start: bool = probe._should_play_attack_visual(event)
			assert(should_start == not starts.has(key), "A lifecycle boundary restarted an attack: %s" % event)
			if should_start:
				starts[key] = true
				var timing: Dictionary = probe._event_timing(event)
				assert(timing["duration_ms"] == (int(payload["recovery_until_tick"]) - int(event["tick"])) * applier._tick_duration_ms)
			if kind == "ATTACK":
				commits += 1
		applier.apply_event(event)
	for state in data["final_combatant_states"]:
		var actor = actors[state["combatant_id"]]
		assert(actor.position_cm == Vector2(state["position_x_cm"], state["position_z_cm"]), "Replay position diverged from server")
		assert(actor.hp == state["hp"])
	assert(starts.size() > 0 and commits > 0)
	print("[RecoveryReplay] PASS %s starts=%d commits=%d position_divergence=0 lifecycle_restarts=0" % [path.get_file(), starts.size(), commits])
	surface.queue_free()
	quit(0)
