extends SceneTree
## Actual A1.5 recording + real imported Hero3D players and 66-bone poses.
## Direct driver controls at the end are explicitly synthetic presentation inputs;
## they never modify the validated recording or claim additional server events.

const RECORDING_PATH := "res://fixtures/authoritative_encounter.json"
const POLICY := "locomotion_visual_policy_v1"
const POSE_EPSILON := 0.00001
const SEAM_TICK_EPSILON := 0.0001
var _checks := 0
var _failures := 0
var _recording: Dictionary = {}
var _original_bytes := ""


func _initialize() -> void:
	_run.call_deferred()


func _check(condition: bool, label: String) -> void:
	_checks += 1
	if condition:
		print("PASS " + label)
	else:
		_failures += 1
		push_error("FAIL " + label)


func _finish() -> void:
	print("LOCOMOTION_SCENE_TESTS checks=%d failures=%d" % [_checks, _failures])
	quit(0 if _failures == 0 else 1)


func _run() -> void:
	_original_bytes = FileAccess.get_file_as_string(RECORDING_PATH)
	var parsed: Variant = JSON.parse_string(_original_bytes)
	_check(parsed is Dictionary, "unchanged authentic A1.5 recording loads")
	if not parsed is Dictionary:
		_finish()
		return
	_recording = parsed
	var packed: PackedScene = load("res://main.tscn") as PackedScene
	_check(packed != null, "isolated scene loads after autoload initialization")
	if packed == null:
		_finish()
		return
	var viewer = packed.instantiate()
	root.add_child(viewer)
	viewer.set_playing(false)
	await process_frame
	_check(viewer.get_visual_snapshot().validated, "complete original combined contract remains valid")
	if not viewer.get_visual_snapshot().validated:
		viewer.queue_free()
		await process_frame
		_finish()
		return
	_test_all_recorded_seams(viewer)
	_test_speed_direction_and_stops(viewer)
	_test_combat_and_overlay(viewer)
	_test_seek_and_checkpoint(viewer)
	_test_clock_controls(viewer)
	_test_absolute_world_and_resources(viewer)
	_test_synthetic_driver_loop_and_priority(viewer)
	_check(FileAccess.get_file_as_string(RECORDING_PATH) == _original_bytes, "all controls leave authoritative fixture bytes unchanged")
	_check(viewer.get("_recording") == _recording, "no gameplay action, movement, resource, or ordering row was added or changed")
	viewer.queue_free()
	await process_frame
	_finish()


func _state(viewer: Node, id: String = "a0") -> Dictionary:
	return viewer.drivers[id].get_snapshot()


func _all_poses(viewer: Node) -> Dictionary:
	var result := {}
	for id in viewer.drivers:
		result[id] = _state(viewer, id)
	return result


func _player(node: Node) -> AnimationPlayer:
	if node is AnimationPlayer:
		return node as AnimationPlayer
	for child in node.get_children():
		var found: AnimationPlayer = _player(child)
		if found != null:
			return found
	return null


func _pose_delta(first: Dictionary, second: Dictionary) -> float:
	if first.pose.size() != second.pose.size():
		return INF
	var maximum := 0.0
	for index in first.pose.size():
		var a: Transform3D = first.pose[index]
		var b: Transform3D = second.pose[index]
		maximum = maxf(maximum, a.origin.distance_to(b.origin))
		maximum = maxf(maximum, a.basis.x.distance_to(b.basis.x))
		maximum = maxf(maximum, a.basis.y.distance_to(b.basis.y))
		maximum = maxf(maximum, a.basis.z.distance_to(b.basis.z))
	return maximum


func _same_pose(first: Dictionary, second: Dictionary) -> bool:
	return first.instance_id == second.instance_id and first.clip == second.clip and absf(first.clip_time - second.clip_time) <= POSE_EPSILON and _pose_delta(first, second) <= POSE_EPSILON and (first.world_position as Vector3).distance_to(second.world_position) <= POSE_EPSILON


func _check_poses(viewer: Node, expected: Dictionary, label: String) -> void:
	for id in expected:
		_check(_same_pose(expected[id], _state(viewer, id)), label + " " + id)


func _vector(value: Array) -> Vector3:
	return Vector3(float(value[0]), float(value[1]), float(value[2]))


