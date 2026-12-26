extends SceneTree
## Actual imported Hero3D players/bones driven by the captured server encounter.
## Pure contract/adversarial coverage lives in the separate timeline test.

const RECORDING_PATH := "res://fixtures/authoritative_encounter.json"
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


func _run() -> void:
	_original_bytes = FileAccess.get_file_as_string(RECORDING_PATH)
	var parsed: Variant = JSON.parse_string(_original_bytes)
	_check(parsed is Dictionary, "local server recording is available")
	if not parsed is Dictionary:
		_finish()
		return
	_recording = parsed
	# Load production-dependent scripts after the SceneTree autoloads exist.
	var packed: PackedScene = load("res://main.tscn") as PackedScene
	_check(packed != null, "isolated authoritative scene loads after autoloads")
	if packed == null:
		_finish()
		return
	var viewer = packed.instantiate()
	root.add_child(viewer)
	viewer.set_playing(false)
	await process_frame
	var visual: Dictionary = viewer.get_visual_snapshot()
	_check(visual.validated and not visual.synthetic, "combined validation enables server provenance without synthetic schedule")
	if not visual.validated:
		print("RECORDING_VALIDATION_ERROR " + str(visual.get("error", "unknown rejection")))
		viewer.queue_free()
		await process_frame
		_finish()
		return
	_check(visual.battle_uuid == _recording.battle_uuid and not visual.provenance.is_empty(), "viewer retains exact encounter identity and capture provenance")
	_check(visual.badge.begins_with("VALIDATED LOCAL SERVER CAPTURE") and visual.badge.contains("visual timing"), "badge distinguishes validated server capture from visual timing policy")
	_test_rigs_and_motion(viewer)
	_test_actions(viewer)
	_test_overlay(viewer)
	_test_clock_and_seek(viewer)
	_test_checkpoint(viewer)
	_test_terminal_cleanup(viewer)
	_test_read_only_resources(viewer)
	_test_rejected_load(viewer)
	_check(FileAccess.get_file_as_string(RECORDING_PATH) == _original_bytes, "scene and all playback controls leave recording bytes unchanged")
	viewer.queue_free()
	await process_frame
	_finish()


func _finish() -> void:
	print("AUTHORITATIVE_SCENE_TESTS checks=%d failures=%d" % [_checks, _failures])
	quit(0 if _failures == 0 else 1)


func _action(viewer: Node, id: String = "a0") -> Dictionary:
	return viewer.drivers[id].get_snapshot()


func _poses(viewer: Node) -> Dictionary:
	var result := {}
	for id in viewer.drivers:
		result[id] = _action(viewer, id)
	return result


func _same_pose(first: Dictionary, second: Dictionary) -> bool:
	if first.instance_id != second.instance_id or first.clip != second.clip or first.logical_action != second.logical_action or not is_equal_approx(first.clip_time, second.clip_time) or first.pose.size() != second.pose.size():
		return false
	for index in range(first.pose.size()):
		if not (first.pose[index] as Transform3D).is_equal_approx(second.pose[index]):
			return false
	return (first.world_position as Vector3).is_equal_approx(second.world_position)


func _bones_differ(first: Dictionary, second: Dictionary) -> bool:
	for index in range(mini(first.pose.size(), second.pose.size())):
		if not (first.pose[index] as Transform3D).is_equal_approx(second.pose[index]):
			return true
	return false


func _vec(raw: Array) -> Vector3:
	return Vector3(float(raw[0]), float(raw[1]), float(raw[2]))


func _check_poses(viewer: Node, expected: Dictionary, label: String) -> void:
	for id in expected:
		_check(_same_pose(expected[id], _action(viewer, id)), label + " " + id)


