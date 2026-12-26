extends SceneTree
## Actual production ReplayCombatant3D/Hero3D + imported rigs. The action timing
## below comes from the explicitly synthetic schedule, never server combat.
const Timeline = preload("res://HpLinkActionTimeline.gd")
const Driver = preload("res://HeroActionDriver.gd")
const Fixture = preload("res://HpLinkFixture.gd")
var _checks: int = 0
var _failures: int = 0
var _fixtures: Dictionary = {}

func _initialize() -> void:
	_run.call_deferred()

func _check(condition: bool, label: String) -> void:
	_checks += 1
	if condition:
		print("PASS " + label)
	else:
		_failures += 1
		push_error("FAIL " + label)

func _run() -> void:
	var loaded: Dictionary = Fixture.new().load_file("res://fixtures/presentation_cases.json")
	_check(loaded.ok, "validated A1.3 input loads unchanged")
	if not loaded.ok:
		quit(1)
		return
	for fixture in loaded.cases:
		_fixtures[fixture.case_id] = fixture
	_test_schedule_boundary()
	var scene: PackedScene = load("res://main.tscn") as PackedScene
	_check(scene != null, "isolated Hero3D scene loads")
	if scene == null:
		quit(1)
		return
	var viewer = scene.instantiate()
	root.add_child(viewer)
	await process_frame
	var initial_load: Dictionary = viewer.load_case("standard_20_60_5")
	_check(initial_load.ok, "viewer loads validated HP-link + labeled synthetic actions")
	if not initial_load.ok:
		viewer.queue_free()
		quit(1)
		return
	_test_real_rigs(viewer)
	_test_actions_and_overlay(viewer)
	_test_clock_and_seek(viewer)
	_test_terminal_cases(viewer)
	_test_restoration_feedback(viewer)
	_test_no_mutation(viewer)
	await _test_fallback()
	viewer.queue_free()
	await process_frame
	print("HERO3D_SYNC_TESTS checks=%d failures=%d" % [_checks, _failures])
	quit(0 if _failures == 0 else 1)