func _test_all_recorded_seams(viewer: Node) -> void:
	var count := 0
	var max_bone_jump := 0.0
	var max_phase_error := 0.0
	for actor in _recording.initial_actors:
		var previous := {}
		for action in _recording.actions:
			if action.actor_id != actor.id or action.action_type != "move":
				continue
			if not previous.is_empty() and previous.animation_hint == "run" and action.animation_hint == "run" and previous.end_tick == action.start_tick:
				var previous_event: Dictionary = _recording.ordinary_events[int(previous.start_seq)]
				var event: Dictionary = _recording.ordinary_events[int(action.start_seq)]
				if previous_event.payload.to == event.payload.from:
					count += 1
					var label: String = "%s seq%d→%d" % [actor.id, previous.start_seq, action.start_seq]
					viewer.seek_tick(float(action.start_tick) - SEAM_TICK_EPSILON)
					var before: Dictionary = _state(viewer, actor.id)
					var before_gait: Dictionary = viewer.timeline.get_snapshot().gaits[actor.id]
					viewer.seek_tick(float(action.start_tick) + SEAM_TICK_EPSILON)
					var after: Dictionary = _state(viewer, actor.id)
					var after_gait: Dictionary = viewer.timeline.get_snapshot().gaits[actor.id]
					_check(before.pose.size() == 66 and after.pose.size() == 66 and not after.fallback, "real imported skeleton at seam " + label)
					_check(before.instance_id == previous.instance_id and after.instance_id == action.instance_id, "original distinct MOVE identities remain visible " + label)
					_check(before_gait.active and after_gait.active and before_gait.gait_session_id == after_gait.gait_session_id and not after_gait.gait_session_id.is_empty(), "compatible MOVE seam keeps one gait session " + label)
					_check(after.gait_session_id == after_gait.gait_session_id and before.clip == after.clip and before.action_start_count == after.action_start_count, "MOVE identity change does not restart actual clip " + label)
					var player: AnimationPlayer = _player(viewer.combatants[actor.id])
					var length: float = player.current_animation_length
					var expected_time: float = fposmod(float(after_gait.phase_clock_seconds), length)
					var phase_error: float = absf(float(after.clip_time) - expected_time)
					max_phase_error = maxf(max_phase_error, phase_error)
					_check(length > 0.0 and phase_error <= POSE_EPSILON and after_gait.phase_clock_seconds > before_gait.phase_clock_seconds, "actual clip follows integrated absolute gait clock " + label)
					var bone_jump := _pose_delta(before, after)
					max_bone_jump = maxf(max_bone_jump, bone_jump)
					_check(bone_jump < 0.005, "66-bone sample remains continuous over 20 microseconds " + label)
			previous = action
	_check(count == 40, "all 40 authentic connected consecutive run boundaries were inspected")
	print("LOCOMOTION_SEAMS " + JSON.stringify({"count": count, "sample_gap_ms": 0.02, "max_bone_component_delta": max_bone_jump, "max_absolute_clip_time_error_seconds": max_phase_error}, "", true, true))


func _test_speed_direction_and_stops(viewer: Node) -> void:
	viewer.seek_tick(-1.0)
	_check(not viewer.timeline.get_snapshot().gaits.a0.active and _state(viewer).logical_action == "idle", "before activation actor is idle without gait")
	viewer.seek_tick(1.5)
	var fast: Dictionary = viewer.timeline.get_snapshot().gaits.a0
	viewer.seek_tick(2.5)
	var slow: Dictionary = viewer.timeline.get_snapshot().gaits.a0
	_check(fast.current_speed_cm_s == 750.0 and slow.current_speed_cm_s == 500.0 and fast.reference_speed_cm_s == 750.0, "speed facts use recorded centimetres and seconds")
	_check(fast.gait_session_id == slow.gait_session_id and fast.playback_rate == 1.0 and slow.playback_rate == 0.75, "same session integrates speed change through declared rate clamp")
	viewer.seek_tick(0.5)
	var curve_before: Dictionary = viewer.timeline.get_snapshot()
	viewer.seek_tick(2.5)
	var curve_after: Dictionary = viewer.timeline.get_snapshot()
	_check(curve_before.gaits.b0.gait_session_id == curve_after.gaits.b0.gait_session_id and curve_before.motion.b0.facing_deg != curve_after.motion.b0.facing_deg, "real curved movement and facing changes retain gait identity")
	viewer.seek_tick(11.5)
	var stopped: Dictionary = viewer.timeline.get_snapshot()
	_check(stopped.actions.b0.action_type == "idle" and not stopped.gaits.b0.active, "real gap ends movement and selects idle")
	var old_id: String = stopped.gaits.b0.gait_session_id
	viewer.seek_tick(17.5)
	var restarted: Dictionary = viewer.timeline.get_snapshot()
	_check(restarted.gaits.b0.active and restarted.gaits.b0.gait_session_id != old_id and restarted.gaits.b0.session_start_tick == 17, "idle-to-move begins new session at genuine next MOVE")
	viewer.seek_tick(2.5)
	_check(not viewer.timeline.get_snapshot().motion.e0.moving and viewer.timeline.get_snapshot().actions.e0.action_type == "move", "existing completed-frame hold convention remains explicit")