func _test_rigs_and_motion(viewer: Node) -> void:
	_check(viewer.combatants.size() == 4 and viewer.drivers.size() == 4, "all four authoritative actors receive distinct real scene instances")
	viewer.seek_tick(-1)
	for actor in _recording.initial_actors:
		var id: String = actor.id
		var state := _action(viewer, id)
		_check(not state.fallback and not state.visual.get("uses_fallback", true) and state.visual.get("has_animation_player", false) and state.pose.size() == 66, "actual imported Hero3D rig/player/66 bones " + id)
		_check(state.logical_action == "idle" and not state.clip.is_empty(), "existing idle clip before first server boundary " + id)
		_check((state.world_position as Vector3).is_equal_approx(_vec(actor.position_cm) / 100.0), "initial world transform retains real server coordinates " + id)
		var descriptor: Dictionary = viewer.timeline.get_snapshot().actions[id]
		_check(descriptor.provenance_seqs.is_empty() and descriptor.timing_basis == "visual_policy", "pre-encounter idle honestly identifies presentation policy " + id)
	viewer.seek_tick(1.5)
	var snapshot: Dictionary = viewer.timeline.get_snapshot()
	for id in viewer.drivers:
		var state := _action(viewer, id)
		_check(snapshot.motion[id].moving and snapshot.actions[id].action_type == "move" and state.logical_action == snapshot.actions[id].logical_action and not state.clip.is_empty(), "server movement uses existing rig clip " + id)
		_check(not snapshot.actions[id].provenance_seqs.is_empty(), "movement instance keeps server event sequence provenance " + id)
		_check((state.world_position as Vector3).is_equal_approx(snapshot.motion[id].position_cm / 100.0), "driver samples recorded movement without staged origin " + id)
		_check(viewer.drivers[id].get_anchor_world().is_equal_approx(state.world_position + Vector3(0, 1.15, 0)), "body anchor follows actual hero transform " + id)
	_check(snapshot.links.size() == 1, "movement and active HP-link coexist in one encounter")
	viewer.seek_tick(2.5)
	var stopped_frame: Dictionary = viewer.timeline.get_snapshot()
	_check(stopped_frame.actions.e0.action_type == "move" and not stopped_frame.motion.e0.moving and (stopped_frame.motion.e0.position_cm as Vector3).is_equal_approx(Vector3(-1425, 0, -1200)), "completed-frame interpolation honestly holds E0 while its final MOVE display window remains active")


func _test_actions(viewer: Node) -> void:
	viewer.seek_tick(4.0)
	var early_hit := _action(viewer, "c0")
	viewer.seek_tick(4.5)
	var hit := _action(viewer, "c0")
	var state: Dictionary = viewer.timeline.get_snapshot()
	_check(state.actions.c0.action_type == "hit" and hit.logical_action.begins_with("hit") and not hit.clip.is_empty(), "real incoming server hit selects existing reaction clip")
	_check(_bones_differ(early_hit, hit), "reaction phase changes actual skeleton transforms")
	_check(state.actions.e0.action_type == "attack" and not _action(viewer, "e0").clip.is_empty() and state.links.size() == 1, "enemy attack and recipient hit coexist with HP-link")
	viewer.seek_tick(17.5)
	var first := _action(viewer)
	var first_record: Dictionary = viewer.timeline.get_snapshot().actions.a0
	viewer.seek_tick(19.0)
	var second := _action(viewer)
	var second_record: Dictionary = viewer.timeline.get_snapshot().actions.a0
	_check(first.logical_action == "basic_jab" and second.logical_action == "basic_jab" and first.clip == second.clip, "recorded repeated attacks select the same existing jab clip")
	_check(first.instance_id != second.instance_id and first_record.start_seq != second_record.start_seq and second.clip_time == 0, "distinct server event identities restart repeated clip at its own phase")
	_check(second.action_start_count == first.action_start_count + 1, "new repeated attack starts exactly once")
	viewer.seek_tick(19.0)
	_check(_same_pose(second, _action(viewer)) and second.action_start_count == _action(viewer).action_start_count, "duplicate same-tick presentation does not restart action")
	viewer.seek_tick(19.5)
	_check(_bones_differ(second, _action(viewer)) and _action(viewer).clip_time > 0, "repeated attack advances real bones from its own start")
	_check(is_equal_approx(_action(viewer).clip_time, _action(viewer).requested_clip_time), "actual AnimationPlayer samples requested absolute phase")
	_check(not second_record.authoritative_timing.is_empty() and second_record.timing_basis == "server_lifecycle", "attack HUD descriptor retains authoritative lifecycle timing separately")


