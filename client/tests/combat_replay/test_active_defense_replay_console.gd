extends SceneTree

var Applier: GDScript
var Visual: GDScript
const Mapper = preload("res://scripts/combat_replay/CombatAnimationMapper.gd")
const Labels = preload("res://scripts/combat_replay/ReplayPresentationText.gd")

func _initialize() -> void:
	call_deferred("_run")

func _run() -> void:
	# This legacy fixture asserts English labels; the shipped default is UK.
	preload("res://scripts/arena/ArenaText.gd").set_locale("en")
	# --script is parsed before project autoloads; load the production model
	# after they exist, just as a normal game scene does.
	Applier = load("res://scripts/combat_replay/CombatEventApplier.gd")
	Visual = load("res://scripts/combat_replay/ReplayCombatant3D.gd")
	var data: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(OS.get_environment("ARENA_REPLAY_JSON")))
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
		var kind: String = event["event_type"]
		var payload: Dictionary = event.get("payload", {})
		var cid := str(payload.get("target_id", ""))
		var before := Vector2.ZERO
		if actors.has(cid):
			before = actors[cid].position_cm
		applier.apply_event(event)
		if kind == "DAMAGE" and payload.get("outcome") == "perfect_block" and actors[cid].posture_current > 0:
			assert(visuals[cid]._current_logical_action == "perfect_block", "Damage feedback must preserve the authoritative perfect-block pose")
		if kind in ["GUARD_ENTER", "GUARD_EXIT", "BLOCK", "PERFECT_BLOCK", "GUARD_BREAK", "POSTURE_DAMAGE", "POSTURE_RECOVERED"]:
			counts[kind] = int(counts.get(kind, 0)) + 1
			assert(actors[cid].position_cm == before, "Defense presentation cannot move actors")
			if kind == "GUARD_ENTER":
				assert(actors[cid].guard_active and visuals[cid].guard_active)
				assert(visuals[cid]._current_logical_action == "guard_idle", "GUARD_ENTER seq=%s target=%s actual=%s phase=%s tick=%s" % [event.seq,cid,visuals[cid]._current_logical_action,visuals[cid].knockdown_phase,event.tick])
				assert(Labels.fighter_state(actors[cid].get_debug_snapshot()) == "Guarding")
			if kind in ["GUARD_EXIT", "GUARD_BREAK"]:
				assert(not actors[cid].guard_active and not visuals[cid].guard_active)
			if kind in ["BLOCK", "PERFECT_BLOCK", "GUARD_BREAK"]:
				assert(visuals[cid]._current_logical_action == payload["animation_hint"], "seq=%s kind=%s expected=%s actual=%s phase=%s" % [event.get("seq"), kind, payload["animation_hint"], visuals[cid]._current_logical_action, visuals[cid].knockdown_phase])
			if payload.has("posture_after"):
				assert(is_equal_approx(actors[cid].posture_current, float(payload["posture_after"])))
	for state in data["final_combatant_states"]:
		var actor = actors[state["combatant_id"]]
		assert(actor.position_cm == Vector2(state["position_x_cm"], state["position_z_cm"]))
		assert(actor.hp == state["hp"])
		assert(is_equal_approx(actor.posture_current, float(state["posture_current"])))
	assert(int(counts.get("GUARD_ENTER", 0)) > 0)
	var phase_start: Dictionary = {"actor_combatant_id": "phase-test", "event_type": "ATTACK_START", "tick": 0,
		"payload": {"attack_type": "basic", "active_tick": 4, "recovery_until_tick": 9, "effective_attack_interval_ticks": 20}}
	assert(applier._should_play_attack_visual(phase_start))
	assert(applier._event_timing(phase_start)["duration_ms"] == 900.0)
	assert(applier._event_timing({"payload": {"counter": true, "recovery_ticks": 2, "effective_attack_interval_ticks": 20}})["duration_ms"] == 200.0)
	var phase_hit: Dictionary = phase_start.duplicate(true)
	phase_hit["event_type"] = "ATTACK"
	phase_hit["tick"] = 4
	assert(not applier._should_play_attack_visual(phase_hit), "Active tick must not restart a long-startup attack")
	phase_start["tick"] = 10
	phase_start["payload"]["active_tick"] = 14
	assert(applier._should_play_attack_visual(phase_start))
	var checkpoint = Visual.new()
	root.add_child(checkpoint)
	checkpoint.apply_runtime_state({"hp": 100, "guard_active": true, "posture_current": 42.0})
	assert(checkpoint.guard_active and checkpoint._current_logical_action == "guard_idle")
	checkpoint.free()
	var mapper := Mapper.new()
	for action in ["guard_idle", "block_light", "block_heavy", "perfect_block", "guard_break"]:
		assert(mapper.scene_path_for_action(action) != "")
		assert(mapper.action_loops(action) == (action == "guard_idle"))
	print("[ActiveDefenseReplay] PASS %s; HP/posture/positions match server; checkpoint guard restored" % counts)
	for visual in visuals.values():
		visual.free()
	surface.queue_free()
	quit(0)
