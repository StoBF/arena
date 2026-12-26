extends SceneTree
## Synthetic recorded presentation inputs, not an authoritative combined battle.
## Runs unmodified production classes and local imported rigs; records behavior.

const Mapper := preload("res://scripts/combat_replay/CombatAnimationMapper.gd")
var _controller: Node
var _surface: Control
var _container: Control
var _visual_root: Node3D
var _records: Array = []
var _corrections: Array = []
var _failures: Array[String] = []
var _mapper := Mapper.new()

func _initialize() -> void:
	call_deferred("_run")

func _initial() -> Dictionary:
	return {"tick_rate": 10, "participants": [
		{"combatant_id": "a0", "hero_id": 1, "display_name": "Audit A", "team_id": "a", "max_hp": 100, "starting_hp": 100, "starting_stamina": 50, "spawn_x_cm": 0, "spawn_z_cm": 0, "spawn_facing_deg": 0},
		{"combatant_id": "b0", "hero_id": 2, "display_name": "Audit B", "team_id": "b", "max_hp": 100, "starting_hp": 100, "starting_stamina": 50, "spawn_x_cm": 150, "spawn_z_cm": 0, "spawn_facing_deg": 180},
	]}

func _event(kind: String, seq: int, tick: int, payload: Dictionary = {}, actor: String = "a0", targets: Array = ["b0"]) -> Dictionary:
	return {"event_type": kind, "seq": seq, "tick": tick, "time_ms": tick * 100, "phase": "MID_FIGHT", "actor_combatant_id": actor, "target_ids": targets, "payload": payload, "presentation_hints": {}}

func _attack(seq: int = 0, tick: int = 0, action_id: String = "attack:one", duration: int = 1000) -> Dictionary:
	return _event("ATTACK_START", seq, tick, {"action_id": action_id, "attack_type": "basic", "animation_hint": "basic_jab", "duration_ms": duration})

func _package(events: Array = [], checkpoints: Array = []) -> Dictionary:
	return {"ok": true, "manifest": {"tick_rate": 10}, "initial_state": _initial(), "world_bounds_cm": {"min_x_cm": -1000, "max_x_cm": 1000, "min_z_cm": -1000, "max_z_cm": 1000}, "events": events, "checkpoints": checkpoints, "summary": {"total_ticks": 30}, "warnings": []}

func _reset(events: Array = [], checkpoints: Array = []) -> void:
	_controller.load_replay_package(_package(events, checkpoints))
	_controller.set_process(false)

func _applier():
	return _controller.get("_applier")

func _visual(cid: String = "a0") -> Node3D:
	return _applier().get("_combatants_by_id")[cid].get_3d_visual()

func _hero(cid: String = "a0") -> Node3D:
	return _visual(cid).get("_hero_visual")

func _player(cid: String = "a0") -> AnimationPlayer:
	return _mapper.find_animation_player(_hero(cid))

func _apply(event: Dictionary) -> void:
	_applier().apply_event(event)

func _time(milliseconds: float) -> void:
	_applier().set_replay_time(milliseconds, int(milliseconds / 100.0))

func _skeleton(root_node: Node) -> Skeleton3D:
	if root_node is Skeleton3D:
		return root_node as Skeleton3D
	for child in root_node.get_children():
		var found := _skeleton(child)
		if found != null:
			return found
	return null

func _features(root_node: Node) -> Dictionary:
	var result := {"animation_trees": 0, "active_animation_trees": 0, "ik_nodes": 0, "physical_bone_simulators": 0}
	var pending: Array[Node] = [root_node]
	while not pending.is_empty():
		var node: Node = pending.pop_back()
		if node is AnimationTree:
			result.animation_trees += 1
			result.active_animation_trees += 1 if node.active else 0
		if node.is_class("SkeletonIK3D"):
			result.ik_nodes += 1
		if node.is_class("PhysicalBoneSimulator3D"):
			result.physical_bone_simulators += 1
		for child in node.get_children():
			pending.append(child)
	return result