func _test_overlay(viewer: Node) -> void:
	viewer.seek_tick(10.5)
	var state: Dictionary = viewer.timeline.get_snapshot()
	var before := _poses(viewer)
	var resources: Dictionary = viewer.get_visual_snapshot().resources
	var rendered: Dictionary = viewer.overlay.get_snapshot()
	_check(rendered.source_count == 1 and rendered.link_count == 1 and rendered.pulse_count == 1, "real server pulse coexists with current actions and active link")
	_check(rendered.response_ids == ["source:a@10:a0", "source:a@10:c0"], "only authoritative restored HP creates response nodes; controller is not healed")
	for response_id in rendered.response_ids:
		var response: Node = viewer.overlay.get("_responses")[response_id]
		_check(response.get_node("ActualRestoration").text == ("+8 HP" if response_id.ends_with(":a0") else "+12 HP"), "actual restoration label follows server allocation " + response_id)
	for link_id in state.links:
		var link: Dictionary = state.links[link_id]
		var source: Dictionary = state.sources[link.source_id]
		var ids: Array = [source.owner_id, link.controller_id, link.recipient_id]
		var route: Array = rendered.link_endpoints[link_id]
		var owner_anchor: Vector3 = viewer.drivers[source.owner_id].get_anchor_world()
		var recipient_anchor: Vector3 = viewer.drivers[link.recipient_id].get_anchor_world()
		var lift := Vector3(0, 0.14 if owner_anchor.x > recipient_anchor.x else -0.14, 0)
		for index in range(3):
			_check(_vec(route[index]).is_equal_approx(viewer.drivers[ids[index]].get_anchor_world() + lift), "directional endpoint follows recorded body transform " + ids[index])
		var connection: Node3D = viewer.overlay.get("_links")[link_id]
		for index in range(2):
			var stem: Node3D = connection.get_child(index).get_child(0)
			_check(stem.global_position.is_equal_approx((_vec(route[index]) + _vec(route[index + 1])) * 0.5), "actual beam mesh matches anchor midpoint " + str(index))
	var aura: Node3D = viewer.overlay.get("_sources")["source:a"]
	_check(aura.global_position.is_equal_approx(viewer.drivers.a0.get_anchor_world() - Vector3(0, 1, 0)), "actual source aura follows owner")
	for enabled in [false, true]:
		viewer.set_overlay_enabled(enabled)
		_check(viewer.overlay.visible == enabled and viewer.get_visual_snapshot().overlay_toggle_pressed == enabled, "overlay toggle synchronizes visible state and checkbox " + str(enabled))
		_check_poses(viewer, before, "overlay visibility preserves identity/phase/actual pose")
		for id in before:
			_check(_action(viewer, id).action_start_count == before[id].action_start_count, "overlay toggle does not invoke action owner " + id)
	var anchors := {}
	for id in viewer.drivers:
		anchors[id] = viewer.drivers[id].get_anchor_world()
	for repeat in range(3):
		viewer.overlay.update_overlay(state, anchors)
	_check_poses(viewer, before, "repeated value-only overlay update preserves actual pose")
	_check(viewer.get_visual_snapshot().resources == resources, "overlay updates preserve authoritative absolute resources")


