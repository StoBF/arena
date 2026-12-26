extends SceneTree

const Applier = preload("res://scripts/combat_replay/CombatEventApplier.gd")

class Recorder:
	extends Node
	var attacks: int = 0
	var last_action: String = ""
	func play_timed_action(action: String, _timing: Dictionary = {}) -> void:
		last_action = action
		if action.begins_with("basic_"): attacks += 1
	func play_logical_action(action: String) -> void:
		last_action = action

func _initialize() -> void:
	call_deferred("_run")

func _run() -> void:
	var data: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(OS.get_environment("ARENA_REPLAY_JSON")))
	var surface := Control.new()
	var container := Control.new()
	surface.add_child(container)
	root.add_child(surface)
	var applier = Applier.new()
	applier.configure(surface, container)
	applier.reset_replay(data["initial_state"], {})
	await process_frame
	var visuals: Dictionary = {}
	for actor in container.get_children():
		var visual := Recorder.new()
		root.add_child(visual)
		visuals[actor.combatant_id] = visual
		actor.bind_3d_visual(visual)
	var followups := 0
	for event in data["events"]:
		var cid: String = str(event.get("actor_combatant_id", ""))
		var payload: Dictionary = event.get("payload", {})
		var kind: String = event["event_type"]
		var before: int = visuals[cid].attacks if visuals.has(cid) else 0
		applier.apply_event(event)
		if kind == "BASIC_ATTACK_START" and payload.get("authorized_chain_transition", false):
			followups += 1
			assert(applier._combatants_by_id[cid].chain_depth == 2)
			assert(visuals[cid].attacks == before + 1, "Continuation did not begin its own action")
		if kind == "ATTACK" and payload.get("attack_type") == "basic":
			assert(visuals[cid].attacks == before, "Active tick restarted startup animation")
		if kind == "ATTACK_CANCELLED" and payload.get("reason") == "parried":
			assert(visuals[cid].last_action == "parry_deflected")
			var late: Dictionary = event.duplicate(true)
			late["event_type"] = "ATTACK"
			assert(not applier._should_play_attack_visual(late))
	for state in data["final_combatant_states"]:
		var actor = applier._combatants_by_id[state["combatant_id"]]
		assert(actor.hp == state["hp"])
		assert(actor.position_cm == Vector2(state["position_x_cm"], state["position_z_cm"]))
	assert(followups > 0)
	applier.reset_replay(data["initial_state"], {})
	for actor in applier._combatants_by_id.values():
		assert(actor.chain_depth == 0 and actor.initiative_until_tick == 0)
	print("[ChainReplay] PASS followups=%d; active_restarts=0 position_divergence=0" % followups)
	for visual in visuals.values(): visual.free()
	surface.queue_free()
	quit(0)
