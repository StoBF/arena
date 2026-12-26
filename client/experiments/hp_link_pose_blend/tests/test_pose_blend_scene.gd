extends SceneTree
## Independent actual-rig checks. Main cases use the unchanged server packet.
## Missing-rig, map-corruption and severe/death controls are labeled synthetic.

const FIXTURE := "res://fixtures/authoritative_encounter.json"
const EPS := 0.00001
const POLICY := "pose_blend_visual_policy_v1"
var _checks := 0
var _failures := 0
var _recording: Dictionary = {}
var _reference: Node3D
var _reference_sampler: RefCounted
var _base_timeline: RefCounted


func _initialize() -> void:
	_run.call_deferred()


func _check(condition: bool, label: String) -> void:
	_checks += 1
	if condition: print("PASS " + label)
	else:
		_failures += 1
		push_error("FAIL " + label)


func _finish() -> void:
	print("POSE_BLEND_SCENE_TESTS checks=%d failures=%d" % [_checks, _failures])
	quit(0 if _failures == 0 else 1)


func _state(viewer: Node, actor: String = "a0") -> Dictionary:
	return viewer.drivers[actor].get_snapshot()


func _skeleton(node: Node) -> Skeleton3D:
	if node is Skeleton3D: return node as Skeleton3D
	for child in node.get_children():
		var found: Skeleton3D = _skeleton(child)
		if found != null: return found
	return null


func _pose_error(first: Array, second: Array) -> float:
	if first.size() != 66 or second.size() != 66: return INF
	var worst := 0.0
	for index in first.size():
		var a: Transform3D = first[index]
		var b: Transform3D = second[index]
		worst = maxf(worst, a.origin.distance_to(b.origin))
		worst = maxf(worst, a.basis.x.distance_to(b.basis.x))
		worst = maxf(worst, a.basis.y.distance_to(b.basis.y))
		worst = maxf(worst, a.basis.z.distance_to(b.basis.z))
	return worst


func _same(first: Dictionary, second: Dictionary) -> bool:
	return first.instance_id == second.instance_id and first.clip == second.clip and absf(first.clip_time - second.clip_time) <= EPS and _pose_error(first.pose, second.pose) <= EPS and (first.world_position as Vector3).distance_to(second.world_position) <= EPS


func _poses(viewer: Node) -> Dictionary:
	var result := {}
	for actor in viewer.drivers: result[actor] = _state(viewer, actor)
	return result


func _check_poses(viewer: Node, expected: Dictionary, label: String) -> void:
	for actor in expected: _check(_same(expected[actor], _state(viewer, actor)), label + " " + actor)


func _mix_reference(source: Array, target: Array, weight: float) -> Array:
	if weight == 0.0: return source.duplicate()
	if weight == 1.0: return target.duplicate()
	var result: Array = []
	for index in source.size():
		var first: Transform3D = source[index]
		var second: Transform3D = target[index]
		var a: Quaternion = first.basis.orthonormalized().get_rotation_quaternion().normalized()
		var b: Quaternion = second.basis.orthonormalized().get_rotation_quaternion().normalized()
		var rotation: Quaternion = a.slerp(b, weight).normalized()
		var scale: Vector3 = first.basis.get_scale().lerp(second.basis.get_scale(), weight)
		var basis := Basis(rotation)
		basis.x *= scale.x
		basis.y *= scale.y
		basis.z *= scale.z
		result.append(Transform3D(basis, first.origin.lerp(second.origin, weight)))
	return result


func _recipe_pose(recipe: Dictionary) -> Array:
	if recipe.kind == "sample":
		_check(_reference_sampler.sync(recipe.action, float(recipe.time_ms), Vector3.ZERO, 0.0), "independent A1.6 sample accepts original leaf")
		return _reference_sampler.get_snapshot().pose.duplicate()
	var source: Array = _recipe_pose(recipe.source)
	var target: Array = _recipe_pose(recipe.target)
	return _mix_reference(source, target, float(recipe.weight))