func _test_clock_and_seek(viewer: Node) -> void:
	viewer.seek_tick(19.25)
	viewer.set_playing(false)
	var paused: Dictionary = viewer.timeline.get_snapshot()
	var pose := _poses(viewer)
	viewer.timeline.advance(2.0)
	viewer.call("_sync")
	_check(viewer.timeline.get_snapshot() == paused, "pause freezes the shared server playback clock")
	_check_poses(viewer, pose, "pause preserves actual pose")
	viewer.set_playing(true)
	viewer.timeline.advance(0.025)
	viewer.call("_sync")
	_check(is_equal_approx(viewer.timeline.get_snapshot().position_tick, 19.5), "resume advances shared 10Hz time")
	_check(_action(viewer).clip_time > pose.a0.clip_time, "resume advances the actual clip at shared time")
	_check(viewer.set_speed(2.0), "double-speed control accepted")
	viewer.timeline.advance(0.025)
	viewer.call("_sync")
	_check(is_equal_approx(viewer.timeline.get_snapshot().position_tick, 20.0), "speed scales action and HP-link clock together")
	viewer.set_playing(false)
	viewer.set_speed(1.0)
	viewer.seek_tick(20.5)
	var expected := _poses(viewer)
	var expected_state: Dictionary = viewer.timeline.get_snapshot()
	var expected_overlay: Dictionary = viewer.overlay.get_snapshot()
	var expected_count: int = viewer.get_visual_snapshot().total_node_count
	for tick in [70.5, 2.5, 60.5, 80.5, -1.0, 20.5, 20.5]:
		viewer.seek_tick(tick)
	_check(viewer.timeline.get_snapshot() == expected_state, "forward/backward/repeated seek reconstructs exact logical state")
	_check_poses(viewer, expected, "forward/backward seek reconstructs actual rig pose")
	_check(viewer.overlay.get_snapshot() == expected_overlay and viewer.get_visual_snapshot().total_node_count == expected_count, "seek preserves exact overlay identities/geometry/node count without orphans")
	viewer.restart_viewer()
	var clean: Dictionary = viewer.timeline.get_snapshot()
	var clean_overlay: Dictionary = viewer.overlay.get_snapshot()
	_check(clean.sources.is_empty() and clean.links.is_empty() and clean.recent_pulses.is_empty() and clean_overlay.node_count == 1, "restart returns before activation and clears all effect nodes")
	viewer.seek_tick(60.5)
	viewer.restart_viewer()
	_check(viewer.timeline.get_snapshot() == clean and viewer.overlay.get_snapshot() == clean_overlay, "repeated restart has no duplicate state or orphan nodes")
	viewer.set_playing(true)
	for step in range(43):
		viewer.timeline.advance(0.05)
		viewer.call("_sync")
	viewer.set_playing(false)
	_check(is_equal_approx(viewer.timeline.get_snapshot().position_tick, 20.5), "continuous playback reaches direct-seek time")
	_check_poses(viewer, expected, "continuous playback equals direct seek actual pose")
	_check(viewer.overlay.get_snapshot() == expected_overlay, "continuous playback equals direct seek effect nodes and anchors")


func _test_checkpoint(viewer: Node) -> void:
	viewer.seek_tick(18.5)
	var checkpoint: Dictionary = viewer.timeline.create_checkpoint()
	var checkpoint_pose := _poses(viewer)
	viewer.set_playing(true)
	viewer.timeline.advance(0.125)
	viewer.call("_sync")
	viewer.set_playing(false)
	var expected := _poses(viewer)
	var expected_state: Dictionary = viewer.timeline.get_snapshot()
	var expected_overlay: Dictionary = viewer.overlay.get_snapshot()
	viewer.seek_tick(70.5)
	var restored: Dictionary = viewer.timeline.restore_checkpoint(checkpoint)
	_check(restored.ok, "presentation checkpoint restores a mid-action shared clock")
	viewer.call("_sync")
	_check_poses(viewer, checkpoint_pose, "checkpoint restores actual mid-action bone poses")
	viewer.set_playing(true)
	viewer.timeline.advance(0.125)
	viewer.call("_sync")
	viewer.set_playing(false)
	_check(viewer.timeline.get_snapshot() == expected_state, "checkpoint suffix advance matches continuous logical state")
	_check_poses(viewer, expected, "checkpoint suffix advance equals continuous actual poses")
	_check(viewer.overlay.get_snapshot() == expected_overlay, "checkpoint suffix advance reconstructs exact overlay")
	viewer.seek_tick(80.5)
	var seek_result: Dictionary = viewer.timeline.seek_from_checkpoint(checkpoint, 19.75)
	_check(seek_result.ok, "seek-from-checkpoint accepts valid suffix target")
	viewer.call("_sync")
	_check_poses(viewer, expected, "checkpoint seek equals continuous actual poses")