func _test_combat_and_overlay(viewer: Node) -> void:
	for pair in [[4.5, "c0", "hit"], [17.5, "a0", "attack"], [60.5, "c0", "knockdown"], [67.5, "c0", "get_up"]]:
		viewer.seek_tick(float(pair[0]))
		var state: Dictionary = viewer.timeline.get_snapshot()
		_check(state.actions[pair[1]].action_type == pair[2] and not _state(viewer, pair[1]).clip.is_empty(), "existing full-body priority retained: " + str(pair))
	viewer.seek_tick(17.5)
	var first: Dictionary = _state(viewer)
	viewer.seek_tick(19.0)
	var second: Dictionary = _state(viewer)
	_check(first.clip == second.clip and first.instance_id != second.instance_id and second.clip_time == 0.0, "gait continuity does not merge repeated same-clip attacks")
	viewer.seek_tick(19.0)
	_check(_same_pose(second, _state(viewer)) and second.action_start_count == _state(viewer).action_start_count, "reprocessing the same attack stays idempotent")
	viewer.seek_tick(72.5)
	var priority: Dictionary = viewer.timeline.get_snapshot()
	_check(priority.gaits.e0.active and priority.actions.e0.action_type == "hit" and priority.gaits.e0.active_move_start_seq == 418, "genuine run under hit keeps independent logical gait without changing full-body priority")
	viewer.seek_tick(0.5)
	_check(viewer.timeline.get_snapshot().gaits.a0.active and viewer.overlay.get_snapshot().source_count == 1 and viewer.overlay.get_snapshot().link_count == 1, "source/link activation coexists with first genuine movement session")
	viewer.seek_tick(69.9999)
	var before: Dictionary = _state(viewer, "c0")
	var gait_before: Dictionary = viewer.timeline.get_snapshot().gaits.c0
	viewer.seek_tick(70.0001)
	var after: Dictionary = _state(viewer, "c0")
	_check(before.gait_session_id == after.gait_session_id and after.action_start_count == before.action_start_count and viewer.timeline.get_snapshot().gaits.c0.phase_clock_seconds > gait_before.phase_clock_seconds, "recorded link expiry does not restart continuing C locomotion")
	_check(viewer.overlay.get_snapshot().link_count == 0 and viewer.overlay.get_snapshot().source_count == 1, "expiry removes link and preserves source aura")
	viewer.seek_tick(70.5)
	var poses := _all_poses(viewer)
	var resources: Dictionary = viewer.get_visual_snapshot().resources
	for enabled in [false, true]:
		viewer.set_overlay_enabled(enabled)
		_check_poses(viewer, poses, "overlay toggle cannot change gait/action pose")
	_check(viewer.get_visual_snapshot().resources == resources, "overlay never heals or debits presentation resources")
	viewer.seek_tick(80.5)
	_check(viewer.overlay.get_snapshot().node_count == 1 and viewer.timeline.get_snapshot().actions.a0.action_type == "attack", "source expiry leaves no orphan effects and preserves independent action")