func _run() -> void:
	var original := FileAccess.get_file_as_bytes(FIXTURE)
	_recording = JSON.parse_string(FileAccess.get_file_as_string(FIXTURE))
	var scene: PackedScene = load("res://main.tscn")
	var viewer = scene.instantiate()
	root.add_child(viewer)
	viewer.set_playing(false)
	await process_frame
	_check(viewer.get_visual_snapshot().validated, "unchanged complete A1.5 recording validates in isolated A1.7")
	if not viewer.get_visual_snapshot().validated:
		_finish()
		return
	_reference = load("res://scripts/combat_replay/ReplayCombatant3D.gd").new()
	root.add_child(_reference)
	_reference.call("configure_from_snapshot", {"combatant_id": "reference", "hero_id": 999, "team_id": "a", "max_hp": 100, "starting_hp": 100})
	_reference.visible = false
	_reference_sampler = load("res://LocomotionActionDriver.gd").new()
	_check(_reference_sampler.bind(_reference).ok, "independent actual A1.6 reference sampler binds")
	_base_timeline = load("res://AuthoritativeTimeline.gd").new()
	_check(_base_timeline.load_recording(_recording).ok, "unchanged A1.6 timeline remains independent expected authority")
	var actor_resources := {}
	for actor in viewer.combatants: actor_resources[actor] = [viewer.combatants[actor].hp, viewer.combatants[actor].stamina]
	_test_rig_identity(viewer)
	_test_sampling_and_interpolation(viewer)
	_test_transition_boundaries(viewer)
	_test_interruption(viewer)
	_test_gait_continuity(viewer)
	_test_world_resources_overlay(viewer)
	_test_seek_clock_checkpoint(viewer)
	_test_rejection_and_incompatible(viewer)
	await _test_missing_rig()
	_test_synthetic_severe(viewer)
	_check(FileAccess.get_file_as_bytes(FIXTURE) == original and viewer.get("_recording") == _recording, "27 original fixture bytes/actions/ordering/resources never change")
	for actor in viewer.combatants: _check(actor_resources[actor] == [viewer.combatants[actor].hp, viewer.combatants[actor].stamina], "27 pose sampler never mutates runtime display resources " + actor)
	_reference.queue_free()
	viewer.queue_free()
	await process_frame
	_finish()


func _test_rig_identity(viewer: Node) -> void:
	viewer.seek_tick(11.6)
	for actor in viewer.drivers:
		var state: Dictionary = _state(viewer, actor)
		var rig: Dictionary = state.rig_compatibility
		var skeleton: Skeleton3D = _skeleton(viewer.combatants[actor])
		_check(rig.compatible and rig.bone_count == 66 and state.pose.size() == 66 and not state.fallback, "01 compatible actual imported 66-bone rig " + actor)
		_check(rig.bone_names.size() == 66 and rig.bone_parents.size() == 66 and rig.rest_fingerprint.length() == 64, "01 rig identity includes parent map and rest fingerprint " + actor)
		for side in ["l", "r"]:
			for pair in [["calf_" + side, "foot_" + side], ["foot_" + side, "ball_" + side], ["ball_" + side, "ball_leaf_" + side]]:
				var parent: int = skeleton.find_bone(pair[0])
				var child: int = skeleton.find_bone(pair[1])
				_check(parent >= 0 and child >= 0 and skeleton.get_bone_parent(child) == parent, "01 verified actual foot/toe parent chain " + actor + " " + str(pair))
		var actual: Array = []
		for index in skeleton.get_bone_count(): actual.append(skeleton.get_bone_pose(index))
		_check(actual == state.pose and state.visible_pose == state.pose, "23 diagnostics report actual visible skeleton, not destination-only pose " + actor)