func _test_terminal_cleanup(viewer: Node) -> void:
	viewer.seek_tick(69.9)
	_check(viewer.overlay.get_snapshot().link_count == 1, "redirect remains visible immediately before recorded expiry")
	viewer.seek_tick(70.5)
	var state: Dictionary = viewer.timeline.get_snapshot()
	_check(state.links.is_empty() and state.sources.size() == 1 and viewer.overlay.get_snapshot().link_count == 0, "redirect expiry removes beam while source remains active")
	_check(state.actions.b0.action_type == "attack" and _action(viewer, "b0").logical_action == "basic_cross" and not _action(viewer, "b0").clip.is_empty(), "recorded attack continues while link expires")
	_check(state.last_terminal_event.transition.cancellation_reason == "link_expired", "historical termination retains exact server reason")
	viewer.seek_tick(80.5)
	state = viewer.timeline.get_snapshot()
	_check(state.sources.is_empty() and state.links.is_empty() and state.recent_pulses.is_empty(), "source termination clears logical aura/link/pulse state")
	_check(viewer.overlay.get_snapshot().node_count == 1, "source termination leaves only empty overlay owner")
	_check(state.actions.a0.action_type == "attack" and not _action(viewer).clip.is_empty(), "source termination does not suppress independent authoritative action")


func _test_read_only_resources(viewer: Node) -> void:
	viewer.seek_tick(10.5)
	var snapshot: Dictionary = viewer.timeline.get_snapshot()
	var exact: Dictionary = snapshot.actors.duplicate(true)
	var expected := {}
	for frame in _recording.frames:
		if float(frame.tick) <= 10.5:
			expected.clear()
			for actor in frame.actors:
				expected[actor.id] = actor
	_check(exact == expected, "display resources equal recorded completed-boundary actor frame")
	snapshot.actors.a0.hp = -123
	snapshot.actions.a0.instance_id = "forged-presentation"
	_check(viewer.timeline.get_snapshot().actors == exact and viewer.timeline.get_snapshot().actions.a0.instance_id != "forged-presentation", "returned snapshots cannot mutate authoritative resources or action identity")
	var container_resources := {}
	for id in viewer.combatants:
		container_resources[id] = [viewer.combatants[id].hp, viewer.combatants[id].stamina]
	viewer.set_overlay_enabled(false)
	viewer.set_overlay_enabled(true)
	for id in viewer.combatants:
		_check(container_resources[id] == [viewer.combatants[id].hp, viewer.combatants[id].stamina], "overlay never writes production combatant HP/stamina " + id)
	_check(viewer.call("_number", 12.25) == "12.25" and viewer.call("_number", 12.0) == "12", "HUD preserves fractional stamina rather than truncating to integers")
	var same_prefix_first := "battle-uuid:action:118:a0"
	var same_prefix_second := "battle-uuid:action:137:a0"
	_check(viewer.call("_instance_label", same_prefix_first) != viewer.call("_instance_label", same_prefix_second), "visible instance suffix distinguishes repeated server actions")


func _test_rejected_load(viewer: Node) -> void:
	var result: Dictionary = viewer.load_recording("res://fixtures/intentionally_missing_recording.json")
	var visual: Dictionary = viewer.get_visual_snapshot()
	_check(not result.ok and not visual.validated and visual.badge.begins_with("UNVALIDATED"), "rejected load immediately removes server provenance badge")
	_check(visual.actions.is_empty() and visual.rigs.is_empty() and visual.resources.is_empty() and visual.provenance.is_empty(), "rejected load exposes no stale action/resource/provenance state")
	_check(viewer.combatants.is_empty() and viewer.drivers.is_empty() and visual.overlay.node_count == 1, "rejected load removes all actors and ability nodes")
	_check(not viewer.set_speed(2.0), "rejected viewer cannot restart playback through speed control")
	viewer.set_playing(true)
	viewer.seek_tick(10.5)
	_check(not viewer.get_visual_snapshot().validated and viewer.combatants.is_empty(), "play/seek cannot revive rejected stale recording")
	var reloaded: Dictionary = viewer.load_recording()
	_check(reloaded.ok and viewer.get_visual_snapshot().validated and viewer.combatants.size() == 4, "explicit valid reload restores four actors after rejection")