func _test_seek_and_checkpoint(viewer: Node) -> void:
	viewer.seek_tick(1.25)
	var checkpoint: Dictionary = viewer.timeline.create_checkpoint()
	viewer.set_playing(true)
	for step in range(17):
		viewer.timeline.advance(0.025)
		viewer.call("_sync")
	viewer.set_playing(false)
	var expected: Dictionary = viewer.timeline.get_snapshot()
	var poses := _all_poses(viewer)
	var overlay: Dictionary = viewer.overlay.get_snapshot()
	_check(is_equal_approx(expected.position_tick, 5.5), "continuous playback crosses several authoritative MOVE boundaries")
	for target in [70.5, 0.5, 60.5, 5.5, 5.5]:
		viewer.seek_tick(target)
	_check(viewer.timeline.get_snapshot() == expected, "backward/forward/repeated seek restores exact gait and action state")
	_check_poses(viewer, poses, "backward/forward/repeated seek restores 66-bone poses")
	_check(viewer.overlay.get_snapshot() == overlay, "seek restores exact overlay geometry without orphans")
	viewer.seek_tick(75.5)
	var restored: Dictionary = viewer.timeline.seek_from_checkpoint(checkpoint, 5.5)
	_check(restored.ok, "experimental checkpoint restores gait and advances suffix")
	viewer.call("_sync")
	_check(viewer.timeline.get_snapshot() == expected, "checkpoint suffix matches continuous logical gait state")
	_check_poses(viewer, poses, "checkpoint suffix matches actual clip and bones")
	_check(viewer.overlay.get_snapshot() == overlay, "checkpoint suffix matches overlay endpoints and node identities")
	viewer.restart_viewer()
	_check(viewer.overlay.get_snapshot().node_count == 1 and not viewer.timeline.get_snapshot().gaits.a0.active, "restart clears gait and effect ownership")
	viewer.seek_tick(5.5)
	_check(viewer.timeline.get_snapshot() == expected, "restart and direct seek reconstruct identical gait")
	_check_poses(viewer, poses, "restart and direct seek reconstruct identical actual pose")


func _test_clock_controls(viewer: Node) -> void:
	viewer.seek_tick(1.5)
	viewer.set_playing(false)
	var paused: Dictionary = viewer.timeline.get_snapshot()
	var poses := _all_poses(viewer)
	viewer.timeline.advance(2.0)
	viewer.call("_sync")
	_check(viewer.timeline.get_snapshot() == paused, "pause freezes absolute gait clock")
	_check_poses(viewer, poses, "pause freezes actual gait bones")
	viewer.set_playing(true)
	_check(viewer.set_speed(2.0), "playback speed control accepted without changing server clock units")
	viewer.timeline.advance(0.025)
	viewer.call("_sync")
	viewer.set_playing(false)
	viewer.set_speed(1.0)
	var resumed := _all_poses(viewer)
	_check(is_equal_approx(viewer.timeline.get_snapshot().position_tick, 2.0), "resume at2x crosses genuine MOVE boundary using timeline time")
	viewer.seek_tick(70.0)
	viewer.seek_tick(2.0)
	_check_poses(viewer, resumed, "speed-scaled playback and direct seek have identical gait pose")


func _test_absolute_world_and_resources(viewer: Node) -> void:
	var max_world_error := 0.0
	for tick in [0.0, 0.5, 1.5, 2.5, 3.5, 10.5, 17.5, 47.5, 60.5, 69.5, 70.5, 72.5, 79.5, 80.5, 81.0]:
		viewer.seek_tick(tick)
		var state: Dictionary = viewer.timeline.get_snapshot()
		var frame: Dictionary = _recording.frames[int(floor(tick))]
		var next: Dictionary = _recording.frames[mini(int(floor(tick)) + 1, _recording.frames.size() - 1)]
		for index in frame.actors.size():
			var actor: Dictionary = frame.actors[index]
			var target: Dictionary = next.actors[index]
			var expected_position: Vector3 = _vector(actor.position_cm).lerp(_vector(target.position_cm), tick - floor(tick)) / 100.0
			var world: Vector3 = _state(viewer, actor.id).world_position
			max_world_error = maxf(max_world_error, expected_position.distance_to(world))
			_check(expected_position.distance_to(world) <= POSE_EPSILON, "exact original completed-frame world path t%s %s" % [tick, actor.id])
			_check(state.actors[actor.id] == actor, "absolute resource/identity frame copied without recomputation t%s %s" % [tick, actor.id])
			_check(viewer.drivers[actor.id].get_anchor_world().distance_to(world + Vector3(0, 1.15, 0)) <= POSE_EPSILON, "overlay body anchor follows world movement t%s %s" % [tick, actor.id])
	print("LOCOMOTION_WORLD " + JSON.stringify({"max_world_error_m": max_world_error}, "", true, true))