func _state(cid: String = "a0") -> Dictionary:
	var visual := _visual(cid)
	var hero := _hero(cid)
	var player := _player(cid)
	var skeleton := _skeleton(hero)
	var poses: Array = []
	if skeleton != null:
		for index in skeleton.get_bone_count():
			var p := skeleton.get_bone_pose_position(index)
			var q := skeleton.get_bone_pose_rotation(index)
			poses.append([skeleton.get_bone_name(index), p.x, p.y, p.z, q.x, q.y, q.z, q.w])
	# Godot clears current_animation on pause, while assigned_animation retains
	# the selected clip whose final pose remains visible.
	return {"actor": cid, "clip": str(player.assigned_animation) if player != null else "", "current_animation": str(player.current_animation) if player != null else "", "phase_seconds": player.current_animation_position if player != null else -1.0, "length_seconds": player.current_animation_length if player != null else 0.0, "speed": player.speed_scale if player != null else 0.0, "playing": player.is_playing() if player != null else false, "logical_action": visual.get("_current_logical_action"), "action_lock_until_ms": visual.get("_action_lock_until_ms"), "hero_deadline_ms": hero.get("_replay_animation_deadline_ms"), "hero_clock_ms": hero.get("_replay_animation_time_ms"), "accepted_attack_keys": _applier().get("_recent_attack_actions").keys(), "hp": visual.hp, "stamina": visual.stamina, "rig": hero.get_visual_status(), "features": _features(hero), "bones": poses}

func _check(condition: bool, label: String) -> void:
	if not condition:
		_failures.append(label)
		push_error("ANIMATION_AUDIT_SETUP_OR_REPRO_FAILURE " + label)

func _record(id: String, inputs: Array, before: Dictionary, after: Dictionary, reproduced: bool, note: String) -> void:
	var row := {"hypothesis": id, "input_kind": "synthetic_recorded_presentation_events", "authoritative_server_recording": false, "actor": "a0", "tick_rate": 10, "inputs": inputs, "before": before, "after": after, "reproduced": reproduced, "interpretation": note}
	_records.append(row)
	print("ANIMATION_AUDIT_FINDING " + JSON.stringify({"hypothesis": id, "reproduced": reproduced, "before_clip": before.clip, "after_clip": after.clip, "before_phase": before.phase_seconds, "after_phase": after.phase_seconds, "note": note}))

func _run() -> void:
	_surface = Control.new()
	_surface.size = Vector2(1000, 700)
	root.add_child(_surface)
	_container = Control.new()
	_surface.add_child(_container)
	_visual_root = Node3D.new()
	root.add_child(_visual_root)
	# --script compiles before autoloads exist; load nested Hero3D scenes only
	# after the read-only ClientSettings singleton has entered the tree.
	var controller_script := load("res://scripts/combat_replay/CombatReplayController.gd")
	_controller = controller_script.new()
	root.add_child(_controller)
	_controller.setup(_surface, _container)
	# Real applier creates the real ReplayCombatant/ReplayCombatant3D/Hero3D chain.
	# A plain root replaces only the unrelated arena/camera scene dependency.
	_applier().set("_combatant_root_3d", _visual_root)
	_reset()
	var loaded := _state()
	_check(not loaded.rig.uses_fallback and loaded.rig.has_animation_player and not loaded.bones.is_empty(), "real imported skeletal Hero3D rig required")
	if not _failures.is_empty():
		_finish()
		return
	_test_locomotion("MOVE")
	_test_locomotion("STOP")
	_test_repeat()
	_test_deadline()
	_test_hit()
	_test_seek()
	if ResourceLoader.exists("res://HeroActionDriver.gd"):
		_test_isolated_corrections()
	_finish()

func _test_locomotion(kind: String) -> void:
	_reset()
	var attack := _attack(0, 0, "attack:locked", 2000)
	_apply(attack)
	_time(100.0)
	var before := _state()
	var next := _event(kind, 1, 1, {"from": {"x": 0, "z": 0}, "to": {"x": 100, "z": 0}, "movement_duration_ms": 200, "movement_intent": "engage", "animation_hint": "move"})
	_apply(next)
	var after := _state()
	var replaced: bool = before.action_lock_until_ms > 100.0 and before.clip != after.clip
	_check(replaced, kind + " lock overwrite was not reproduced")
	_record(kind.to_lower() + "_overwrites_action_lock", [attack, next], before, after, replaced, "Locked action clip was replaced by a locomotion event; no claim this synthetic ordering is emitted by every server profile.")

func _test_repeat() -> void:
	_reset()
	var first := _attack()
	_apply(first)
	_time(100.0)
	var before := _state()
	_apply(first.duplicate(true))
	var duplicate := _state()
	_check(is_equal_approx(duplicate.phase_seconds, before.phase_seconds), "duplicate action must retain phase")
	var second := _attack(1, 1, "attack:two", 600)
	_apply(second)
	var after := _state()
	var no_restart: bool = after.clip == before.clip and after.phase_seconds > 0.0 and is_equal_approx(after.phase_seconds, before.phase_seconds)
	_check(no_restart, "distinct same-clip attack missing restart was not reproduced")
	_record("distinct_same_clip_attack_does_not_restart", [first, first.duplicate(true), second], before, after, no_restart, "Duplicate event correctly retains phase, but distinct action_id reaches the mapper and retains the same phase/speed too.")

