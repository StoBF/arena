extends SceneTree

const Applier = preload("res://scripts/combat_replay/CombatEventApplier.gd")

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
	var applied := 0
	var worsened := 0
	for event in data["events"]:
		var p: Dictionary = event.get("payload", {})
		var actor = applier._combatants_by_id.get(str(p.get("target_id", "")))
		var before: Vector2 = actor.position_cm if actor != null else Vector2.ZERO
		applier.apply_event(event)
		if event["event_type"] in ["TRAUMA_CHANGED", "INJURY_APPLIED", "INJURY_WORSENED"]:
			assert(is_equal_approx(actor.zone_trauma[p["hit_zone"]], p["trauma_after"]))
			assert(actor.position_cm == before, "Injury changed movement authority")
			if event["event_type"] != "TRAUMA_CHANGED":
				assert(actor.injuries[p["hit_zone"]] == p["severity"])
				assert("injury" in actor.injury_label(p["hit_zone"]))
				assert("trauma" not in actor._detail_label.text.to_lower())
				applied += int(event["event_type"] == "INJURY_APPLIED")
				worsened += int(event["event_type"] == "INJURY_WORSENED")
	for state in data["final_combatant_states"]:
		var actor = applier._combatants_by_id[state["combatant_id"]]
		assert(actor.injuries == state["injuries"])
		assert(actor.zone_trauma == state["zone_trauma"])
		assert(actor.hp == state["hp"])
		assert(actor.position_cm == Vector2(state["position_x_cm"], state["position_z_cm"]))
	applier.restore_checkpoint(data["initial_state"], {"tick": data["total_ticks"], "combatant_states": data["final_combatant_states"]}, {})
	for state in data["final_combatant_states"]:
		var actor = applier._combatants_by_id[state["combatant_id"]]
		assert(actor.injuries == state["injuries"] and actor.zone_trauma == state["zone_trauma"])
	applier.reset_replay(data["initial_state"], {})
	for actor in applier._combatants_by_id.values():
		assert(actor.injuries.is_empty())
		for value in actor.zone_trauma.values(): assert(value == 0)
	assert(applied > 0)
	print("[TraumaReplay] PASS applied=%d worsened=%d exact trauma/injury/HP/position checkpoint/reset" % [applied, worsened])
	surface.queue_free()
	quit(0)
