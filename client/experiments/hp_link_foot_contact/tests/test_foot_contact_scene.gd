extends SceneTree
## Real-rig A/B/C checks. Synthetic adverse controls are separately labeled.
## No server packet, production resource or baseline expected output is edited.

const FIXTURE := "res://fixtures/authoritative_encounter.json"
const EPS := 0.00001
const LEG_EPS := 0.00003
var _checks := 0
var _failures := 0
var _applied := 0
var _recording: Dictionary
var _reference: Node3D
var _reference_driver: RefCounted
var _reference_timeline: RefCounted

func _initialize() -> void:
	_run.call_deferred()

func _check(condition: bool, label: String) -> void:
	_checks += 1
	if condition: print("PASS " + label)
	else:
		_failures += 1
		push_error("FAIL " + label)

func _finish() -> void:
	print("FOOT_CONTACT_SCENE_TESTS " + JSON.stringify({"checks": _checks, "failures": _failures, "applied_foot_samples": _applied}))
	quit(0 if _failures == 0 else 1)

func _skeleton(node: Node) -> Skeleton3D:
	if node is Skeleton3D: return node
	for child in node.get_children():
		var found := _skeleton(child)
		if found != null: return found
	return null

func _pose_error(first: Array, second: Array) -> float:
	if first.size() != 66 or second.size() != 66: return INF
	var error := 0.0
	for index in 66:
		var a: Transform3D = first[index]
		var b: Transform3D = second[index]
		error = maxf(error, a.origin.distance_to(b.origin))
		for column in 3: error = maxf(error, a.basis[column].distance_to(b.basis[column]))
	return error

func _state(viewer: Node, actor: String) -> Dictionary:
	return viewer.drivers[actor].get_snapshot()

func _all(viewer: Node) -> Dictionary:
	var result := {}
	for actor in viewer.drivers: result[actor] = _state(viewer, actor)
	return result

func _same(first: Dictionary, second: Dictionary) -> bool:
	return first.instance_id == second.instance_id and first.clip == second.clip and absf(first.clip_time - second.clip_time) <= EPS and _pose_error(first.pose, second.pose) <= EPS and (first.world_position as Vector3).distance_to(second.world_position) <= EPS and first.foot_contacts == second.foot_contacts

func _compare(viewer: Node, expected: Dictionary, label: String) -> void:
	for actor in expected: _check(_same(expected[actor], _state(viewer, actor)), label + " " + actor)

func _world_poses(skeleton: Skeleton3D, local: Array) -> Array:
	var chain: Array = []
	var result: Array = []
	for index in local.size():
		var parent := skeleton.get_bone_parent(index)
		var current: Transform3D = local[index] if parent < 0 else chain[parent] * local[index]
		chain.append(current)
		result.append(skeleton.global_transform * current)
	return result

func _run() -> void:
	var bytes := FileAccess.get_file_as_bytes(FIXTURE)
	_recording = JSON.parse_string(FileAccess.get_file_as_string(FIXTURE))
	var viewer = load("res://main.tscn").instantiate()
	root.add_child(viewer)
	viewer.set_playing(false)
	await process_frame
	viewer.set_process(false)
	_check(viewer.get_visual_snapshot().validated, "unchanged authoritative A1.5 recording validates")
	if not viewer.get_visual_snapshot().validated:
		_finish()
		return
	_reference = load("res://scripts/combat_replay/ReplayCombatant3D.gd").new()
	root.add_child(_reference)
	_reference.configure_from_snapshot({"combatant_id": "independent_reference", "hero_id": 999, "team_id": "a", "max_hp": 100, "starting_hp": 100})
	_reference.visible = false
	_reference_driver = load("res://PoseBlendDriver.gd").new()
	_check(_reference_driver.bind(_reference).ok, "independent unchanged A1.7 actual-rig driver binds")
	_reference_timeline = load("res://PoseBlendTimeline.gd").new()
	_check(_reference_timeline.load_recording(_recording).ok, "independent unchanged A1.7 timeline validates")
	var resources := {}
	for actor in viewer.combatants: resources[actor] = [viewer.combatants[actor].hp, viewer.combatants[actor].stamina]
	_test_mapping(viewer)
	_test_ablation_and_anatomy(viewer)
	_test_anchor_projection(viewer)
	_test_gait_and_combat(viewer)
	_test_overlay_and_markers(viewer)
	_test_seek_checkpoint_clock(viewer)
	_test_rejection(viewer)
	_test_severe_and_invalid_original(viewer)
	_test_solver_controls(viewer)
	await _test_missing_rig()
	_check(_applied > 0, "bounded correction is exercised on genuine compatible actual-rig samples")
	_check(FileAccess.get_file_as_bytes(FIXTURE) == bytes and viewer.get("_recording") == _recording, "31 original events/actions/timing/resources bytes remain unchanged")
	for actor in resources: _check(resources[actor] == [viewer.combatants[actor].hp, viewer.combatants[actor].stamina], "31 no runtime HP/stamina mutation " + actor)
	_reference.queue_free()
	viewer.queue_free()
	await process_frame
	_finish()