func _assert_composition(viewer: Node, actor: String, tick: float) -> void:
	viewer.seek_tick(tick)
	var state: Dictionary = _state(viewer, actor)
	var action: Dictionary = viewer.timeline.get_snapshot().actions[actor]
	var blend: Dictionary = action.pose_blend
	var destination: Array = _recipe_pose(blend.target_sample)
	var reference: Dictionary = _reference_sampler.get_snapshot()
	_check(_pose_error(state.destination_pose, destination) <= EPS, "02 destination independently sampled at original absolute phase %s@%s" % [actor, tick])
	_check(state.instance_id == action.instance_id and state.clip == reference.clip and absf(state.clip_time - reference.clip_time) <= EPS, "14 original destination identity/player clock preserved during composition %s@%s" % [actor, tick])
	if blend.mode == "blend" and blend.weight < 1.0:
		var source: Array = _recipe_pose(blend.source_recipe)
		var expected: Array = _mix_reference(source, destination, float(blend.weight))
		_check(state.blend.applied and not state.blend_fallback and _pose_error(state.source_pose, source) <= EPS, "02 frozen source uses independently reconstructed visible boundary pose %s@%s" % [actor, tick])
		_check(_pose_error(state.pose, expected) <= EPS, "03/04 quaternion rotation plus translation/scale interpolation matches all66bones %s@%s" % [actor, tick])
	else:
		_check(_pose_error(state.pose, destination) <= EPS and not state.blend.applied, "12 direct/completed transition uses exact destination pose %s@%s" % [actor, tick])


func _test_sampling_and_interpolation(viewer: Node) -> void:
	for row in [["a0", 11.0], ["a0", 11.3], ["a0", 11.6], ["a0", 12.2], ["b0", 11.9], ["a0", 19.6], ["e0", 36.45], ["a0", 47.9], ["c0", 47.45], ["e0", 61.6]]:
		_assert_composition(viewer, row[0], float(row[1]))
	for pair in [[11.0, 0.0], [11.3, 0.15625], [11.6, 0.5], [11.9, 0.84375], [12.2, 1.0]]:
		viewer.seek_tick(float(pair[0]))
		_check(absf(float(_state(viewer).blend.weight) - float(pair[1])) < 0.000000001, "05 bounded absolute smoothstep weight at tick " + str(pair[0]))
	viewer.seek_tick(11.6)
	var state: Dictionary = _state(viewer)
	var changed_rotation := false
	var changed_translation := false
	for index in state.pose.size():
		var source: Transform3D = state.source_pose[index]
		var destination: Transform3D = state.destination_pose[index]
		changed_rotation = changed_rotation or source.basis.x.distance_to(destination.basis.x) > 0.01
		changed_translation = changed_translation or source.origin.distance_to(destination.origin) > 0.00001
	_check(changed_rotation and changed_translation, "03/04 interpolation tests use actual distinct rotation and translation endpoints")


func _test_transition_boundaries(viewer: Node) -> void:
	var cases := [["a0", 11.0, "move", "attack"], ["b0", 11.0, "attack", "idle"], ["a0", 19.0, "attack", "attack"], ["a0", 47.0, "move", "idle"], ["c0", 47.0, "attack", "hit"], ["c0", 67.0, "knockdown", "get_up"]]
	for row in cases:
		var actor: String = row[0]
		var boundary: float = row[1]
		viewer.seek_tick(boundary - 0.0001)
		var previous: Dictionary = _state(viewer, actor)
		var previous_action: Dictionary = viewer.timeline.get_snapshot().actions[actor]
		viewer.seek_tick(boundary)
		var current: Dictionary = _state(viewer, actor)
		var action: Dictionary = viewer.timeline.get_snapshot().actions[actor]
		_check(previous_action.action_type == row[2] and action.action_type == row[3], "06–12 genuine selected transition " + str(row))
		_check(current.instance_id == action.instance_id and current.blend.source_action_id == previous.instance_id and current.blend.destination_action_id == action.instance_id, "14 transition identity is separate from exact source/destination action IDs " + str(row))
		if current.blend.mode == "blend":
			_check(current.blend.weight == 0.0 and _pose_error(previous.pose, current.pose) < 0.005, "06–10 eligible boundary is continuous over10microseconds " + str(row))
		else:
			_check(current.blend.duration_ms == 0.0 and current.blend.reason == "severe_state_direct" and _pose_error(current.pose, current.destination_pose) <= EPS, "12 down/getup severe boundary never carries standing source " + str(row))
	viewer.seek_tick(17.6)
	var first: Dictionary = _state(viewer)
	viewer.seek_tick(19.0)
	var next: Dictionary = _state(viewer)
	_check(first.clip == next.clip and first.instance_id != next.instance_id and next.clip_time == 0.0, "09 repeated same-clip attack starts at new original time without merging IDs")
	viewer.seek_tick(19.0)
	_check(_same(next, _state(viewer)) and next.action_start_count == _state(viewer).action_start_count, "09 repeated seek does not duplicate the attack owner")


