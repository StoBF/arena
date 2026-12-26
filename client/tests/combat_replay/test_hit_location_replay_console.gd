extends SceneTree

const Applier = preload("res://scripts/combat_replay/CombatEventApplier.gd")
const Mapper = preload("res://scripts/combat_replay/CombatAnimationMapper.gd")

class Recorder:
	extends Node
	var last_action: String = ""
	func play_timed_action(action: String, _timing: Dictionary = {}) -> void:
		last_action = action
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
	var zones: Dictionary = {}
	var effects := 0
	for event in data["events"]:
		var payload: Dictionary = event.get("payload", {})
		var kind: String = event["event_type"]
		var target_id: String = str(payload.get("target_id", ""))
		var actor = applier._combatants_by_id.get(target_id)
		var before: Vector2 = actor.position_cm if actor != null else Vector2.ZERO
		applier.apply_event(event)
		if kind == "DAMAGE" and payload.has("hit_zone"):
			zones[payload["hit_zone"]] = true
			assert(actor.last_hit_zone == payload["hit_zone"])
			assert(actor.hp == payload["remaining_hp"])
		if kind == "HIT_REACTION":
			assert(actor.position_cm == before, "Zone reaction moved authority")
		if kind == "DEBUFF_APPLIED" and payload.has("localized_effect"):
			effects += 1
			var found := false
			for effect in actor._active_effects_by_key.values():
				if effect.get("effect_instance_id") == payload["effect_instance_id"]:
					found = true
					assert(effect.get("hit_zone") == payload["hit_zone"])
			assert(found)
	for state in data["final_combatant_states"]:
		var actor = applier._combatants_by_id[state["combatant_id"]]
		assert(actor.hp == state["hp"])
		assert(actor.position_cm == Vector2(state["position_x_cm"], state["position_z_cm"]))
		assert(actor.last_hit_zone == str(state["last_hit_zone"] if state["last_hit_zone"] != null else ""))
	# Presentation contract uses synthetic light reactions only; gameplay zones above came from AI.
	var cid: String = applier._combatants_by_id.keys()[0]
	var actor = applier._combatants_by_id[cid]
	actor.set_hp(100)
	for zone in ["HEAD", "TORSO", "ARMS", "LEGS"]:
		applier._apply_hit_reaction({"payload": {"target_id": cid, "hit_zone": zone, "reaction": "flinch", "animation_hint": "hit_light"}})
		assert(visuals[cid].last_action == {"HEAD": "hit_head", "TORSO": "hit_body", "ARMS": "hit_arm", "LEGS": "hit_leg"}[zone])
	var mapper := Mapper.new()
	for action in ["hit_arm", "hit_leg"]:
		assert(mapper._select_animation_name(PackedStringArray(["Fighting Idle", "combat/hit_body"]), action) == &"combat/hit_body")
	assert(mapper.scene_path_for_action("hit_arm") == mapper.scene_path_for_action("hit_body"))
	assert(mapper.scene_path_for_action("hit_leg") == mapper.scene_path_for_action("hit_body"))
	applier.reset_replay(data["initial_state"], {})
	for clean in applier._combatants_by_id.values():
		assert(clean.last_hit_zone == "" and clean._active_effects_by_key.is_empty())
	assert(zones.size() == 4 and effects > 0)
	print("[HitLocationReplay] PASS zones=4 effects=%d HP/position divergence=0 fallback=ok" % effects)
	for visual in visuals.values(): visual.free()
	surface.queue_free()
	quit(0)
