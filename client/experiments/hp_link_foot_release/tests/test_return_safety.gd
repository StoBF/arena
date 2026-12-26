extends SceneTree
## Additional actual-viewer safety controls. Genuine selected-action barriers
## are discovered from the unchanged recording; missing rigs are labeled controls.
const FIXTURE := "res://fixtures/authoritative_encounter.json"
const EPS := 0.00001
var _checks := 0
var _failures := 0
var _viewer: Node

func _initialize() -> void:
	_run.call_deferred()

func _check(ok: bool, label: String) -> void:
	_checks += 1
	if ok: print("PASS " + label)
	else:
		_failures += 1
		push_error("FAIL " + label)

func _pose_equal(first: Array, second: Array) -> bool:
	if first.size() != second.size(): return false
	for index in first.size():
		var a: Transform3D = first[index]; var b: Transform3D = second[index]
		if a.origin.distance_to(b.origin) > EPS: return false
		for axis in 3:
			if a.basis[axis].distance_to(b.basis[axis]) > EPS: return false
	return true

func _run() -> void:
	var original_bytes := FileAccess.get_file_as_bytes(FIXTURE)
	_viewer = load("res://main.tscn").instantiate()
	root.add_child(_viewer)
	await process_frame
	_viewer.set_process(false); _viewer.set_playing(false)
	_check(_viewer.get_visual_snapshot().validated, "actual return viewer accepts unchanged fixture")
	if not _viewer.get_visual_snapshot().validated:
		_finish(); return
	await _test_old_checkpoint_and_baseline()
	_test_genuine_barriers()
	_test_invalid_descriptors()
	await _test_missing_rig()
	_test_failed_load()
	_check(FileAccess.get_file_as_bytes(FIXTURE) == original_bytes, "all safety controls preserve original recording bytes")
	_viewer.queue_free()
	await process_frame
	_finish()

func _finish() -> void:
	print("RETURN_SAFETY_TESTS checks=%d failures=%d" % [_checks, _failures])
	quit(0 if _failures == 0 else 1)

func _test_old_checkpoint_and_baseline() -> void:
	var old = load("res://FootContactTimeline.gd").new()
	var another = load("res://FootContactTimeline.gd").new()
	_check(old.load_recording(_viewer._recording).ok and another.load_recording(_viewer._recording).ok, "unchanged A18 timeline remains independently constructible")
	old.seek_tick(0.8)
	var prior: Dictionary = old.get_snapshot()
	var v4: Dictionary = JSON.parse_string(JSON.stringify(old.create_checkpoint(), "", true, true))
	_check(v4.checkpoint_version == "hp_link_presentation_checkpoint_v4" and another.restore_checkpoint(v4).ok and another.get_snapshot() == prior, "prior v4 checkpoint retains original A18 semantics and exact state")
	_viewer.seek_tick(0.8)
	var v5: Dictionary = _viewer.timeline.create_checkpoint()
	_check(not _viewer.timeline.restore_checkpoint(v4).ok, "new viewer never silently reinterprets old v4")
	_check(not old.restore_checkpoint(v5).ok and old.get_snapshot() == prior, "old viewer rejects new v5 atomically")
	var reference = load("res://scripts/combat_replay/ReplayCombatant3D.gd").new()
	root.add_child(reference)
	reference.configure_from_snapshot({"combatant_id": "reference_a18", "hero_id": 999, "team_id": "a", "max_hp": 100, "starting_hp": 100})
	reference.visible = false
	var driver = load("res://FootContactDriver.gd").new()
	_check(driver.bind(reference).get("foot_contact_compatible", false), "independent actual rig uses unchanged A18 driver")
	driver.set_contact_validator(Callable(old, "validate_contact_descriptor")); driver.set_contact_mode("correction")
	_viewer.set_contact_mode("correction")
	for tick in [0.8, 1.2, 6.5, 10.99, 11.0, 69.8, 70.5]:
		old.seek_tick(tick); _viewer.seek_tick(tick)
		var value: Dictionary = old.get_snapshot()
		_check(driver.sync(value.actions.a0, value.time_ms, value.motion.a0.position_cm, value.motion.a0.facing_deg), "independent original A18 sample accepts " + str(tick))
		var a: Dictionary = driver.get_snapshot(); var b: Dictionary = _viewer.drivers.a0.get_snapshot()
		_check(a.pose.size() == 66 and _pose_equal(a.pose, b.pose) and a.foot_contacts == b.foot_contacts and a.instance_id == b.instance_id and a.world_position == b.world_position, "selectable A18 baseline preserves actual pose/contact/action/world " + str(tick))
	reference.queue_free()
	await process_frame