func _test_mapping(viewer: Node) -> void:
	var calibration: Dictionary = JSON.parse_string(FileAccess.get_file_as_string("res://fixtures/foot_contact_calibration.json"))
	_check(calibration.calibration_version == "native_midpoint_contact_calibration_v1" and calibration.period_seconds > 1.0, "01 calibration binds measured native clip/version")
	viewer.seek_tick(1.0)
	for actor in viewer.drivers:
		var skeleton := _skeleton(viewer.combatants[actor])
		var state := _state(viewer, actor)
		_check(skeleton != null and skeleton.get_bone_count() == 66 and state.pose.size() == 66 and state.a17_visible_pose.size() == 66 and not state.fallback, "01 real compatible 66-bone rig " + actor)
		for side in ["l", "r"]:
			var names := ["thigh_"+side, "calf_"+side, "foot_"+side, "ball_"+side, "ball_leaf_"+side]
			for index in range(1, names.size()):
				_check(skeleton.get_bone_parent(skeleton.find_bone(names[index])) == skeleton.find_bone(names[index-1]), "01 actual hip/knee/ankle/ball/leaf chain " + actor + " " + names[index])
		for index in 66: _check(state.pose[index] == skeleton.get_bone_pose(index), "01 diagnostics are actual visible bone " + actor + " " + str(index))

func _test_ablation_and_anatomy(viewer: Node) -> void:
	for tick in [0.0, 0.6, 0.7, 0.8, 0.9, 1.0, 1.2, 1.4, 1.6, 1.8, 2.0, 2.2, 6.4, 6.5, 6.6, 6.8, 7.0, 7.4, 7.8, 8.0, 10.99, 11.0, 11.01, 11.6, 19.01, 23.0, 23.8, 36.4, 47.0, 48.4, 60.5, 67.5, 69.5, 70.0, 70.5]:
		_reference_timeline.seek_tick(tick)
		var reference: Dictionary = _reference_timeline.get_snapshot()
		_check(viewer.set_contact_mode("baseline"), "A baseline ablation accepted")
		viewer.seek_tick(tick)
		var original := _all(viewer)
		for actor in original:
			var motion: Dictionary = reference.motion[actor]
			_check(_reference_driver.sync(reference.actions[actor], reference.time_ms, motion.position_cm, motion.facing_deg), "29 independent A1.7 sample accepts original action")
			_check(_pose_error(original[actor].pose, _reference_driver.get_snapshot().pose) <= EPS, "29 A baseline equals unchanged A1.7 actual bones %s@%s" % [actor,tick])
		viewer.set_contact_mode("inference")
		viewer.seek_tick(tick)
		for actor in original:
			var current := _state(viewer, actor)
			_check(current.pose == original[actor].pose, "B inference-only never changes any actual bone %s@%s" % [actor,tick])
		viewer.set_contact_mode("correction")
		viewer.seek_tick(tick)
		var timeline: Dictionary = viewer.timeline.get_snapshot()
		for key in ["actors", "motion", "gaits", "gameplay_actions", "sources", "links", "recent_pulses"]:
			_check(timeline[key] == reference[key], "31 correction preserves authoritative " + key + " @" + str(tick))
		for actor in original:
			var state := _state(viewer, actor)
			var skeleton := _skeleton(viewer.combatants[actor])
			_check(state.a17_visible_pose == original[actor].pose, "29 exact A1.7 composed pose retained %s@%s" % [actor,tick])
			_check(state.instance_id == original[actor].instance_id and state.clip == original[actor].clip and state.clip_time == original[actor].clip_time and state.gait == original[actor].gait and state.world_position == original[actor].world_position, "14/28/31 original action/clip clock/gait/world unchanged %s@%s" % [actor,tick])
			_check_anatomy(skeleton, state, "%s@%s" % [actor,tick])