func _test_schedule_boundary() -> void:
	var fixture: Dictionary = _fixtures.standard_20_60_5.duplicate(true)
	var schedule: Dictionary = Timeline.make_synthetic_schedule(fixture)
	var timeline = Timeline.new()
	_check(timeline.load_fixture(fixture, schedule).ok, "synthetic schedule explicitly binds fixture UUID, ID and clock")
	_check(timeline.get_snapshot().synthetic and timeline.get_snapshot().timeline_label.begins_with("SYNTHETIC"), "synthetic provenance label cannot be mistaken for server action history")
	for key in ["schedule_version", "linked_case_id", "linked_battle_uuid"]:
		var bad: Dictionary = schedule.duplicate(true)
		bad[key] = "wrong"
		_check(not Timeline.new().load_fixture(fixture, bad).ok, "reject incompatible schedule " + key)
	for key in ["tick_rate", "start_tick", "end_tick"]:
		var bad: Dictionary = schedule.duplicate(true)
		bad[key] += 1
		_check(not Timeline.new().load_fixture(fixture, bad).ok, "reject mismatched timing " + key)
	var bad: Dictionary = schedule.duplicate(true)
	bad.synthetic = false
	_check(not Timeline.new().load_fixture(fixture, bad).ok, "reject falsely authoritative action schedule")
	bad = schedule.duplicate(true)
	bad.actions[2].instance_id = bad.actions[0].instance_id
	_check(not Timeline.new().load_fixture(fixture, bad).ok, "05 repeated clip requires distinct action instance")
	timeline.seek_tick(10)
	var locomotion_id: String = timeline.get_snapshot().actions.a0.instance_id
	bad = schedule.duplicate(true)
	bad.actions[0].instance_id = locomotion_id
	_check(not Timeline.new().load_fixture(fixture, bad).ok, "05 explicit action cannot collide with generated locomotion identity")
	bad = schedule.duplicate(true)
	bad.movements[0].instance_id = Timeline.LOCOMOTION_NAMESPACE + "forged-movement"
	_check(not Timeline.new().load_fixture(fixture, bad).ok, "05 explicit movement cannot occupy generated identity namespace")
	timeline.seek_tick(14)
	_check(timeline.get_snapshot().actions.a0.instance_id != locomotion_id and timeline.get_snapshot().actions.a0.logical_action == "basic_jab", "05 accepted locomotion identity cannot suppress next explicit attack")
	var named_idle: Dictionary = schedule.duplicate(true)
	named_idle.movements[0].instance_id = "idle"
	named_idle.movements[0].start_tick = 0
	var special = Timeline.new()
	var accepted: Dictionary = special.load_fixture(fixture, named_idle)
	var initial_idle: String = special.get_snapshot().actions.a0.instance_id if accepted.ok else ""
	special.seek_tick(0)
	_check(accepted.ok and special.get_snapshot().actions.a0.instance_id != initial_idle and special.get_snapshot().actions.a0.logical_action == "move", "05 movement named idle cannot collide with generated idle instance")
	bad = schedule.duplicate(true)
	bad.actions[4].interrupts_instance_id = null
	_check(not Timeline.new().load_fixture(fixture, bad).ok, "06 interruption cannot be silently inferred")
	bad = schedule.duplicate(true)
	bad.actions[4].interrupts_instance_id = "a:jab:2"
	_check(not Timeline.new().load_fixture(fixture, bad).ok, "06 hit cannot interrupt unrelated actor identity")
	bad = schedule.duplicate(true)
	bad.movements[3].from_cm[0] += 1
	_check(not Timeline.new().load_fixture(fixture, bad).ok, "10 discontinuous synthetic movement rejected")
	for item in _fixtures.values():
		_check(Timeline.new().load_fixture(item, Timeline.make_synthetic_schedule(item)).ok, "A1.3 case remains usable: " + item.case_id)

func _action(viewer: Node, id: String = "a0") -> Dictionary:
	return viewer.drivers[id].get_snapshot()

func _same_pose(first: Dictionary, second: Dictionary) -> bool:
	if first.instance_id != second.instance_id or first.clip != second.clip or first.logical_action != second.logical_action or not is_equal_approx(first.clip_time, second.clip_time) or first.pose.size() != second.pose.size():
		return false
	for index in first.pose.size():
		if not (first.pose[index] as Transform3D).is_equal_approx(second.pose[index]):
			return false
	return (first.world_position as Vector3).is_equal_approx(second.world_position)

func _bones_differ(first: Dictionary, second: Dictionary) -> bool:
	for index in mini(first.pose.size(), second.pose.size()):
		if not (first.pose[index] as Transform3D).is_equal_approx(second.pose[index]):
			return true
	return false

func _vec(raw: Array) -> Vector3:
	return Vector3(float(raw[0]), float(raw[1]), float(raw[2]))

func _test_real_rigs(viewer: Node) -> void:
	viewer.seek_tick(0)
	for id in ["a0", "b0", "c0"]:
		var action := _action(viewer, id)
		_check(not action.fallback and not action.visual.get("uses_fallback", true) and action.visual.get("has_animation_player", false) and action.pose.size() > 20, "01 actual compatible Hero3D rig and skeleton " + id)
		_check(action.logical_action == "idle" and not action.clip.is_empty(), "03 existing idle clip " + id)
	viewer.seek_tick(9)
	_check(_action(viewer).logical_action == "move" and not _action(viewer).clip.is_empty(), "03 existing movement clip plays")