func _test_synthetic_driver_loop_and_priority(viewer: Node) -> void:
	# No authentic A1.5 run session spans a full imported loop. Exercise the
	# actual rig sampler with labeled synthetic gait clocks, never a forged packet.
	viewer.seek_tick(1.5)
	var state: Dictionary = viewer.timeline.get_snapshot()
	var action: Dictionary = state.actions.a0.duplicate(true)
	var player: AnimationPlayer = _player(viewer.combatants.a0)
	var length: float = player.current_animation_length
	var driver = viewer.drivers.a0
	var immutable: Dictionary = viewer.get("_recording").duplicate(true)
	var motion: Dictionary = state.motion.a0
	action.gait.phase_clock_seconds = length * 2.0 + 0.25
	driver.sync(action, state.time_ms, motion.position_cm, motion.facing_deg)
	var looped: Dictionary = driver.get_snapshot()
	_check(absf(looped.clip_time - 0.25) <= POSE_EPSILON and looped.pose.size() == 66, "SYNTHETIC DRIVER CONTROL: imported clip length drives modulo phase after two loops")
	driver.sync(action, state.time_ms, motion.position_cm, motion.facing_deg)
	_check(_same_pose(looped, driver.get_snapshot()) and looped.action_start_count == driver.get_snapshot().action_start_count, "SYNTHETIC DRIVER CONTROL: repeated absolute loop sample is idempotent")
	viewer.seek_tick(17.5)
	var attack: Dictionary = viewer.timeline.get_snapshot().actions.a0.duplicate(true)
	attack.gait = action.gait.duplicate(true)
	driver.sync(attack, 1750.0, motion.position_cm, motion.facing_deg)
	_check(driver.get_snapshot().logical_action == "basic_jab", "SYNTHETIC DRIVER CONTROL: full-body attack remains selected above active logical gait")
	driver.sync(action, state.time_ms, motion.position_cm, motion.facing_deg)
	_check(_same_pose(looped, driver.get_snapshot()), "SYNTHETIC DRIVER CONTROL: return from higher priority resumes exact independent gait phase")
	var mapper = load("res://scripts/combat_replay/CombatAnimationMapper.gd").new()
	var idle_clip: String = str(mapper.selected_animation_name(player, "idle"))
	for reason in ["stop", "zero_distance"]:
		var stopped: Dictionary = action.duplicate(true)
		stopped.gait.active = false
		stopped.gait.active_move_instance_id = ""
		stopped.gait.active_move_start_seq = -1
		stopped.gait.active_move_start_tick = -1.0
		stopped.gait.active_move_end_tick = -1.0
		stopped.gait.playback_rate = 0.0
		stopped.gait.current_speed_cm_s = 0.0
		stopped.gait.session_end_tick = state.position_tick
		stopped.gait.terminal_reason = reason
		_check(driver.sync(stopped, state.time_ms, motion.position_cm, motion.facing_deg), "SYNTHETIC DRIVER CONTROL: inactive " + reason + " descriptor accepted")
		var held: Dictionary = driver.get_snapshot()
		_check(held.clip == idle_clip and held.instance_id == action.instance_id and held.logical_action == action.logical_action and not held.gait_pose_is_selected, "SYNTHETIC DRIVER CONTROL: " + reason + " selects real idle while preserving original MOVE provenance")
		_check((held.world_position as Vector3).distance_to(motion.position_cm / 100.0) <= POSE_EPSILON, "SYNTHETIC DRIVER CONTROL: " + reason + " cannot alter authoritative world position")
	driver.sync(action, state.time_ms, motion.position_cm, motion.facing_deg)
	var before_rejection: Dictionary = driver.get_snapshot()
	var unsupported: Dictionary = action.duplicate(true)
	unsupported.gait.policy_version = "unsupported_future_locomotion_policy"
	_check(not driver.sync(unsupported, state.time_ms + 1000.0, motion.position_cm + Vector3(500, 0, 0), motion.facing_deg + 90.0), "SYNTHETIC DRIVER CONTROL: unsupported gait policy rejects before pose or transform mutation")
	_check(_same_pose(before_rejection, driver.get_snapshot()) and before_rejection.action_start_count == driver.get_snapshot().action_start_count and not driver.get_snapshot().presentation_error.is_empty(), "SYNTHETIC DRIVER CONTROL: policy rejection preserves ID, clip, phase, world and all bones")
	_check(driver.sync(action, state.time_ms, motion.position_cm, motion.facing_deg) and driver.get_snapshot().presentation_error.is_empty() and _same_pose(before_rejection, driver.get_snapshot()), "SYNTHETIC DRIVER CONTROL: valid resync after rejection reproduces the same actual pose")
	_check(viewer.get("_recording") == immutable, "synthetic driver controls never modify authoritative events/actions/resources")
	viewer.seek_tick(1.5)