func _test_interruption(viewer: Node) -> void:
	for row in [["e0", 36.0], ["a0", 48.0]]:
		var actor: String = row[0]
		var boundary: float = row[1]
		viewer.seek_tick(boundary - 0.0001)
		var prior: Dictionary = _state(viewer, actor)
		_check(prior.blend.applied and prior.blend.weight > 0.0 and prior.blend.weight < 1.0, "13 actual next event arrives during prior blend " + str(row))
		viewer.seek_tick(boundary)
		var replacement: Dictionary = _state(viewer, actor)
		_check(replacement.blend.source_recipe.kind == "blend" and replacement.blend.weight == 0.0, "13 replacement freezes composed visible source instead of obsolete clip " + str(row))
		_check(_pose_error(prior.pose, replacement.pose) < 0.005, "13 interrupted visible pose is continuous at real server boundary " + str(row))
		_assert_composition(viewer, actor, boundary + 0.25)


func _test_gait_continuity(viewer: Node) -> void:
	var count := 0
	for actor in _recording.initial_actors:
		var previous := {}
		for action in _recording.actions:
			if action.actor_id != actor.id or action.action_type != "move": continue
			if not previous.is_empty() and previous.animation_hint == "run" and action.animation_hint == "run" and previous.end_tick == action.start_tick and _recording.ordinary_events[int(previous.start_seq)].payload.to == _recording.ordinary_events[int(action.start_seq)].payload.from:
				count += 1
				viewer.seek_tick(float(action.start_tick) - 0.0001)
				var before: Dictionary = _state(viewer, actor.id)
				viewer.seek_tick(float(action.start_tick) + 0.0001)
				var after: Dictionary = _state(viewer, actor.id)
				_check(before.gait_session_id == after.gait_session_id and before.blend.transition_id == after.blend.transition_id and before.action_start_count == after.action_start_count, "15 same gait owner never starts a new blend/clip at MOVE seq " + str(action.start_seq))
				_check(after.instance_id == action.instance_id and before.instance_id == previous.instance_id and after.gait.phase_clock_seconds > before.gait.phase_clock_seconds, "15 independent gait clock and original MOVE IDs continue seq " + str(action.start_seq))
				_check(_pose_error(before.pose, after.pose) < 0.005, "15 actual bones remain continuous across20microsecond gait seam " + str(action.start_seq))
			previous = action
	_check(count == 40, "15 all40 authentic A1.6 consecutive MOVE seams remain covered")


func _test_world_resources_overlay(viewer: Node) -> void:
	for tick in [0.5, 1.5, 11.6, 19.6, 23.8, 36.4, 47.9, 48.3, 60.5, 67.5, 69.5, 70.5, 80.5]:
		viewer.seek_tick(tick)
		_base_timeline.seek_tick(tick)
		var actual: Dictionary = viewer.timeline.get_snapshot()
		var base: Dictionary = _base_timeline.get_snapshot()
		for field in ["actors", "gaits", "motion", "gameplay_actions", "sources", "links", "recent_pulses"]:
			_check(actual[field] == base[field], "16/18/27 unchanged original timeline " + field + "@" + str(tick))
		for actor in viewer.drivers:
			var action: Dictionary = actual.actions[actor].duplicate(true)
			action.erase("pose_blend")
			_check(action == base.actions[actor], "14 original action fields/provenance untouched " + actor + "@" + str(tick))
			var state: Dictionary = _state(viewer, actor)
			_check((state.world_position as Vector3).distance_to(base.motion[actor].position_cm / 100.0) <= EPS, "16 exact authoritative world path " + actor + "@" + str(tick))
			var root_index: int = state.rig_compatibility.bone_names.find("root")
			_check(root_index >= 0 and (state.pose[root_index] as Transform3D).is_equal_approx(state.destination_pose[root_index]), "17 animation root does not acquire blended world authority " + actor + "@" + str(tick))
	viewer.seek_tick(11.6)
	var poses: Dictionary = _poses(viewer)
	var resources: Dictionary = viewer.get_visual_snapshot().resources
	for enabled in [false, true, false, true]:
		viewer.set_overlay_enabled(enabled)
		_check_poses(viewer, poses, "18 overlay does not affect active blend")
	_check(viewer.get_visual_snapshot().resources == resources, "18 overlay never reapplies heal or upkeep")
	viewer.seek_tick(69.9999)
	var old: Dictionary = _state(viewer, "c0")
	viewer.seek_tick(70.0001)
	_check(old.gait_session_id == _state(viewer, "c0").gait_session_id and old.blend.transition_id == _state(viewer, "c0").blend.transition_id and viewer.overlay.get_snapshot().link_count == 0, "18 link expiry cannot restart independent gait or pose transition")
	viewer.seek_tick(80.5)
	_check(viewer.overlay.get_snapshot().node_count == 1, "18 source termination removes effects without orphan nodes")