func _check_anatomy(skeleton: Skeleton3D, state: Dictionary, label: String) -> void:
	var original: Array = state.a17_visible_pose
	var pose: Array = state.pose
	var rotated := ["thigh_l", "calf_l", "foot_l", "thigh_r", "calf_r", "foot_r"]
	var safe := true
	for index in 66:
		var a: Transform3D = original[index]
		var b: Transform3D = pose[index]
		if a.origin != b.origin or a.basis.get_scale().distance_to(b.basis.get_scale()) > EPS: safe = false
		if not skeleton.get_bone_name(index) in rotated and a != b: safe = false
	_check(safe, "19/20/31 only bounded leg rotations; local origins/scales/root/upperbody preserved " + label)
	var prior := _world_poses(skeleton, original)
	for side in ["l", "r"]:
		var hip := skeleton.find_bone("thigh_"+side)
		var knee := skeleton.find_bone("calf_"+side)
		var ankle := skeleton.find_bone("foot_"+side)
		var hp: Vector3 = prior[hip].origin
		var kp: Vector3 = prior[knee].origin
		var ap: Vector3 = prior[ankle].origin
		var ha := skeleton.global_transform * skeleton.get_bone_global_pose(hip)
		var ka := skeleton.global_transform * skeleton.get_bone_global_pose(knee)
		var aa := skeleton.global_transform * skeleton.get_bone_global_pose(ankle)
		_check(absf(hp.distance_to(kp)-ha.origin.distance_to(ka.origin)) <= LEG_EPS and absf(kp.distance_to(ap)-ka.origin.distance_to(aa.origin)) <= LEG_EPS, "20 measured world limb lengths preserved " + label + " " + side)
		var foot: Dictionary = state.foot_contacts.left if side == "l" else state.foot_contacts.right
		if bool(foot.get("applied", false)):
			_applied += 1
			var before_normal := (kp-hp).cross(ap-kp)
			var after_normal := (ka.origin-ha.origin).cross(aa.origin-ka.origin)
			_check(before_normal.dot(after_normal) > 0.0, "19 actual corrected knee keeps authored bend hemisphere " + label + " " + side)
			_check(not bool(foot.get("unreachable", false)) and str(foot.get("fallback_reason", "")).is_empty(), "18/22 applied solution is reachable and not fallback " + label)
			_check((foot.applied_displacement_world as Vector3).length() <= 0.30 * (hp.distance_to(kp)+kp.distance_to(ap)) + EPS, "22 measured correction bounded by30percent currentleglength " + label)
			_check(float(foot.knee_deviation_degrees) <= 50.0 + EPS and float(foot.hip_deviation_degrees) <= 35.0 + EPS and float(foot.ankle_deviation_degrees) <= 60.0 + EPS, "19 measured joint deviations respect named visual bounds " + label)

func _test_anchor_projection(viewer: Node) -> void:
	viewer.set_contact_mode("correction")
	var checked := 0
	for tick in [0.8, 1.2, 1.9, 6.8, 7.2, 69.8, 70.2]:
		viewer.seek_tick(tick)
		for actor in viewer.drivers:
			var state := _state(viewer, actor)
			for side in ["left", "right"]:
				var foot: Dictionary = state.foot_contacts[side]
				if not foot.get("has_anchor", false): continue
				_reference_timeline.seek_tick(float(foot.anchor_tick))
				var original: Dictionary = _reference_timeline.get_snapshot()
				var motion: Dictionary = original.motion[actor]
				_check(_reference_driver.sync(original.actions[actor], original.time_ms, motion.position_cm, motion.facing_deg), "04 independent historical A1.7 anchor sample accepted")
				var skeleton := _skeleton(_reference)
				var suffix := "l" if side == "left" else "r"
				var ball := skeleton.global_transform * skeleton.get_bone_global_pose(skeleton.find_bone("ball_" + suffix))
				var tip := skeleton.global_transform * skeleton.get_bone_global_pose(skeleton.find_bone("ball_leaf_" + suffix))
				var expected: Vector3 = (ball.origin + tip.origin) * 0.5
				_check(expected.distance_to(foot.anchor_world) <= EPS, "04 pure historical projection equals independent actual world anchor %s/%s@%s" % [actor, side, tick])
				checked += 1
	_check(checked >= 8, "04 multiple actors/feet/timestamps exercise exact anchor reconstruction")