func _test_actions_and_overlay(viewer: Node) -> void:
	viewer.seek_tick(14)
	var attack_start := _action(viewer)
	viewer.seek_tick(20)
	var action := _action(viewer)
	var state: Dictionary = viewer.timeline.get_snapshot()
	_check(action.logical_action == "basic_jab" and action.instance_id == "a:jab:1" and action.clip_time > 0, "04 existing attack clip plays at scheduled phase")
	_check(is_equal_approx(action.clip_time, action.requested_clip_time), "04 actual AnimationPlayer position matches absolute phase request")
	_check(_bones_differ(attack_start, action), "04 attack playback changes actual skeleton bones, not just a clip label")
	_check(_action(viewer, "c0").logical_action == "hit_body", "06 existing hit reaction plays on C")
	_check(state.links.size() == 1 and state.motion.b0.moving and _action(viewer, "b0").logical_action == "move", "07 movement coexists with active HP-link")
	_check(state.links.size() == 1 and action.logical_action == "basic_jab", "08 attack coexists with active HP-link")
	_check(state.links.size() == 1 and _action(viewer, "c0").logical_action == "hit_body", "09 hit reaction coexists with active HP-link")
	viewer.seek_tick(28)
	state = viewer.timeline.get_snapshot()
	for id in ["a0", "b0", "c0"]:
		_check(state.motion[id].moving, "10 independent movement of role " + id)
		var expected: Vector3 = state.motion[id].position_cm / 100.0 + Vector3(0, 1.15, 0)
		_check(viewer.drivers[id].get_anchor_world().is_equal_approx(expected), "11 stable chest anchor tracks " + id)
	var rendered: Dictionary = viewer.overlay.get_snapshot()
	for link_id in state.links:
		var link: Dictionary = state.links[link_id]
		var source: Dictionary = state.sources[link.source_id]
		var actor_ids: Array = [source.owner_id, link.controller_id, link.recipient_id]
		var route: Array = rendered.link_endpoints[link_id]
		var owner_anchor: Vector3 = viewer.drivers[source.owner_id].get_anchor_world()
		var recipient_anchor: Vector3 = viewer.drivers[link.recipient_id].get_anchor_world()
		var lift := Vector3(0, 0.14 if owner_anchor.x > recipient_anchor.x else -0.14, 0)
		for index in range(3):
			_check(_vec(route[index]).is_equal_approx(viewer.drivers[actor_ids[index]].get_anchor_world() + lift), "11 rendered directional endpoint follows moving role " + actor_ids[index])
		var connection: Node3D = viewer.overlay.get("_links")[link_id]
		for segment in range(2):
			var stem: Node3D = connection.get_child(segment).get_child(0)
			_check(stem.global_position.is_equal_approx((_vec(route[segment]) + _vec(route[segment + 1])) * 0.5), "11 actual beam mesh tracks latest endpoint midpoint " + str(segment))
	var aura: Node3D = viewer.overlay.get("_sources")["source:a"]
	_check(aura.global_position.is_equal_approx(viewer.drivers.a0.get_anchor_world() - Vector3(0, 1, 0)), "11 actual source aura follows moving donor")
	_check(_action(viewer, "b0").logical_action == "skill_cast_start", "existing skill animation while link remains active")
	viewer.seek_tick(30)
	state = viewer.timeline.get_snapshot()
	_check(_action(viewer, "b0").instance_id == "b:hit:interrupt" and state.actions.b0.interrupts_instance_id == "b:cast:interrupted", "06 explicit synthetic interruption is distinguishable from overlay replacement")
	viewer.seek_tick(36.5)
	_check(_action(viewer, "b0").logical_action == "move", "interrupted cast does not resume after hit completion")
	viewer.seek_tick(23.5)
	var first := _action(viewer)
	viewer.seek_tick(24)
	var second := _action(viewer)
	_check(first.clip == second.clip and first.instance_id != second.instance_id and second.clip_time == 0 and second.action_start_count == first.action_start_count + 1, "05 distinct repeated attack restarts same clip exactly once")
	viewer.seek_tick(24)
	_check(_action(viewer).action_start_count == second.action_start_count and _same_pose(second, _action(viewer)), "05 duplicate same action instance does not restart")
	viewer.seek_tick(20.5)
	var baseline := {}
	for id in ["a0", "b0", "c0"]:
		baseline[id] = _action(viewer, id)
	viewer.set_overlay_enabled(false)
	_check(not viewer.get_visual_snapshot().overlay_toggle_pressed and not viewer.overlay.visible, "overlay API synchronizes checkbox and visibility off")
	for id in baseline:
		_check(_same_pose(baseline[id], _action(viewer, id)) and baseline[id].action_start_count == _action(viewer, id).action_start_count, "18 overlay off cannot change action phase/identity/bones " + id)
	viewer.set_overlay_enabled(true)
	_check(viewer.get_visual_snapshot().overlay_toggle_pressed and viewer.overlay.visible, "overlay API synchronizes checkbox and visibility on")
	for id in baseline:
		_check(_same_pose(baseline[id], _action(viewer, id)) and baseline[id].action_start_count == _action(viewer, id).action_start_count, "18 overlay on cannot change action phase/identity/bones " + id)
	# Direct overlay calls receive only copied values, never an actor/action owner.
	state = viewer.timeline.get_snapshot()
	var anchors := {}
	for id in viewer.drivers:
		anchors[id] = viewer.drivers[id].get_anchor_world()
	for repeat in 3:
		viewer.overlay.update_overlay(state, anchors)
	for id in baseline:
		_check(_same_pose(baseline[id], _action(viewer, id)) and baseline[id].action_start_count == _action(viewer, id).action_start_count, "18 repeated overlay event cannot call/restart/seek action " + id)
	viewer.seek_tick(56)
	_check(_action(viewer, "b0").logical_action == "skill_cast_loop", "existing skill loop clip")
	viewer.seek_tick(65)
	_check(_action(viewer, "b0").logical_action == "skill_cast_release", "existing skill release clip")