func _test_deadline() -> void:
	_reset()
	var attack := _attack(0, 0, "attack:short", 100)
	_apply(attack)
	var hero := _hero()
	# Observe Hero3D directly before ReplayCombatant3D's later locomotion fallback.
	hero.advance_replay_animation_to(99.0)
	var before := _state()
	hero.advance_replay_animation_to(100.0)
	var after := _state()
	var jumped: bool = before.phase_seconds + 0.01 < after.length_seconds and is_equal_approx(after.phase_seconds, after.length_seconds) and not after.playing
	_check(jumped, "deadline-to-final-frame jump was not reproduced")
	_record("deadline_forces_final_clip_frame", [attack, {"advance_replay_animation_to": 99}, {"advance_replay_animation_to": 100}], before, after, jumped, "At the server-sized deadline the clamped-speed clip jumps to its final pose instead of trimming at its current phase.")

func _test_hit() -> void:
	_reset()
	var cast := _event("SKILL_CAST_START", 0, 0, {"skill_instance_id": 1001, "animation_hint": "skill_cast_start", "cast_duration_ms": 1500, "cast_time_ticks": 15})
	_apply(cast)
	_time(100.0)
	var before := _state()
	var hit := _event("HIT_REACTION", 1, 1, {"reaction": "flinch", "hit_stagger_ticks": 0, "interrupts_cast": false, "animation_hint": "hit_light", "hit_zone": "TORSO"}, "b0", ["a0"])
	_apply(hit)
	var after := _state()
	var replaced: bool = before.clip != after.clip and after.logical_action == "hit_body"
	_check(replaced, "non-interrupting flinch replacing cast pose was not reproduced")
	_record("hit_replaces_noninterrupted_cast_pose", [cast, hit], before, after, replaced, "Visual full-body cast clip is replaced despite interrupts_cast=false; gameplay cancellation is not inferred. Correct priority/resume policy needs a separate decision.")

func _test_seek() -> void:
	var attack := _attack(0, 0, "attack:checkpoint", 1000)
	var events := [attack, _event("PHASE_CHANGED", 1, 3), _event("PHASE_CHANGED", 2, 7)]
	var actor_state: Dictionary = _initial().participants[0].duplicate(true)
	actor_state.merge({"hp": 100, "stamina": 50, "state": "active", "control_state": "none", "attack_phase": "active"}, true)
	var checkpoint := {"tick": 3, "seq_after": 2, "combatant_states": [actor_state], "arena_state": {"phase": "MID_FIGHT"}}
	_reset(events, [checkpoint])
	_controller.seek_to_event_index(1)
	var continuous := _state()
	_controller.seek_to_event_index(2)
	_controller.seek_to_event_index(1)
	var restored := _state()
	var mismatch: bool = continuous.clip == restored.clip and not is_equal_approx(continuous.phase_seconds, restored.phase_seconds) and continuous.bones != restored.bones
	_check(mismatch, "checkpoint backward seek pose mismatch was not reproduced")
	_record("checkpoint_seek_pose_differs_from_forward_history", events + [{"checkpoint": checkpoint}], continuous, restored, mismatch, "Production controller checkpoint restore calls rebuild_attack_presentation with seek_to_end=true; same tick produces a different skeletal pose.")
	_controller.reset_replay()
	_controller.seek_to_event_index(1)
	var restarted := _state()
	var same: bool = continuous.clip == restarted.clip and is_equal_approx(continuous.phase_seconds, restarted.phase_seconds) and continuous.bones == restarted.bones
	_check(same, "full restart control must reproduce forward history")
	_record("full_restart_control", events, continuous, restarted, not same, "Control: full reset plus replay from origin reproduces the forward pose; the checkpoint shortcut is the demonstrated mismatch.")

func _action(id: String, start: int, end: int, logical: String = "basic_jab") -> Dictionary:
	return {"instance_id": id, "start_tick": start, "end_tick": end, "logical_action": logical, "tick_rate": 10}

func _corrected(id: String, before: Dictionary, after: Dictionary, passed: bool, note: String) -> void:
	_check(passed, "isolated correction: " + id)
	_corrections.append({"hypothesis": id, "passed": passed, "before": before, "after": after, "interpretation": note})
	print("ANIMATION_AUDIT_CORRECTION " + JSON.stringify({"hypothesis": id, "passed": passed, "before_phase": before.phase_seconds, "after_phase": after.phase_seconds, "note": note}))