func _test_seek_clock_checkpoint(viewer: Node) -> void:
	for tick in [11.6, 12.5, 36.4, 48.4, 67.5, 70.5]:
		viewer.seek_tick(tick)
		var checkpoint: Dictionary = viewer.timeline.create_checkpoint()
		var expected: Dictionary = viewer.timeline.get_snapshot()
		var poses: Dictionary = _poses(viewer)
		var overlay: Dictionary = viewer.overlay.get_snapshot()
		var decoded: Variant = JSON.parse_string(JSON.stringify(checkpoint, "", true, true))
		viewer.seek_tick(80.5)
		_check(viewer.timeline.restore_checkpoint(decoded).ok, "22 active/completed/severe checkpoint JSON restores@" + str(tick))
		viewer.call("_sync")
		_check(viewer.timeline.get_snapshot() == expected, "22 exact transition/action/gait state restored@" + str(tick))
		_check_poses(viewer, poses, "23 checkpoint reconstructs66actualbones@" + str(tick))
		for target in [0.5, 70.5, tick, tick]: viewer.seek_tick(target)
		_check_poses(viewer, poses, "21 backward/forward/repeated seek reconstructs exact pose@" + str(tick))
		_check(viewer.overlay.get_snapshot() == overlay, "18/21 repeated seek restores effect IDs/endpoints without duplicates@" + str(tick))
		viewer.restart_viewer()
		viewer.seek_tick(tick)
		_check_poses(viewer, poses, "23 restart/direct seek reconstructs exact pose@" + str(tick))
	viewer.seek_tick(11.6)
	viewer.set_playing(false)
	var paused: Dictionary = _poses(viewer)
	viewer.timeline.advance(1.0)
	viewer.call("_sync")
	_check_poses(viewer, paused, "19 pause freezes in-progress blend")
	viewer.set_speed(2.0)
	viewer.set_playing(true)
	viewer.timeline.advance(0.015)
	viewer.call("_sync")
	viewer.set_playing(false)
	viewer.set_speed(1.0)
	var continuous: Dictionary = _poses(viewer)
	var reached: float = viewer.timeline.get_snapshot().position_tick
	_check(absf(reached - 11.9) < EPS, "20 speed2 changes timeline time, not authoritative duration")
	viewer.seek_tick(0.0)
	viewer.seek_tick(reached)
	_check_poses(viewer, continuous, "20 continuous speed-scaled blend matches direct seek")
	viewer.seek_tick(36.4)
	var active_checkpoint: Dictionary = viewer.timeline.create_checkpoint()
	viewer.seek_tick(70.5)
	_check(viewer.timeline.restore_checkpoint(JSON.parse_string(JSON.stringify(active_checkpoint, "", true, true))).ok, "22 restore active interrupted-blend checkpoint before consuming suffix")
	viewer.set_playing(true)
	viewer.timeline.advance(0.035)
	viewer.call("_sync")
	viewer.set_playing(false)
	var suffix_tick: float = viewer.timeline.get_snapshot().position_tick
	var suffix_state: Dictionary = viewer.timeline.get_snapshot()
	var suffix_poses: Dictionary = _poses(viewer)
	_check(suffix_tick > 36.4 and _state(viewer, "e0").blend.applied, "22 checkpoint suffix genuinely advances while replacement blend is active")
	viewer.seek_tick(70.5)
	viewer.seek_tick(suffix_tick)
	_check(viewer.timeline.get_snapshot() == suffix_state, "22 restored suffix metadata equals direct seek to exact reached clock")
	_check_poses(viewer, suffix_poses, "23 restored active-blend suffix reproduces all66actualbones")