func _test_gait_and_combat(viewer: Node) -> void:
	viewer.set_contact_mode("correction")
	var seam_count := 0
	var moves := {}
	for action in _recording.actions:
		if action.action_type == "move":
			if not moves.has(action.actor_id): moves[action.actor_id] = []
			moves[action.actor_id].append(action)
	for actor in moves:
		var rows: Array = moves[actor]
		for index in range(1,rows.size()):
			if rows[index-1].animation_hint != "run" or rows[index].animation_hint != "run" or rows[index-1].end_tick != rows[index].start_tick or _recording.ordinary_events[int(rows[index-1].start_seq)].payload.to != _recording.ordinary_events[int(rows[index].start_seq)].payload.from: continue
			var tick := float(rows[index].start_tick)
			viewer.seek_tick(tick-0.0001)
			var first := _state(viewer,actor)
			viewer.seek_tick(tick+0.0001)
			var second := _state(viewer,actor)
			_check(first.gait_session_id == second.gait_session_id and second.gait.phase_clock_seconds >= first.gait.phase_clock_seconds, "08/28 original compatible MOVE seam preserves gait " + actor)
			seam_count += 1
	_check(seam_count == 40, "08 all40 genuine compatible MOVE seams exercised")
	for tick in [11.0, 19.0, 23.0, 36.0, 37.0, 47.0, 48.0, 60.0, 61.0, 62.0, 67.0, 69.0, 70.0, 72.5, 81.0]:
		viewer.seek_tick(tick)
		for actor in viewer.drivers:
			var state := _state(viewer,actor)
			if not state.gait_pose_is_selected:
				_check(state.pose == state.a17_visible_pose, "10–16 combat/nonlocomotion disables correction safely %s@%s" % [actor,tick])

func _test_overlay_and_markers(viewer: Node) -> void:
	viewer.seek_tick(1.2)
	var original := _all(viewer)
	var timeline: Dictionary = viewer.timeline.get_snapshot()
	for enabled in [false,true,false,true]:
		viewer.set_contact_markers_enabled(enabled)
		_compare(viewer,original,"30 marker toggle never resamples/modifies contact or bones")
		_check(viewer.timeline.get_snapshot() == timeline,"30 marker toggle preserves timeline")
	viewer.set_overlay_enabled(false)
	_compare(viewer,original,"30 HP overlay toggle preserves actual contact/bones")
	viewer.set_overlay_enabled(true)
	for tick in [69.99,70.0,70.01,79.99,80.0,80.01]:
		viewer.seek_tick(tick)
		var expected := _all(viewer)
		var overlay: Dictionary = viewer.overlay.get_snapshot()
		viewer.seek_tick(0.0)
		viewer.seek_tick(tick)
		_compare(viewer,expected,"30 expiry/repeatedseek preserves contact identity")
		_check(viewer.overlay.get_snapshot() == overlay,"30 original aura/beams/pulses no duplicates on expiry seek")

func _test_seek_checkpoint_clock(viewer: Node) -> void:
	for tick in [0.75,1.2,1.9,6.8,11.4,36.4,69.8,70.2]:
		viewer.seek_tick(tick)
		var expected := _all(viewer)
		var checkpoint: Dictionary = viewer.timeline.create_checkpoint()
		var roundtrip: Variant = JSON.parse_string(JSON.stringify(checkpoint,"",true,true))
		viewer.seek_tick(75.0)
		_check(viewer.timeline.restore_checkpoint(roundtrip).ok,"24 checkpoint JSON restores active/terminal contact")
		viewer.call("_sync")
		_compare(viewer,expected,"23/24 exacttimestamp actual66pose+anchor reconstruction")
		viewer.set_playing(true)
		viewer.timeline.advance(0.007)
		viewer.call("_sync")
		viewer.set_playing(false)
		var reached: float = viewer.timeline.get_snapshot().position_tick
		var suffix := _all(viewer)
		viewer.seek_tick(0.0)
		viewer.seek_tick(reached)
		_compare(viewer,suffix,"24 checkpoint suffix matches directseek actualcontact/bones")
	viewer.seek_tick(1.0)
	var paused := _all(viewer)
	viewer.timeline.advance(2.0)
	viewer.call("_sync")
	_compare(viewer,paused,"25 pause freezes actual anchor/weight/pose")
	viewer.set_speed(2.0)
	viewer.set_playing(true)
	viewer.timeline.advance(0.025)
	viewer.call("_sync")
	viewer.set_playing(false)
	viewer.set_speed(1.0)
	var advanced := _all(viewer)
	var reached: float = viewer.timeline.get_snapshot().position_tick
	viewer.restart_viewer()
	viewer.set_playing(false)
	viewer.seek_tick(reached)
	_compare(viewer,advanced,"25/26/27 restart and2x playback reconstruct sameabsolute state")

