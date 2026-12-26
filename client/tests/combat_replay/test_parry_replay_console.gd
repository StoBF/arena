extends SceneTree

const Applier = preload("res://scripts/combat_replay/CombatEventApplier.gd")
const Visual = preload("res://scripts/combat_replay/ReplayCombatant3D.gd")
const Mapper = preload("res://scripts/combat_replay/CombatAnimationMapper.gd")
const Formatter = preload("res://scripts/combat_replay/CombatLogFormatter.gd")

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
	var visuals: Dictionary = {}
	for actor in container.get_children():
		var cid := str(actor.combatant_id)
		actors[cid] = actor
		var visual = Visual.new()
		root.add_child(visual)
		visuals[cid] = visual
		actor.bind_3d_visual(visual)
	var counts: Dictionary = {}
	for event in data["events"]:
		var kind := str(event["event_type"])
		var cid := str(event.get("actor_combatant_id", ""))
		var payload: Dictionary = event.get("payload", {})
		var before := Vector2.ZERO
		if actors.has(cid): before = actors[cid].position_cm
		applier.apply_event(event)
		if kind in ["PARRY_START", "PARRY", "PARRY_FAILED"]:
			counts[kind] = int(counts.get(kind, 0)) + 1
			assert(actors[cid].position_cm == before, "Parry presentation moved a fighter")
			if actors[cid].knockdown_phase == "" and not actors[cid].is_dead:
				assert(visuals[cid]._current_logical_action == payload["animation_hint"], "Wrong parry pose at seq=%s: %s" % [event["seq"], visuals[cid]._current_logical_action])
			assert(Formatter.new().format_event(event).to_lower().contains("parr"))
		if kind == "ATTACK_CANCELLED" and payload.get("reason") == "parried":
			assert(actors[cid].position_cm == before)
			assert(visuals[cid]._current_logical_action == "parry_deflected")
			var late: Dictionary = event.duplicate(true)
			late["event_type"] = "ATTACK"
			assert(not applier._should_play_attack_visual(late), "Cancelled active animation restarted")
	for state in data["final_combatant_states"]:
		var actor = actors[state["combatant_id"]]
		assert(actor.position_cm == Vector2(state["position_x_cm"], state["position_z_cm"]))
		assert(actor.hp == state["hp"])
	assert(int(counts.get("PARRY_START", 0)) > 0)
	var mapper := Mapper.new()
	for action in ["parry_start", "parry_success", "parry_failed", "parry_deflected"]:
		assert(mapper.scene_path_for_action(action) != "")
	print("[ParryReplay] PASS %s %s; position_divergence=0 cancelled_restarts=0" % [path.get_file(), counts])
	for visual in visuals.values(): visual.free()
	surface.queue_free()
	quit(0)