func _test_rejection_and_incompatible(viewer: Node) -> void:
	viewer.seek_tick(11.6)
	var snapshot: Dictionary = viewer.timeline.get_snapshot()
	var action: Dictionary = snapshot.actions.a0.duplicate(true)
	var before: Dictionary = _state(viewer)
	var corrupted: Dictionary = action.duplicate(true)
	corrupted.pose_blend.policy_version = "future_pose_policy"
	_check(not viewer.drivers.a0.sync(corrupted, snapshot.time_ms, Vector3(9000, 0, 0), 90.0), "26 unsupported explicit policy rejects before mutation")
	_check(_same(before, _state(viewer)) and before.action_start_count == _state(viewer).action_start_count, "26 rejection preserves original instance/world/actual pose")
	viewer.call("_sync")
	for kind in ["weight", "clock", "sampling_policy", "target_action"]:
		var bad: Dictionary = action.duplicate(true)
		match kind:
			"weight": bad.pose_blend.weight = float(bad.pose_blend.weight) + 0.1
			"clock": bad.pose_blend.sample_tick = true
			"sampling_policy": bad.pose_blend.source_sampling_policy = "obsolete_clip_source"
			"target_action": bad.pose_blend.target_sample.action.logical_action = "idle"
		_check(not viewer.drivers.a0.sync(bad, snapshot.time_ms, Vector3(9000, 0, 0), 90.0), "26 inconsistent descriptor rejects atomically: " + kind)
		_check(_same(before, _state(viewer)) and before.action_start_count == _state(viewer).action_start_count, "26 malformed descriptor keeps actual bones/identity/world: " + kind)
	viewer.call("_sync")
	var checkpoint: Dictionary = viewer.timeline.create_checkpoint()
	for version in ["hp_link_presentation_checkpoint_v1", "hp_link_presentation_checkpoint_v2", "future_checkpoint"]:
		var wrong: Dictionary = checkpoint.duplicate(true)
		wrong.checkpoint_version = version
		_check(not viewer.timeline.restore_checkpoint(wrong).ok and viewer.timeline.get_snapshot() == snapshot, "26 no silent reinterpretation of checkpoint " + version)
	var skeleton: Skeleton3D = _skeleton(viewer.combatants.a0)
	var root_index := skeleton.find_bone("root")
	var original_rest: Transform3D = skeleton.get_bone_rest(root_index)
	var changed_rest := original_rest
	changed_rest.origin.x += 0.001
	skeleton.set_bone_rest(root_index, changed_rest)
	viewer.drivers.a0.sync(action, snapshot.time_ms, snapshot.motion.a0.position_cm, snapshot.motion.a0.facing_deg)
	var fallback: Dictionary = _state(viewer)
	_check(fallback.blend_fallback and not fallback.blend.applied and fallback.blend.fallback_reason == "bound_skeleton_mapping_or_rest_changed", "24 SYNTHETIC CONTROL incompatible bound rest mapping takes explicit direct fallback")
	_check(_pose_error(fallback.pose, fallback.destination_pose) <= EPS, "24 incompatible rig never mixes unknown bone maps")
	skeleton.set_bone_rest(root_index, original_rest)
	viewer.call("_sync")
	_check(not _state(viewer).blend_fallback and _same(before, _state(viewer)), "24 restoring actual rig mapping restores deterministic original blend")


