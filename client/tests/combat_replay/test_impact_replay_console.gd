extends SceneTree

const Applier = preload("res://scripts/combat_replay/CombatEventApplier.gd")
const Mapper = preload("res://scripts/combat_replay/CombatAnimationMapper.gd")

class FakeVisual:
	extends Node
	var actions: Array[String] = []
	func play_timed_action(action: String, _timing: Dictionary = {}) -> void:
		actions.append(action)
	func play_logical_action(action: String) -> void:
		actions.append(action)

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
	var actors: Dictionary = {}
	for child in container.get_children():
		var cid := str(child.get("combatant_id"))
		var visual := FakeVisual.new()
		visuals[cid] = visual
		actors[cid] = child
		child.call("bind_3d_visual", visual)
	var reactions := 0
	var forced_moves := 0
	var jab := false
	var hook := false
	var counter := false
	for event in data["events"]:
		var payload: Dictionary = event.get("payload", {})
		var event_type := str(event["event_type"])
		var target_id := str(payload.get("target_id", ""))
		var before := Vector2.ZERO
		if event_type == "HIT_REACTION":
			before = actors[target_id].position_cm
		applier.apply_event(event)
		if event_type == "HIT_REACTION":
			reactions += 1
			assert(actors[target_id].position_cm == before, "HIT_REACTION must not mutate position")
			if payload["reaction"] != "none":
				assert(visuals[target_id].actions.back() == payload["animation_hint"])
			var variant := str(payload["attack_variant"])
			jab = jab or (variant == "jab" and int(payload["hit_stagger_ticks"]) == 0)
			hook = hook or (variant == "hook" and int(payload["applied_knockback_cm"]) > 0)
			counter = counter or (variant == "counter_punch" and int(payload["hit_stagger_ticks"]) > 0)
		if event_type == "MOVE" and payload.get("movement_reason") == "forced_knockback":
			forced_moves += 1
			var destination: Dictionary = payload["to"]
			assert(actors[str(event["actor_combatant_id"])].position_cm == Vector2(destination["x"], destination["z"]))
	assert(jab and hook and counter)
	for final_state in data["final_combatant_states"]:
		assert(actors[str(final_state["combatant_id"])].position_cm == Vector2(final_state["position_x_cm"], final_state["position_z_cm"]))
	var mapper := Mapper.new()
	for action in ["hit_light", "hit_medium", "hit_heavy", "hit_knockback"]:
		assert(mapper.canonical_action(action) == action)
		assert(mapper.scene_path_for_action(action) != "")
	print("[ImpactReplay] PASS reactions=%d forced_moves=%d; jab/hook/counter verified; final positions match server" % [reactions, forced_moves])
	for visual in visuals.values():
		visual.free()
	surface.queue_free()
	quit(0)