func _test_rejection(viewer: Node) -> void:
	viewer.seek_tick(1.0)
	var before := _all(viewer)
	_check(not viewer.set_contact_mode("future_contact_mode"),"unsupported ablation mode rejected")
	_compare(viewer,before,"unsupported mode preserves actualworld/contact/pose")
	var checkpoint: Dictionary = viewer.timeline.create_checkpoint()
	for version in ["hp_link_presentation_checkpoint_v1","hp_link_presentation_checkpoint_v2","hp_link_presentation_checkpoint_v3","future_v99"]:
		var bad := checkpoint.duplicate(true)
		bad.checkpoint_version = version
		_check(not viewer.timeline.restore_checkpoint(bad).ok,"24 old/future checkpoint not silently reinterpreted " + version)
		_compare(viewer,before,"24 rejectedcheckpoint no bone/anchor mutation")
	var timeline: Dictionary = viewer.timeline.get_snapshot()
	var valid: Dictionary = timeline.actions.a0
	var invalid: Dictionary = valid.duplicate(true)
	invalid.foot_contact.policy_version = "unsupported_future_contact"
	var motion: Dictionary = timeline.motion.a0
	_check(viewer.drivers.a0.sync(invalid, timeline.time_ms, motion.position_cm, motion.facing_deg), "invalid contact descriptor retains valid current A1.7 sampling")
	var rejected := _state(viewer,"a0")
	_check(rejected.get("foot_contact_rejected",false) and rejected.pose == rejected.a17_visible_pose, "invalid contact falls back to current A1.7 pose without stale lock")
	_check(viewer.drivers.a0.sync(valid,timeline.time_ms,motion.position_cm,motion.facing_deg),"valid resync accepted after rejected contact")
	_compare(viewer,before,"27 valid resync reconstructs original actual contact state")

func _test_severe_and_invalid_original(viewer: Node) -> void:
	# The original encounter has no adjacent selected hit-to-down pair. These
	# direct action controls use the real rig without changing that recording.
	viewer.seek_tick(1.2)
	var driver: RefCounted = viewer.drivers.a0
	for row in [["hit", "hit_medium", 99.0], ["knockdown", "knockdown_back", 100.0], ["get_up", "get_up", 200.0]]:
		var action := {"instance_id": "@synthetic/contact-severe/" + row[0], "actor_id": "a0", "action_type": row[0], "logical_action": row[1], "animation_hint": row[1], "start_tick": 0.0, "end_tick": 8.0, "tick_rate": 10, "gait": {}}
		_check(driver.sync(action, row[2], Vector3.ZERO, 0.0), "14–16 SYNTHETIC actualrig severe action accepted " + row[0])
		var state: Dictionary = driver.get_snapshot()
		_check(state.pose == state.a17_visible_pose and state.foot_contacts.is_empty(), "14–16 SYNTHETIC hit/down/getup sequence never retains previous run anchor " + row[0])
	viewer.seek_tick(1.2)
	var expected := _all(viewer)
	var snapshot: Dictionary = viewer.timeline.get_snapshot()
	_check(not driver.sync(snapshot.actions.a0, NAN, Vector3.ZERO, 0.0), "27 invalid original clock rejected before mutation")
	_check(not driver.sync(snapshot.actions.a0, snapshot.time_ms, Vector3(INF,0,0), 0.0), "31 invalid original world rejected before mutation")
	_compare(viewer,expected,"27/31 invalid original inputs preserve existing actual pose and anchors")