func _test_genuine_barriers() -> void:
	_viewer.set_contact_mode("budget")
	var seen := {}; var forced := 0
	for tick in range(int(_viewer._recording.end_tick) + 1):
		_viewer.seek_tick(float(tick) + 0.05)
		var value: Dictionary = _viewer.timeline.get_snapshot()
		for actor in value.actions:
			var action: Dictionary = value.actions[actor]
			var kind: String = str(action.action_type)
			var is_forced: bool = kind == "move" and not action.logical_action in ["run", "walk", "move"]
			if not is_forced and not kind in ["attack", "cast", "release", "hit", "knockdown", "get_up", "death"]: continue
			var key: String = ("forced:" + str(action.logical_action)) if is_forced else kind
			if seen.has(key): continue
			seen[key] = {"actor_id": actor, "tick": value.position_tick, "instance_id": action.instance_id}
			if is_forced: forced += 1
			var state: Dictionary = _viewer.drivers[actor].get_snapshot()
			_check(state.pose.size() == 66 and _pose_equal(state.pose, state.a17_visible_pose), "genuine selected barrier keeps current A17 bones " + key)
			for foot in ["left", "right"]:
				_check(not value.contacts[actor][foot].eligible and not state.foot_contacts.get(foot, {}).get("applied", false), "genuine barrier cannot apply return offset " + key + ":" + foot)
	_check(seen.has("attack") and seen.has("hit") and seen.has("knockdown") and seen.has("get_up"), "actual capture covers attack/hit/down/get-up safety barriers")
	print("RETURN_GENUINE_BARRIERS " + JSON.stringify({"cases": seen, "selected_forced_categories": forced, "death_claimed": seen.has("death"), "cast_claimed": seen.has("cast")}))

func _test_invalid_descriptors() -> void:
	_viewer.set_contact_mode("budget"); _viewer.seek_tick(0.8)
	var value: Dictionary = _viewer.timeline.get_snapshot(); var original: Dictionary = value.actions.a0
	var controls: Array = []
	for bad in [true, [], "invalid", {"policy_version": "future"}]:
		var action: Dictionary = original.duplicate(true); action.foot_release = bad; controls.append(action)
	var action: Dictionary = original.duplicate(true); action.erase("foot_release"); controls.append(action)
	action = original.duplicate(true); action.foot_release.time_ms += 1.0; controls.append(action)
	action = original.duplicate(true); action.foot_contact.left.weight = true; controls.append(action)
	for index in controls.size():
		_check(_viewer.drivers.a0.sync(controls[index], value.time_ms, value.motion.a0.position_cm, value.motion.a0.facing_deg), "invalid added descriptor safely samples valid current A17 " + str(index))
		var state: Dictionary = _viewer.drivers.a0.get_snapshot()
		_check((not state.return_error.is_empty() or state.foot_contact_rejected) and _pose_equal(state.pose, state.a17_visible_pose), "invalid contact/return data cannot leave stale corrected bones " + str(index))
		_viewer.call("_sync")
	_check(_viewer.drivers.a0.get_snapshot().return_error.is_empty(), "valid resync recovers after every explicit invalid-data fallback")