func _test_missing_rig() -> void:
	var combatant = load("res://scripts/combat_replay/ReplayCombatant3D.gd").new()
	combatant.hero_model_scene_path = "res://fixtures/intentionally_missing_pose_model.glb"
	root.add_child(combatant)
	combatant.configure_from_snapshot({"combatant_id": "missing", "hero_id": 998, "team_id": "a", "max_hp": 100, "starting_hp": 100})
	await process_frame
	var driver = load("res://PoseBlendDriver.gd").new()
	var bound: Dictionary = driver.bind(combatant)
	_check(bound.ok and bound.fallback and not bound.blend_compatible, "24 SYNTHETIC CONTROL missing asset is honest capsule fallback")
	var action := {"instance_id": "@control/missing", "actor_id": "missing", "action_type": "idle", "logical_action": "idle", "start_tick": 0, "end_tick": 8, "tick_rate": 10, "gait": {}}
	_check(driver.sync(action, 100.0, Vector3.ZERO) and driver.get_snapshot().pose.is_empty() and driver.get_snapshot().blend_fallback, "24 missing player exposes no fabricated skeleton success")
	combatant.queue_free()
	await process_frame


func _test_synthetic_severe(viewer: Node) -> void:
	var policy = load("res://PoseBlendPolicy.gd").new()
	for pair in [["hit", "knockdown"], ["move", "knockdown"], ["get_up", "idle"], ["attack", "death"], ["death", "idle"]]:
		_check(policy.duration_ms(pair[0], pair[1]) == 0.0, "11/12 SYNTHETIC absent severe transition has explicit safe-direct policy " + str(pair))
	for pair in [[60.0, "c0", "knockdown"], [60.5, "c0", "knockdown"], [66.999, "c0", "knockdown"], [67.0, "c0", "get_up"], [68.999, "c0", "get_up"], [69.0, "c0", "move"]]:
		viewer.seek_tick(pair[0])
		var actor: String = pair[1]
		var state: Dictionary = _state(viewer, actor)
		_check(viewer.timeline.get_snapshot().actions[actor].action_type == pair[2] and not state.blend.applied and state.blend.mode == "direct" and _pose_error(state.pose, state.destination_pose) <= EPS, "12 actual down/getup boundary preserves original legal state " + str(pair))
	var hit := {"instance_id": "@control/scene-hit/a0", "actor_id": "a0", "action_type": "hit", "logical_action": "hit_medium", "animation_hint": "hit_medium", "start_tick": 0.0, "end_tick": 3.0, "tick_rate": 10, "gait": {}}
	var down := {"instance_id": "@control/scene-down/a0", "actor_id": "a0", "action_type": "knockdown", "logical_action": "knockdown_back", "animation_hint": "knockdown_back", "start_tick": 1.0, "end_tick": 8.0, "tick_rate": 10, "gait": {}}
	var driver: RefCounted = viewer.drivers.a0
	_check(driver.sync(hit, 99.0, Vector3.ZERO, 0.0) and driver.get_snapshot().pose.size() == 66, "11 SYNTHETIC actual-rig hit sampled before knockdown")
	for time_ms in [100.0, 150.0]:
		var action: Dictionary = down.duplicate(true)
		action.pose_blend = {"policy_version": POLICY, "transition_id": "@control-pose/scene-down", "actor_id": "a0",
			"source_action_id": hit.instance_id, "destination_action_id": down.instance_id,
			"sample_tick": time_ms / 100.0, "start_tick": 1.0, "start_time_ms": 100.0, "duration_ms": 0.0,
			"easing": "smoothstep", "mode": "direct", "reason": "severe_state_direct", "weight": 1.0,
			"source_sampling_policy": "frozen_visible_boundary_v1", "destination_sampling_policy": "original_absolute_phase_v1",
			"source_recipe": {}, "target_sample": {"kind": "sample", "action": down.duplicate(true), "time_ms": time_ms}}
		_check(driver.sync(action, time_ms, Vector3.ZERO, 0.0), "11 SYNTHETIC hit-to-down safe-direct descriptor accepted")
		_reference_sampler.sync(down, time_ms, Vector3.ZERO, 0.0)
		var state: Dictionary = driver.get_snapshot()
		_check(state.instance_id == down.instance_id and not state.blend.applied and _pose_error(state.pose, _reference_sampler.get_snapshot().pose) <= EPS, "11 SYNTHETIC hit-to-down uses exact actual down clip without standing-source blend")
	viewer.seek_tick(69.0)