func _test_solver_controls(viewer: Node) -> void:
	# The geometry is genuine; altered targets/weights are labeled pure controls,
	# never inserted into the authoritative action/contact recording.
	viewer.seek_tick(1.2)
	var skeleton := _skeleton(viewer.combatants.a0)
	var state := _state(viewer,"a0")
	var original: Array = state.a17_visible_pose
	var solver = load("res://BoundedLegSolver.gd").new()
	_check(solver.bind(skeleton).compatible,"18 actual leg solver binds independently")
	var world := _world_poses(skeleton,original)
	for foot in ["left","right"]:
		var side := "l" if foot == "left" else "r"
		var support: Vector3 = (world[skeleton.find_bone("ball_"+side)].origin + world[skeleton.find_bone("ball_leaf_"+side)].origin) * 0.5
		for weight in [NAN,-0.1,1.1]:
			var bad: Dictionary = solver.solve(original,skeleton.global_transform,foot,support,float(weight))
			_check(not bad.applied and bad.pose == original and not bad.fallback_reason.is_empty(),"22 SYNTHETIC invalid weight safe original pose " + foot)
		var far: Dictionary = solver.solve(original,skeleton.global_transform,foot,support+Vector3(10,0,0),1.0)
		_check(not far.applied and far.pose == original and far.fallback_reason == "excessive_anchor_distance","22 SYNTHETIC distant stale anchor safe original pose " + foot)
		var missing: Dictionary = solver.solve(original,skeleton.global_transform,"unknown_foot",support,1.0)
		_check(not missing.applied and missing.pose == original,"06 SYNTHETIC unknown foot never affects other leg")
		var altered := skeleton.global_transform
		altered.basis.x *= 1.1
		var scale_result: Dictionary = solver.solve(original,altered,foot,support,1.0)
		_check(not scale_result.applied and scale_result.pose == original,"21 SYNTHETIC unsupported nonuniform world scale safe fallback")
	var ref_skeleton := _skeleton(_reference)
	var ref_solver = load("res://BoundedLegSolver.gd").new()
	ref_solver.bind(ref_skeleton)
	var action := {"instance_id":"@synthetic/native-leg-reach","actor_id":"reference","action_type":"move","logical_action":"run","start_tick":0,"end_tick":20,"tick_rate":10,"gait":{}}
	var saw_near_straight := false
	var saw_unreachable := false
	for time_ms in range(0,1170,20):
		_reference_driver.sync(action,float(time_ms),Vector3.ZERO,0.0)
		var pose: Array = _reference_driver.get_snapshot().pose
		var measured := _world_poses(ref_skeleton,pose)
		var support: Vector3 = (measured[ref_skeleton.find_bone("ball_l")].origin + measured[ref_skeleton.find_bone("ball_leaf_l")].origin) * 0.5
		for offset in [Vector3(0.2,0,0),Vector3(-0.2,0,0),Vector3(0,0,0.2),Vector3(0,0,-0.2)]:
			var solved: Dictionary = ref_solver.solve(pose,ref_skeleton.global_transform,"left",support+offset,1.0)
			if solved.fallback_reason == "near_straight_knee":
				saw_near_straight = true
				_check(solved.pose == pose and not solved.applied,"19 SYNTHETIC actual nearstraight native knee not hyperextended")
			if solved.unreachable:
				saw_unreachable = true
				_check(solved.pose == pose and not solved.applied,"18 SYNTHETIC actualrig unreachable target falls back without stretch")
	_check(saw_near_straight,"19 native actual cycle exercises nearstraight guard")
	_check(saw_unreachable,"18 native actual cycle exercises unreachable guard")
	var ankle_index := ref_skeleton.find_bone("foot_l")
	var original_parent := ref_skeleton.get_bone_parent(ankle_index)
	ref_skeleton.set_bone_parent(ankle_index,ref_skeleton.find_bone("thigh_l"))
	_check(not ref_solver.bind(ref_skeleton).compatible,"21 SYNTHETIC incompatible actual hierarchy rejects mapping")
	ref_skeleton.set_bone_parent(ankle_index,original_parent)
	_check(ref_solver.bind(ref_skeleton).compatible,"21 restored real hierarchy binds again")

func _test_missing_rig() -> void:
	var actor = load("res://scripts/combat_replay/ReplayCombatant3D.gd").new()
	actor.hero_model_scene_path = "res://missing_synthetic_contact_rig.glb"
	root.add_child(actor)
	actor.configure_from_snapshot({"combatant_id":"missing","hero_id":999,"team_id":"a","max_hp":100,"starting_hp":100})
	await process_frame
	var driver = load("res://FootContactDriver.gd").new()
	var bound: Dictionary = driver.bind(actor)
	_check(bound.get("fallback",false) and not bound.get("foot_contact_compatible",true),"21 SYNTHETIC missing actualrig preserves honest A1.7 fallback")
	actor.queue_free()
	await process_frame