func _test_clock_and_seek(viewer: Node) -> void:
	viewer.seek_tick(20.5)
	viewer.set_playing(false)
	var paused: Dictionary = viewer.timeline.get_snapshot()
	var pose := _action(viewer)
	viewer.timeline.advance(3.0)
	viewer.seek_tick(viewer.timeline.get_snapshot().position_tick)
	_check(viewer.timeline.get_snapshot() == paused and _same_pose(pose, _action(viewer)), "14 pause freezes common clock and bone pose")
	viewer.set_playing(true)
	viewer.timeline.advance(0.1)
	viewer.seek_tick(viewer.timeline.get_snapshot().position_tick)
	_check(is_equal_approx(viewer.timeline.get_snapshot().position_tick, 21.5) and _action(viewer).clip_time > pose.clip_time, "14 resume advances actions and HP-link on one clock")
	viewer.set_speed(2.0)
	viewer.timeline.advance(0.1)
	viewer.seek_tick(viewer.timeline.get_snapshot().position_tick)
	_check(is_equal_approx(viewer.timeline.get_snapshot().position_tick, 23.5), "15 double speed shares same timeline")
	viewer.set_playing(false)
	viewer.set_speed(1.0)
	viewer.seek_tick(20.5)
	var expected := {}
	for id in viewer.drivers:
		expected[id] = _action(viewer, id)
	var expected_state: Dictionary = viewer.timeline.get_snapshot()
	var expected_overlay: Dictionary = viewer.overlay.get_snapshot()
	for tick in [60.0, 12.0, 35.0, 80.0, -1.0, 20.5, 20.5]:
		viewer.seek_tick(tick)
	_check(viewer.timeline.get_snapshot() == expected_state, "17 repeated seek restores identical logical HP-link/action state")
	_check(viewer.overlay.get_snapshot() == expected_overlay, "17 repeated seek restores identical overlay IDs, anchors, routes and actual node count")
	for id in expected:
		_check(_same_pose(expected[id], _action(viewer, id)), "17 backward/forward seek restores all actual bone transforms " + id)
	viewer.restart_viewer()
	var clean: Dictionary = viewer.timeline.get_snapshot()
	var clean_overlay: Dictionary = viewer.overlay.get_snapshot()
	_check(clean.sources.is_empty() and clean.links.is_empty() and clean.recent_pulses.is_empty(), "16 restart removes all link effects")
	viewer.seek_tick(20.5)
	viewer.restart_viewer()
	_check(viewer.timeline.get_snapshot() == clean, "16 repeated restart has no duplicate logical effects")
	_check(viewer.overlay.get_snapshot() == clean_overlay and clean_overlay.node_count == 1, "16 repeated restart leaves only the empty overlay owner")
	viewer.set_playing(true)
	for step in 43:
		viewer.timeline.advance(0.05)
		viewer.seek_tick(viewer.timeline.get_snapshot().position_tick)
	viewer.set_playing(false)
	for id in expected:
		_check(_same_pose(expected[id], _action(viewer, id)), "17 continuous playback matches direct seek bone pose " + id)
	_check(viewer.overlay.get_snapshot() == expected_overlay, "17 continuous playback and direct seek have identical overlay node allocation")
	viewer.seek_tick(10)
	_check(viewer.timeline.get_snapshot().sources.size() == 1 and viewer.timeline.get_snapshot().links.size() == 1 and viewer.timeline.get_snapshot().applied_event_count == 2, "same-tick source and link ordering retained")