func _test_missing_rig() -> void:
	var actor = load("res://scripts/combat_replay/ReplayCombatant3D.gd").new()
	actor.hero_model_scene_path = "res://synthetic_missing_return_rig.glb"
	root.add_child(actor)
	actor.configure_from_snapshot({"combatant_id": "synthetic_missing", "hero_id": 999, "team_id": "a", "max_hp": 100, "starting_hp": 100})
	await process_frame
	var driver = load("res://FootOffsetReleaseDriver.gd").new()
	var bound: Dictionary = driver.bind(actor)
	_check(bound.get("fallback", false) and not bound.get("foot_contact_compatible", true), "SYNTHETIC missing rig retains explicit honest fallback")
	driver.set_contact_validator(Callable(_viewer.timeline, "validate_contact_descriptor"))
	var prepared: Dictionary = driver.configure_return(_viewer.timeline, "a0")
	_check(prepared.ok, "SYNTHETIC missing rig permits bounded zero-correction plan without fabricated geometry")
	if prepared.ok:
		var plan: Dictionary = driver.get_release_plan(); var all_zero := true
		for foot in ["left", "right"]:
			for episode in plan.plans[foot]: all_zero = all_zero and episode.gain == 0.0
		_check(all_zero and not plan.rig_reason.is_empty(), "SYNTHETIC incompatible rig cannot admit any return offset")
		_viewer.seek_tick(0.8); var value: Dictionary = _viewer.timeline.get_snapshot()
		var action: Dictionary = value.actions.a0.duplicate(true)
		action.foot_release.plan_binding = plan.binding
		driver.set_contact_mode("budget")
		_check(driver.sync(action, value.time_ms, value.motion.a0.position_cm, value.motion.a0.facing_deg), "SYNTHETIC missing rig still accepts original action/world timing safely")
		var state: Dictionary = driver.get_snapshot()
		_check(state.fallback and not state.foot_contact_rig.compatible and state.pose.size() != 66 and state.return_states.is_empty(), "SYNTHETIC fallback cannot claim real-rig correction or hold stale offsets")
	actor.queue_free()
	await process_frame

func _test_failed_load() -> void:
	_viewer.set_contact_mode("budget"); _viewer.seek_tick(0.8)
	var rejected: Dictionary = _viewer.load_recording("res://synthetic_missing_recording.json")
	_check(not rejected.ok and not _viewer.get_visual_snapshot().validated, "missing new recording clears validated badge")
	var overlay: Dictionary = _viewer.overlay.get_snapshot()
	# HpLinkOverlay._count(self) includes its persistent root. The safety contract
	# is no dynamic effect children or identities, not destruction of that root.
	_check(_viewer.drivers.is_empty() and _viewer.combatants.is_empty() and _viewer._contact_markers.is_empty() and _viewer._contact_root.get_child_count() == 0, "failed load removes corrected rigs and all contact marker children")
	_check(_viewer.overlay.get_child_count() == 0 and overlay.source_count == 0 and overlay.link_count == 0 and overlay.pulse_count == 0 and overlay.response_count == 0, "failed load clears all dynamic overlay effects while preserving its empty root")
	_check(overlay.anchors.is_empty() and overlay.link_endpoints.is_empty(), "failed load clears historical overlay anchors and routes")
	print("RETURN_FAILURE_CLEANUP " + JSON.stringify({"actors": _viewer.combatants.size(), "drivers": _viewer.drivers.size(), "contact_marker_children": _viewer._contact_root.get_child_count(), "overlay": overlay}))
	_check(_viewer.timeline.get_snapshot().is_empty() and _viewer.timeline.create_checkpoint().is_empty(), "failed load cannot retain old return checkpoint/clock")
	var future = load("res://FootOffsetReleaseTimeline.gd").new()
	var raw: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(FIXTURE)); raw.tick_rate = 20
	_check(not future.load_recording(raw).ok and future.get_snapshot().is_empty(), "bounded10Hz integration rejects another clock without fabricating timing")