func _test_isolated_corrections() -> void:
	var driver_script := load("res://HeroActionDriver.gd")
	_reset()
	var driver = driver_script.new()
	_check(driver.bind(_visual()).ok, "isolated driver binds actual Hero3D")
	var locked := _action("attack:locked", 0, 20)
	driver.sync(locked, 100.0, Vector3.ZERO)
	var before := _state()
	var starts: int = driver.get_snapshot().action_start_count
	driver.sync(locked, 100.0, Vector3(100, 0, 0))
	driver.sync(locked, 100.0, Vector3(100, 0, 0))
	var after := _state()
	_corrected("move_stop_preserve_selected_action", before, after, before.clip == after.clip and is_equal_approx(before.phase_seconds, after.phase_seconds) and starts == driver.get_snapshot().action_start_count and _visual().position.is_equal_approx(Vector3(1, 0, 0)), "Synthetic MOVE/STOP changes only presentation transform; action selection remains owned by the same instance.")
	_reset()
	driver = driver_script.new()
	driver.bind(_visual())
	var first := _action("attack:one", 0, 10)
	driver.sync(first, 100.0, Vector3.ZERO)
	before = _state()
	driver.sync(first, 100.0, Vector3.ZERO)
	_check(driver.get_snapshot().action_start_count == 1 and is_equal_approx(_state().phase_seconds, before.phase_seconds), "isolated same-ID retry preserves clip phase")
	driver.sync(_action("attack:two", 1, 7), 100.0, Vector3.ZERO)
	after = _state()
	_corrected("distinct_same_clip_restarts_once", before, after, before.clip == after.clip and is_zero_approx(after.phase_seconds) and driver.get_snapshot().action_start_count == 2, "The same two recorded IDs/windows now select distinct instances; the second starts at phase0 with its own duration.")
	_reset()
	driver = driver_script.new()
	driver.bind(_visual())
	var short_action := _action("attack:short", 0, 1)
	driver.sync(short_action, 99.0, Vector3.ZERO)
	before = _state()
	driver.sync(short_action, 100.0, Vector3.ZERO)
	after = _state()
	_corrected("deadline_does_not_jump_to_final_pose", before, after, is_equal_approx(before.phase_seconds, 0.198) and is_equal_approx(after.phase_seconds, 0.2) and after.phase_seconds < after.length_seconds, "At the identical100ms window the isolated owner samples0.2s using the existing speed cap; no final-frame seek occurs.")
	_reset()
	driver = driver_script.new()
	driver.bind(_visual())
	var checkpoint_action := _action("attack:checkpoint", 0, 10)
	driver.sync(checkpoint_action, 300.0, Vector3.ZERO)
	before = _state()
	driver.sync(checkpoint_action, 700.0, Vector3.ZERO)
	driver.sync(_action("other:hit", 7, 9, "hit_body"), 750.0, Vector3.ZERO)
	driver.sync(checkpoint_action, 300.0, Vector3.ZERO)
	after = _state()
	_corrected("backward_seek_restores_same_bone_pose", before, after, before.clip == after.clip and is_equal_approx(before.phase_seconds, after.phase_seconds) and before.bones == after.bones, "The same tick3 sample is independent of later clip history; no production checkpoint shortcut is used.")
	driver.sync(_action("restart:idle", 0, 30, "idle"), 0.0, Vector3.ZERO)
	driver.sync(checkpoint_action, 300.0, Vector3.ZERO)
	after = _state()
	_corrected("isolated_restart_restores_same_bone_pose", before, after, before.clip == after.clip and is_equal_approx(before.phase_seconds, after.phase_seconds) and before.bones == after.bones, "Reset-to-origin display action followed by the same absolute sample preserves all66 actual bone poses.")

func _finish() -> void:
	var output := {"schema": "hero_animation_ownership_audit_v1", "scope": "unmodified production presentation classes with synthetic recorded event inputs and local real rig", "failures": _failures, "records": _records, "isolated_corrections": _corrections}
	var args := OS.get_cmdline_user_args()
	if not args.is_empty():
		var file := FileAccess.open(args[0], FileAccess.WRITE)
		if file == null:
			_failures.append("cannot write explicit evidence output")
		else:
			file.store_string(JSON.stringify(output, "\t"))
			file.close()
	print("ANIMATION_AUDIT_RESULT " + JSON.stringify({"records": _records.size(), "isolated_corrections": _corrections.size(), "failures": _failures}))
	quit(0 if _failures.is_empty() else 1)