func _test_terminal_cases(viewer: Node) -> void:
	viewer.load_case("successive_links")
	viewer.seek_tick(39.9)
	var before := _action(viewer)
	viewer.seek_tick(40)
	var after := _action(viewer)
	var state: Dictionary = viewer.timeline.get_snapshot()
	_check(before.instance_id == "a:cross:cancel-overlap" and after.instance_id == before.instance_id and before.clip == after.clip and before.action_start_count == after.action_start_count and after.clip_time > before.clip_time, "12 link cancellation during action preserves action ownership")
	_check(not state.links.has("link:abc") and state.links.has("link:acb"), "12 successor link removes only cancelled visual identity")
	viewer.load_case("link_expiry")
	viewer.seek_tick(50)
	state = viewer.timeline.get_snapshot()
	_check(state.links.is_empty() and state.motion.b0.moving and _action(viewer, "b0").logical_action == "skill_cast_start", "12 link expires during independent movement and skill")
	viewer.load_case("standard_20_60_5")
	viewer.seek_tick(79)
	_check(viewer.timeline.get_snapshot().motion.a0.moving, "source owner moves immediately before terminal boundary")
	viewer.seek_tick(80)
	state = viewer.timeline.get_snapshot()
	_check(state.sources.is_empty() and state.links.is_empty() and state.recent_pulses.is_empty(), "13 source terminal boundary clears aura links and pulse state")
	var overlay: Dictionary = viewer.overlay.get_snapshot()
	_check(overlay.get("node_count", -1) == 1, "13 only empty overlay owner remains after source termination")

