extends SceneTree

const Applier = preload("res://scripts/combat_replay/CombatEventApplier.gd")
const Visual = preload("res://scripts/combat_replay/ReplayCombatant3D.gd")
const Mapper = preload("res://scripts/combat_replay/CombatAnimationMapper.gd")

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
	var actors: Dictionary = {}
	var visuals: Dictionary = {}
	for actor in container.get_children():
		var cid := str(actor.combatant_id)
		actors[cid] = actor
		# Exercise the real replay visual state machine and installed animations.
		var visual = Visual.new()
		root.add_child(visual)
		visuals[cid] = visual
		actor.bind_3d_visual(visual)
	var falls := 0
	var recoveries := 0
	var forced_moves := 0
	var wall_hits := 0
	for event in data["events"]:
		var kind: String = event["event_type"]
		var payload: Dictionary = event.get("payload", {})
		var cid := str(payload.get("target_id", ""))
		var before := Vector2.ZERO
		if actors.has(cid):
			before = actors[cid].position_cm
		applier.apply_event(event)
		if kind in ["KNOCKDOWN", "DOWNED", "GET_UP_START", "GET_UP_COMPLETE", "WALL_IMPACT"]:
			assert(actors[cid].position_cm == before, "Reaction events must not move gameplay position")
		if kind == "KNOCKDOWN":
			falls += 1
			assert(visuals[cid].knockdown_phase == "downed")
			assert(visuals[cid]._current_logical_action == payload["animation_hint"])
		if kind == "GET_UP_START":
			assert(visuals[cid].knockdown_phase == "get_up")
			assert(visuals[cid]._current_logical_action == "get_up")
		if kind == "GET_UP_COMPLETE":
			recoveries += 1
			assert(visuals[cid].knockdown_phase == "")
			assert(visuals[cid]._current_logical_action == "idle")
		if kind == "WALL_IMPACT":
			wall_hits += 1
		if kind == "MOVE" and payload.get("movement_reason") == "forced_knockback":
			forced_moves += 1
			var destination: Dictionary = payload["to"]
			var moved_id: String = event["actor_combatant_id"]
			assert(actors[moved_id].position_cm == Vector2(destination["x"], destination["z"]))
		for visual in visuals.values():
			if visual.knockdown_phase != "" and not visual.is_dead:
				var held: String = visual._current_logical_action
				visual.play_logical_action("move")
				visual.play_logical_action("hit_body")
				visual.update_visual_locomotion(1.0)
				visual.return_to_idle_if_free()
				assert(visual._current_logical_action == held, "Downed/get-up pose must survive hits and locomotion")
	for final_state in data["final_combatant_states"]:
		assert(actors[final_state["combatant_id"]].position_cm == Vector2(final_state["position_x_cm"], final_state["position_z_cm"]))
	assert(falls > 0 and recoveries > 0 and wall_hits > 0)
	# Checkpoint restoration preserves both phases independently of ordinary state.
	var checkpoint_visual = Visual.new()
	root.add_child(checkpoint_visual)
	checkpoint_visual.apply_runtime_state({"hp": 1, "state": "idle", "is_downed": true, "knockdown_get_up_started": false, "position_x_cm": 123, "position_z_cm": 456})
	assert(checkpoint_visual.knockdown_phase == "downed")
	assert(checkpoint_visual._current_logical_action == "knockdown_back")
	checkpoint_visual.apply_runtime_state({"is_downed": true, "knockdown_get_up_started": true})
	assert(checkpoint_visual._current_logical_action == "get_up")
	assert(checkpoint_visual.position_cm == Vector2(123, 456))
	var mapper := Mapper.new()
	var player: AnimationPlayer = mapper.find_animation_player(checkpoint_visual)
	assert(player != null)
	var authoritative_position: Vector2 = checkpoint_visual.position_cm
	var world_position: Vector3 = checkpoint_visual.position
	checkpoint_visual.set_replay_time(0.0)
	checkpoint_visual.set_knockdown_phase("downed")
	checkpoint_visual.play_timed_action("knockdown_back", {"duration_ms": 400.0})
	checkpoint_visual.set_replay_time(410.0)
	assert(not player.is_playing(), "Fall finishes before get-up and holds its final pose")
	assert(checkpoint_visual._current_logical_action == "knockdown_back")
	checkpoint_visual.set_knockdown_phase("get_up")
	checkpoint_visual.play_timed_action("get_up", {"duration_ms": 200.0})
	assert(player.speed_scale >= 0.75 and player.speed_scale <= 2.0)
	checkpoint_visual.set_replay_time(620.0)
	assert(not player.is_playing(), "Get-up must finish within the server's two ticks")
	assert(checkpoint_visual.position_cm == authoritative_position)
	assert(checkpoint_visual.position == world_position, "Animation must not move the authoritative visual root")
	checkpoint_visual.free()
	for action in ["knockdown_front", "knockdown_back", "get_up"]:
		assert(mapper.canonical_action(action) == action)
		assert(not mapper.action_loops(action))
		assert(mapper.scene_path_for_action(action) != "")
	print("[KnockdownReplay] PASS falls=%d recoveries=%d wall_hits=%d forced_moves=%d; hold/get-up/checkpoints verified; no position divergence" % [falls, recoveries, wall_hits, forced_moves])
	for visual in visuals.values():
		visual.free()
	surface.queue_free()
	quit(0)
