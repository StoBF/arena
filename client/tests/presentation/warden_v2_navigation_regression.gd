extends SceneTree
## Uses the production event applier and 3D combatant with a synthetic replay
## fixture matching the server's confirmed r2 basic-attack payload.
const Arena := preload("res://scenes/combat/arenas/Arena_Skirmish_V2.tscn")
const CID := "warden:test"

func _initialize() -> void:
	call_deferred("_run")

func _event(kind: String, tick: int, payload: Dictionary) -> Dictionary:
	return {"event_type": kind, "tick": tick, "time_ms": tick * 100.0, "actor_combatant_id": CID, "target_combatant_ids": ["hero:test"], "payload": payload.duplicate(true)}

func _run() -> void:
	var screen := Vector2i(1920, 1080) if "large" in OS.get_cmdline_user_args() else Vector2i(1366, 768)
	root.size = screen
	var label := OS.get_environment("WARDEN_CAPTURE_LABEL")
	assert(label in ["", "memory", "dual-memory", "status-test", "dual-status", "dual-status-final", "dual-stun-final", "dual-registry-gate-final"])
	var prefix := "res://../artifacts/navigation-locomotion-showcase/warden-regression-%dx%d-%s" % [screen.x, screen.y, (label + "-") if label != "" else ""]
	var arena: Node = Arena.instantiate()
	var surface := Control.new()
	surface.size = Vector2(1366, 768)
	var container := Control.new()
	root.add_child(arena)
	root.add_child(surface)
	root.add_child(container)
	# Load after autoload initialization; early preload can compile Hero3D
	# before ClientSettings exists in SceneTree --script mode.
	var applier: Variant = load("res://scripts/combat_replay/CombatEventApplier.gd").new()
	applier.configure(surface, container, null, null, arena)
	var snapshot := {"combatant_id": CID, "team_id": "boss", "display_name": "Vault Warden", "max_hp": 100, "starting_hp": 100, "starting_stamina": 90, "spawn_x_cm": 1400, "spawn_z_cm": 1000, "snapshot_diagnostics": {"actor_type": "raid_boss", "canonical_boss_code": "mvp_vault_warden", "content_revision": "mvp-vault-warden-r2", "presentation_boss_key": "raid_boss.vault_warden_v2"}}
	var initial := {"tick_rate": 10, "participants": [snapshot]}
	applier.reset_replay(initial, {"min_x": -2400, "max_x": 2400, "min_z": -1800, "max_z": 1800})
	var camera := Camera3D.new()
	arena.add_child(camera)
	camera.projection = Camera3D.PROJECTION_ORTHOGONAL
	camera.size = 8.5
	camera.position = Vector3(18, 10, 17)
	camera.look_at(Vector3(14, 0.5, 10))
	camera.current = true
	var light := DirectionalLight3D.new()
	light.rotation_degrees = Vector3(-45, -30, 0)
	light.light_energy = 1.8
	arena.add_child(light)
	await process_frame
	var actor: Variant = applier._combatants_by_id[CID]
	var view: Variant = actor.get_3d_visual()
	var boss: Variant = view._hero_visual
	assert(boss.get_presentation_status().visual_key == "raid_boss.vault_warden_v2")
	var status: Dictionary = boss.get_presentation_status()
	assert(status.preallocated_effect_mesh_count == 8 and status.preallocated_telegraph_mesh_count == 2 and status.status_label_node_count == 1)
	print("[WardenV2ReplayIntegration] resources screen=", screen, " meshes=", status.mesh_count, " materials=", status.material_count, " triangles=", status.triangle_count, " effects=", status.preallocated_effect_mesh_count, " telegraphs=", status.preallocated_telegraph_mesh_count, " status_labels=", status.status_label_node_count)
	var payload := {"target_id": "hero:test", "attack_type": "basic", "warden_action": "stone_fist", "animation_hint": "warden_punch_left", "active_tick": 14, "startup_ticks": 4, "active_ticks": 1, "recovery_ticks": 6, "recovery_until_tick": 21}
	var first := _event("BASIC_ATTACK_START", 10, payload)
	var second := _event("ATTACK_START", 10, payload)
	var impact := _event("ATTACK", 14, payload)
	applier.apply_event(first)
	applier.apply_event(second)
	assert(applier._recent_attack_actions.size() == 1)
	applier.set_replay_time(1000.0, 10)
	assert(boss._action == "warden_punch_left")
	assert(is_equal_approx(boss._duration, 1.1))
	assert(is_equal_approx(boss._impact_fraction, 4.0 / 11.0))
	applier.set_replay_time(1200.0, 12)
	var incoming := {"event_type": "DAMAGE", "tick": 12, "time_ms": 1200.0, "actor_combatant_id": "", "target_ids": [CID], "payload": {"target_id": CID, "remaining_hp": 99, "has_hit_reaction": true, "warden_modifier": {"reason": "stone_plates", "numerator": 17, "denominator": 20}}}
	applier.apply_event(incoming)
	assert(is_equal_approx(boss._plate_glint_ms, 1200.0) and boss._plate_glint.visible)
	applier.apply_event({"event_type": "HIT_REACTION", "tick": 12, "time_ms": 1200.0, "actor_combatant_id": "", "target_ids": [CID], "payload": {"target_id": CID, "reaction": "light", "animation_hint": "hit_light", "hit_stagger_ticks": 1}})
	assert(is_equal_approx(boss._reaction_start_ms, 1200.0) and boss._action == "warden_punch_left")
	applier.apply_event(_event("STOP", 12, {}))
	assert(boss._action == "warden_punch_left")
	applier.set_replay_time(1400.0, 14)
	var contact: Transform3D = boss._bones.upper_l.transform
	assert(absf(boss._bones.upper_l.rotation.x) > 1.0)
	applier.apply_event(impact)
	assert(is_equal_approx(boss._action_start_ms, 1000.0))
	assert(contact.is_equal_approx(boss._bones.upper_l.transform))
	applier.apply_event(_event("PHASE_CHANGED", 14, {"content_revision": "mvp-vault-warden-r2", "warden_phase": 1, "previous_warden_phase": 0, "threshold_pct": 60}))
	assert(boss._warden_phase == 1 and boss._cracks[0].visible)
	assert(boss._action == "warden_punch_left")
	applier.apply_event(_event("PHASE_CHANGED", 14, {"content_revision": "mvp-vault-warden-r1", "warden_phase": 2}))
	assert(boss._warden_phase == 1)
	await process_frame
	await RenderingServer.frame_post_draw
	DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path("res://../artifacts/navigation-locomotion-showcase"))
	root.get_texture().get_image().save_png(prefix + "replay-pipeline-contact.png")
	var memory_sample := {"static_bytes": Performance.get_monitor(Performance.MEMORY_STATIC), "video_bytes": Performance.get_monitor(Performance.RENDER_VIDEO_MEM_USED), "texture_bytes": Performance.get_monitor(Performance.RENDER_TEXTURE_MEM_USED)}
	print("[WardenV2ReplayIntegration] memory_sample ", JSON.stringify(memory_sample))
	var cancel_payload := {"active_tick": 14, "reason": "stagger"}
	applier.apply_event(_event("ATTACK_CANCELLED", 15, cancel_payload))
	assert(boss._action == "idle")
	# Restore in recovery from the checkpoint plus authoritative start history.
	var checkpoint := {"tick": 16, "combatant_states": [{"combatant_id": CID, "hp": 100, "max_hp": 100, "state": "active", "control_state": "none", "attack_phase": "recovery", "warden_phase": 2, "warden_exposure_start_tick": 15, "warden_exposure_end_tick": 19}]}
	applier.restore_checkpoint(initial, checkpoint, {"min_x": -2400, "max_x": 2400, "min_z": -1800, "max_z": 1800})
	applier.rebuild_attack_presentation([first, second, impact], 3, checkpoint)
	applier.set_replay_time(1600.0, 16)
	actor = applier._combatants_by_id[CID]
	view = actor.get_3d_visual()
	boss = view._hero_visual
	assert(boss._action == "warden_punch_left")
	assert(boss._warden_phase == 2 and boss._cracks[3].visible)
	assert(boss._materials[boss.CYAN].emission_energy_multiplier > 2.5)
	assert(is_equal_approx(boss._elapsed, 0.6))
	assert(is_equal_approx(view._action_lock_until_ms, 2100.0))
	var recovery_pose: Transform3D = boss._bones.upper_l.transform
	applier.set_replay_time(1400.0, 14)
	assert(contact.is_equal_approx(boss._bones.upper_l.transform))
	assert(boss._materials[boss.CYAN].emission_energy_multiplier < 2.5)
	applier.set_replay_time(1600.0, 16)
	assert(recovery_pose.is_equal_approx(boss._bones.upper_l.transform))
	assert(boss._materials[boss.CYAN].emission_energy_multiplier > 2.5)
	applier.set_replay_time(2100.0, 21)
	assert(boss._action == "idle")
	assert(boss._materials[boss.CYAN].emission_energy_multiplier < 2.5)
	var right_payload := payload.duplicate(true)
	right_payload.animation_hint = "warden_punch_right"
	right_payload.active_tick = 29
	right_payload.recovery_until_tick = 36
	applier.apply_event(_event("ATTACK_START", 25, right_payload))
	applier.set_replay_time(2700.0, 27)
	assert(boss._action == "warden_punch_right")
	assert(absf(boss._bones.upper_r.rotation.x) > 0.01)
	applier.apply_event(_event("ATTACK_CANCELLED", 27, {"active_tick": 29, "reason": "stagger"}))
	applier.set_replay_time(2900.0, 29)
	assert(boss._action == "idle")
	var slam_payload := {"target_id": "hero:test", "skill_code": "fixture-slam", "warden_action": "fault_slam", "animation_hint": "warden_slam", "active_tick": 58, "recovery_until_tick": 77, "committed_facing_deg": 45, "warden_geometry": {"shape": "circle", "radius_cm": 260.0, "angle_deg": null, "origin": [1400, 1000], "facing_deg": 45, "distance_convention": "round_to_even_center_cm"}}
	var slam_start := _event("SKILL_CAST_START", 40, slam_payload)
	var slam_commit := _event("SKILL_CAST_COMMIT", 58, slam_payload)
	applier.apply_event(slam_start)
	applier.set_replay_time(5000.0, 50)
	assert(boss._telegraph_circle.visible and not boss._telegraph_sector.visible)
	assert(absf(boss._telegraph_circle.scale.x - 2.6) < 0.0001)
	assert(boss._telegraph_circle.global_position.distance_to(Vector3(14, 0.025, 10)) < 0.0001)
	await process_frame
	await RenderingServer.frame_post_draw
	assert(root.get_texture().get_image().save_png(prefix + "replay-slam-telegraph.png") == OK)
	applier.set_replay_time(5800.0, 58)
	assert(boss._action == "warden_slam" and view.facing_deg == 45 and boss._impact_pulse.visible and not boss._telegraph_circle.visible)
	# Generic per-victim skill ATTACK rows must not swivel the committed sector.
	var victim_rows: Array = []
	for fixture: Dictionary in [{"id": "victim-a", "pos": Vector2(1800, 1000)}, {"id": "victim-b", "pos": Vector2(1400, 1400)}]:
		var victim: Variant = load("res://scripts/combat_replay/ReplayCombatant.gd").new()
		victim.combatant_id = fixture.id
		victim.position_cm = fixture.pos
		container.add_child(victim)
		applier._combatants_by_id[fixture.id] = victim
		var victim_start := {"event_type": "ATTACK_START", "tick": 58, "time_ms": 5800.0, "actor_combatant_id": CID, "target_ids": [fixture.id], "payload": {"target_id": fixture.id, "attack_type": "skill", "skill_code": "fault_slam", "warden_action": "fault_slam"}}
		var victim_attack := {"event_type": "ATTACK", "tick": 58, "time_ms": 5800.0, "actor_combatant_id": CID, "target_ids": [fixture.id], "payload": {"target_id": fixture.id, "attack_type": "skill", "skill_code": "fault_slam", "warden_action": "fault_slam"}}
		victim_rows.append(victim_start)
		victim_rows.append(victim_attack)
		applier.apply_event(victim_start)
		applier.apply_event(victim_attack)
		assert(view.facing_deg == 45 and actor.facing_deg == 45 and boss._action == "warden_slam")
	applier.apply_event(slam_commit)
	assert(boss._action == "warden_slam" and is_equal_approx(boss._action_start_ms, 4000.0))
	var core_buff := {"event_type": "BUFF_APPLIED", "tick": 58, "time_ms": 5800.0, "actor_combatant_id": CID, "target_ids": [CID], "payload": {"warden_status": "core_exposed", "start_tick": 58, "expires_at_tick": 73}}
	applier.apply_event(core_buff)
	assert(boss._materials[boss.CYAN].emission_energy_multiplier > 2.5)
	assert(boss._core_status_label.visible)
	assert(actor._active_effects_by_key.is_empty())
	var special_cp := {"tick": 65, "combatant_states": [{"combatant_id": CID, "hp": 90, "max_hp": 100, "state": "active", "control_state": "none", "attack_phase": "idle", "warden_phase": 1, "warden_exposure_start_tick": 58, "warden_exposure_end_tick": 73}]}
	applier.restore_checkpoint(initial, special_cp, {"min_x": -2400, "max_x": 2400, "min_z": -1800, "max_z": 1800})
	var special_history: Array = [slam_start, slam_commit] + victim_rows + [core_buff]
	applier.rebuild_attack_presentation(special_history, special_history.size(), special_cp)
	applier.set_replay_time(6500.0, 65)
	actor = applier._combatants_by_id[CID]
	view = actor.get_3d_visual()
	boss = view._hero_visual
	assert(boss._action == "warden_slam" and is_equal_approx(boss._elapsed, 2.5))
	assert(boss._warden_phase == 1 and boss._materials[boss.CYAN].emission_energy_multiplier > 2.5)
	assert(boss._core_status_label.visible)
	assert(not boss._impact_pulse.visible)
	applier.set_replay_time(7300.0, 73)
	assert(boss._materials[boss.CYAN].emission_energy_multiplier < 2.5)
	assert(not boss._core_status_label.visible)
	applier.set_replay_time(7700.0, 77)
	var sweep_payload := {"target_id": "hero:test", "skill_code": "fixture-sweep", "warden_action": "stone_sweep", "animation_hint": "warden_sweep", "active_tick": 90, "recovery_until_tick": 103, "committed_facing_deg": 90, "warden_geometry": {"shape": "cone", "radius_cm": 162.5, "angle_deg": 120, "origin": [1400, 1000], "facing_deg": 90, "distance_convention": "round_to_even_center_cm"}}
	applier.apply_event(_event("SKILL_CAST_START", 80, sweep_payload))
	applier.set_replay_time(8500.0, 85)
	assert(boss._action == "warden_sweep" and boss._telegraph_sector.visible)
	assert(absf(boss._telegraph_sector.scale.x - 1.625) < 0.0001)
	assert((boss._telegraph_sector.global_basis * Vector3.BACK).normalized().dot(Vector3.BACK) > 0.999)
	await process_frame
	await RenderingServer.frame_post_draw
	assert(root.get_texture().get_image().save_png(prefix + "replay-sweep-telegraph.png") == OK)
	applier.apply_event(_event("SKILL_INTERRUPTED", 85, {"skill_code": "fixture-sweep", "interrupted_by_control": "stagger"}))
	applier.set_replay_time(9000.0, 90)
	assert(boss._action == "idle" and not boss._impact_pulse.visible and not boss._telegraph_sector.visible)
	# A checkpoint in windup reconstructs the committed telegraph; a later
	# checkpoint after cancellation must not reconstruct the discarded cast.
	var windup_cp := {"tick": 50, "combatant_states": [{"combatant_id": CID, "hp": 100, "max_hp": 100, "state": "casting", "facing_deg": 45, "control_state": "none", "attack_phase": "idle", "warden_phase": 0}]}
	applier.restore_checkpoint(initial, windup_cp, {"min_x": -2400, "max_x": 2400, "min_z": -1800, "max_z": 1800})
	applier.rebuild_attack_presentation([slam_start], 1, windup_cp)
	applier.set_replay_time(5000.0, 50)
	actor = applier._combatants_by_id[CID]
	boss = actor.get_3d_visual()._hero_visual
	assert(boss._action == "warden_slam" and boss._telegraph_circle.visible)
	var interrupted_row := _event("SKILL_INTERRUPTED", 45, {"skill_code": "fixture-slam", "interrupted_by_control": "stagger"})
	var interrupted_cp := {"tick": 50, "combatant_states": [{"combatant_id": CID, "hp": 100, "max_hp": 100, "state": "active", "control_state": "none", "attack_phase": "idle", "warden_phase": 0}]}
	applier.restore_checkpoint(initial, interrupted_cp, {"min_x": -2400, "max_x": 2400, "min_z": -1800, "max_z": 1800})
	applier.rebuild_attack_presentation([slam_start, interrupted_row], 2, interrupted_cp)
	applier.set_replay_time(5000.0, 50)
	actor = applier._combatants_by_id[CID]
	boss = actor.get_3d_visual()._hero_visual
	assert(boss._action == "idle" and not boss._telegraph_circle.visible)
	# Optional server-generated in-memory raid simulation stream; this is not a
	# live or persisted raid. The snapshot below supplies only visual identity.
	var probe_path := "res://../artifacts/vault-warden-kit/partial-r2-kernel-probe.json"
	if FileAccess.file_exists(probe_path):
		var probe: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(probe_path))
		var probe_snapshot: Dictionary = snapshot.duplicate(true)
		probe_snapshot.combatant_id = "matrix-boss"
		applier.reset_replay({"tick_rate": 10, "participants": [probe_snapshot]}, {"min_x": -2400, "max_x": 2400, "min_z": -1800, "max_z": 1800})
		actor = applier._combatants_by_id["matrix-boss"]
		boss = actor.get_3d_visual()._hero_visual
		var seen := {}
		for item: Dictionary in probe.result.events:
			if str(item.get("payload", {}).get("warden_action", "")) != "stone_fist":
				continue
			var kind: String = str(item.event_type)
			if kind not in ["BASIC_ATTACK_START", "ATTACK_START", "ATTACK"]:
				continue
			applier.set_replay_time(float(item.time_ms), int(item.tick))
			applier.apply_event(item)
			if kind == "ATTACK_START":
				seen[str(item.payload.animation_hint)] = true
				assert(boss._action == str(item.payload.animation_hint))
			if kind == "ATTACK":
				assert(is_equal_approx(boss._elapsed, 0.4))
		assert(seen.has("warden_punch_left") and seen.has("warden_punch_right"))
		print("[WardenV2ReplayIntegration] PASS server-generated synthetic event stream; ", seen.keys())
	else:
		print("[WardenV2ReplayIntegration] SKIP optional server-generated probe (missing)")
	var specials_path := "res://../artifacts/vault-warden-kit/partial-r2-special-probe.json"
	if FileAccess.file_exists(specials_path):
		var special_probe: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(specials_path))
		for case_name: String in ["vault_breaker", "stone_sweep", "fault_slam", "interrupted_slam"]:
			var probe_snapshot: Dictionary = snapshot.duplicate(true)
			probe_snapshot.combatant_id = "matrix-boss"
			applier.reset_replay({"tick_rate": 10, "participants": [probe_snapshot]}, {"min_x": -2400, "max_x": 2400, "min_z": -1800, "max_z": 1800})
			actor = applier._combatants_by_id["matrix-boss"]
			view = actor.get_3d_visual()
			boss = view._hero_visual
			var expected_action: String = {"vault_breaker": "warden_uppercut", "stone_sweep": "warden_sweep", "fault_slam": "warden_slam", "interrupted_slam": "warden_slam"}[case_name]
			var starts := 0
			var commits := 0
			var interrupted := false
			var exposed := false
			for item: Dictionary in special_probe.cases[case_name].events:
				var kind: String = str(item.event_type)
				if kind not in ["SKILL_CAST_START", "SKILL_CAST_COMMIT", "SKILL_INTERRUPTED", "BUFF_APPLIED", "ATTACK_START", "ATTACK"]:
					continue
				applier.set_replay_time(float(item.time_ms), int(item.tick))
				applier.apply_event(item)
				if kind == "SKILL_CAST_START":
					starts += 1
					assert(boss._action == expected_action)
					if case_name in ["fault_slam", "interrupted_slam"]:
						assert(boss._telegraph_circle.visible)
					if case_name == "stone_sweep":
						assert(boss._telegraph_sector.visible)
				elif kind == "SKILL_CAST_COMMIT":
					commits += 1
					assert(boss._action == expected_action and not boss._telegraph_circle.visible and not boss._telegraph_sector.visible)
				elif kind == "SKILL_INTERRUPTED":
					interrupted = true
					assert(boss._action != expected_action and not boss._telegraph_circle.visible)
				elif kind == "BUFF_APPLIED" and item.payload.get("warden_status") == "core_exposed":
					exposed = true
					assert(boss._materials[boss.CYAN].emission_energy_multiplier > 2.5)
			assert(starts == 1 and (interrupted if case_name == "interrupted_slam" else commits == 1))
			if case_name in ["stone_sweep", "fault_slam"]:
				assert(exposed)
		print("[WardenV2ReplayIntegration] PASS server-generated special cases: breaker, sweep, slam, interrupted slam")
	else:
		print("[WardenV2ReplayIntegration] SKIP optional server-generated special probe (missing)")
	print("[WardenV2ReplayIntegration] PASS start/dedup/contact/lock/cancel/checkpoint/seek/recovery")
	arena.free()
	surface.free()
	container.free()
	await process_frame
	quit(0)