func _test_restoration_feedback(viewer: Node) -> void:
	var cases := {
		"standard_20_60_5": ["source:a@20:a0", "source:a@20:c0"],
		"full_donor": ["source:a@20:c0"],
		"full_recipient": ["source:a@20:a0"],
		"zero_fraction": ["source:a@20:a0"],
	}
	for case_id in cases:
		viewer.load_case(case_id)
		viewer.seek_tick(20)
		var overlay: Dictionary = viewer.overlay.get_snapshot()
		_check(overlay.response_ids == cases[case_id], "actual restoration nodes only for restored > 0: " + case_id)
		_check(not overlay.response_ids.has("source:a@20:b0"), "controller has no invented healing feedback: " + case_id)
		for response_id in overlay.response_ids:
			var actor_id: String = response_id.get_slice("@", 1).get_slice(":", 1)
			var response: Node3D = viewer.overlay.get("_responses")[response_id]
			_check(response.global_position.is_equal_approx(viewer.drivers[actor_id].get_anchor_world() - Vector3(0, 0.95, 0)), "restoration mesh follows actual recipient anchor " + response_id)
	viewer.load_case("recipient_missing_3")
	viewer.seek_tick(20)
	var clipped: Node = viewer.overlay.get("_responses")["source:a@20:c0"]
	_check(clipped.get_node("ActualRestoration").text == "+3 HP", "actual renderer label shows restored3, not raw12/overheal9")
	viewer.load_case("successive_links")
	viewer.seek_tick(40)
	var overlay: Dictionary = viewer.overlay.get_snapshot()
	_check(overlay.response_ids == ["source:a@40:a0", "source:a@40:b0"] and not overlay.response_ids.has("source:a@40:c0"), "former controller receives feedback only after authoritative role changes to healed recipient")
	viewer.load_case("standard_20_60_5")

func _test_no_mutation(viewer: Node) -> void:
	var fixture: Dictionary = _fixtures.standard_20_60_5.duplicate(true)
	var schedule: Dictionary = Timeline.make_synthetic_schedule(fixture)
	var original_fixture: String = JSON.stringify(fixture)
	var original_schedule: String = JSON.stringify(schedule)
	var timeline = Timeline.new()
	timeline.load_fixture(fixture, schedule)
	for tick in [20, 80, 0, 40, 20]:
		timeline.seek_tick(tick)
	var copy: Dictionary = timeline.get_snapshot()
	copy.actors.a0.hp = 0
	copy.actions.a0.logical_action = "death"
	_check(timeline.get_snapshot().actors.a0.hp == 48 and timeline.get_snapshot().actions.a0.logical_action == "basic_jab", "19 snapshots cannot mutate internal authoritative projection or action schedule")
	_check(JSON.stringify(fixture) == original_fixture and JSON.stringify(schedule) == original_schedule, "19 supplied HP/stamina/server projection and synthetic input remain unchanged")
	viewer.seek_tick(20)
	var actor_hp: Dictionary = {}
	for id in viewer.combatants:
		actor_hp[id] = [viewer.combatants[id].hp, viewer.combatants[id].stamina]
	viewer.set_overlay_enabled(false)
	viewer.set_overlay_enabled(true)
	for id in viewer.combatants:
		_check(actor_hp[id] == [viewer.combatants[id].hp, viewer.combatants[id].stamina], "19 overlay does not write display combatant resources " + id)
	_check(not Fixture.new().validate_case({"replay_version": 3, "events": [{"event_type": "HEAL"}]}).ok, "20 ordinary replay remains outside experimental loading boundary")

func _test_fallback() -> void:
	# Resolve production scenes after SceneTree autoload initialization.
	var combatant = load("res://scripts/combat_replay/ReplayCombatant3D.gd").new()
	combatant.hero_model_scene_path = "res://fixtures/intentionally_missing_model.glb"
	root.add_child(combatant)
	combatant.configure_from_snapshot({"combatant_id": "fallback", "hero_id": 999, "team_id": "a", "max_hp": 100, "starting_hp": 100})
	await process_frame
	var driver = Driver.new()
	var result: Dictionary = driver.bind(combatant)
	_check(result.ok and result.fallback and driver.get_snapshot().visual.get("uses_fallback", false), "02 missing rig produces explicit capsule fallback, never claimed as real animation")
	driver.sync({"instance_id": "fallback:idle", "logical_action": "idle", "start_tick": 0, "end_tick": 80, "tick_rate": 10}, 1000, Vector3.ZERO)
	_check(driver.get_snapshot().fallback and driver.get_snapshot().pose.is_empty(), "02 fallback remains functional without fabricated bone/clip success")
	combatant.queue_free()
	await process_frame
