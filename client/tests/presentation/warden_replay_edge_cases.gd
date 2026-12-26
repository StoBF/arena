extends SceneTree
## Synthetic typed events, exercised through the real ReplayController,
## checkpoint restore, CombatEventApplier and the 3D actor.
const ARENA := preload("res://scenes/combat/arenas/Arena_Skirmish_V2.tscn")
const BOSS := "edge-boss"
const HERO := "edge-hero"

func _initialize() -> void:
	call_deferred("_run")

func _event(kind: String, tick: int, actor: String, targets: Array, payload: Dictionary) -> Dictionary:
	return {"event_type": kind, "tick": tick, "time_ms": tick * 100.0, "actor_combatant_id": actor, "target_ids": targets, "payload": payload}

func _boss(controller: Node) -> Variant:
	return controller._applier._combatants_by_id[BOSS].get_3d_visual()._hero_visual

func _run() -> void:
	var arena: Node = ARENA.instantiate()
	var surface := Control.new()
	surface.size = Vector2(1366, 768)
	var container := Control.new()
	root.add_child(arena)
	root.add_child(surface)
	root.add_child(container)
	var controller: Variant = load("res://scripts/combat_replay/CombatReplayController.gd").new()
	root.add_child(controller)
	controller.setup(surface, container, null, null, arena)
	var boss_snapshot := {"combatant_id": BOSS, "team_id": "b", "display_name": "Warden", "max_hp": 100, "starting_hp": 100, "spawn_x_cm": 1400, "spawn_z_cm": 1000, "snapshot_diagnostics": {"actor_type": "raid_boss", "canonical_boss_code": "mvp_vault_warden", "content_revision": "mvp-vault-warden-r2", "presentation_boss_key": "raid_boss.vault_warden_v2"}}
	# Lightweight raid placeholder stands in for the victim in this synthetic test.
	var hero_snapshot := {"combatant_id": HERO, "team_id": "a", "display_name": "Target", "max_hp": 100, "starting_hp": 100, "spawn_x_cm": 1200, "spawn_z_cm": 1000, "snapshot_diagnostics": {"actor_type": "raid_boss", "canonical_boss_code": "synthetic-test-target", "presentation_boss_key": "unknown"}}
	var initial := {"tick_rate": 10, "participants": [boss_snapshot, hero_snapshot]}
	var bounds := {"min_x": -2400, "max_x": 2400, "min_z": -1800, "max_z": 1800}
	var slam := {"target_id": HERO, "skill_code": "fault_slam", "warden_action": "fault_slam", "animation_hint": "warden_slam", "active_tick": 28, "recovery_until_tick": 48, "committed_facing_deg": 45, "warden_geometry": {"shape": "circle", "radius_cm": 260.0, "angle_deg": null, "origin": [1400, 1000], "facing_deg": 45, "distance_convention": "round_to_even_center_cm"}}
	var events := [
		_event("SKILL_CAST_START", 10, BOSS, [HERO], slam),
		_event("PHASE_CHANGED", 15, BOSS, [BOSS], {"content_revision": "mvp-vault-warden-r2", "warden_phase": 1, "previous_warden_phase": 0, "threshold_pct": 60}),
		_event("PHASE_CHANGED", 15, BOSS, [BOSS], {"content_revision": "mvp-vault-warden-r2", "warden_phase": 2, "previous_warden_phase": 1, "threshold_pct": 30}),
		_event("SKILL_CAST_COMMIT", 28, BOSS, [HERO], slam),
		_event("DAMAGE", 28, BOSS, [HERO], {"target_id": HERO, "remaining_hp": 90, "amount": 10, "has_hit_reaction": true}),
		_event("BUFF_APPLIED", 28, BOSS, [BOSS], {"warden_status": "core_exposed", "start_tick": 28, "expires_at_tick": 43}),
		_event("CONTROL_APPLIED", 30, HERO, [BOSS], {"target_id": BOSS, "effect_instance_id": "stun-1", "effect_type": "stun", "control_state": "stun", "expires_at_tick": 34}),
		_event("CONTROL_EXPIRED", 34, HERO, [BOSS], {"target_id": BOSS, "effect_instance_id": "stun-1"}),
		_event("DEATH", 35, BOSS, [], {}),
		_event("BATTLE_ENDED", 40, "", [], {})]
	var in_cast := {"tick": 20, "seq_after": 3, "arena_state": {}, "combatant_states": [{"combatant_id": BOSS, "hp": 100, "max_hp": 100, "state": "casting", "facing_deg": 45, "control_state": "none", "attack_phase": "idle", "warden_phase": 2}, {"combatant_id": HERO, "hp": 100, "max_hp": 100, "state": "active", "control_state": "none"}]}
	var after_hit := {"tick": 30, "seq_after": 6, "arena_state": {}, "combatant_states": [{"combatant_id": BOSS, "hp": 100, "max_hp": 100, "state": "active", "facing_deg": 45, "control_state": "none", "attack_phase": "idle", "warden_phase": 2, "warden_exposure_start_tick": 28, "warden_exposure_end_tick": 43}, {"combatant_id": HERO, "hp": 90, "max_hp": 100, "state": "active", "control_state": "none"}]}
	var package := {"ok": true, "manifest": {"tick_rate": 10}, "initial_state": initial, "world_bounds_cm": bounds, "events": events, "checkpoints": [in_cast, after_hit], "summary": {"total_ticks": 40}}
	controller.load_replay_package(package)
	controller.seek_to_event_index(2)
	var boss: Variant = _boss(controller)
	assert(boss._warden_phase == 2 and boss._action == "warden_slam" and boss._telegraph_circle.visible)
	# Loading/restoring at an in-flight checkpoint reconstructs pose + telegraph.
	controller._restore_to_applied_count(3)
	controller._sync_visual_time()
	boss = _boss(controller)
	assert(is_equal_approx(boss._elapsed, 1.0) and boss._warden_phase == 2 and boss._telegraph_circle.visible)
	controller.seek_to_event_index(5)
	boss = _boss(controller)
	assert(controller._applier._combatants_by_id[HERO].hp == 90)
	assert(boss._action == "warden_slam" and boss._core_status_label.visible and not boss._telegraph_circle.visible)
	# A later authoritative control does not undo the already-applied hit.
	controller.seek_to_event_index(6)
	controller._applier.set_replay_time(3200.0, 32)
	boss = _boss(controller)
	assert(controller._applier._combatants_by_id[HERO].hp == 90 and boss._action == "stun")
	assert(boss._bones.torso.rotation.x < -0.10)
	assert(boss._core_status_label.visible)
	controller.seek_to_event_index(7)
	assert(_boss(controller)._action == "idle")
	controller.seek_to_event_index(8)
	boss = _boss(controller)
	assert(boss._action == "death" and not boss._core_status_label.visible and not boss._telegraph_circle.visible and not boss._impact_pulse.visible)
	# Backward seek selects the post-impact checkpoint and restores existing damage.
	controller.seek_to_event_index(5)
	boss = _boss(controller)
	assert(controller._applier._combatants_by_id[HERO].hp == 90)
	assert(boss._action == "warden_slam" and boss._core_status_label.visible and boss._warden_phase == 2)
	controller.reset_replay()
	boss = _boss(controller)
	assert(boss._action == "idle" and boss._warden_phase == 0 and not boss._core_status_label.visible and not boss._telegraph_circle.visible)
	assert(controller._applier._combatants_by_id[HERO].hp == 100)
	# Separate before-impact interruption: no pulse, exposure or damage appears.
	var early_events := [events[0], _event("SKILL_INTERRUPTED", 15, BOSS, [HERO], {"skill_code": "fault_slam", "interrupted_by_control": "stun"}), _event("BATTLE_ENDED", 30, "", [], {})]
	controller.load_replay_package({"ok": true, "manifest": {"tick_rate": 10}, "initial_state": initial, "world_bounds_cm": bounds, "events": early_events, "checkpoints": [], "summary": {"total_ticks": 30}})
	controller.seek_to_event_index(1)
	controller._applier.set_replay_time(2800.0, 28)
	boss = _boss(controller)
	assert(boss._action == "stun" and not boss._telegraph_circle.visible and not boss._impact_pulse.visible and not boss._core_status_label.visible)
	assert(controller._applier._combatants_by_id[HERO].hp == 100)
	controller.seek_to_event_index(0)
	boss = _boss(controller)
	assert(boss._action == "warden_slam" and boss._telegraph_circle.visible)
	controller.reset_replay()
	assert(_boss(controller)._action == "idle" and not _boss(controller)._telegraph_circle.visible)
	print("[WardenReplayEdges] PASS controller mid-cast checkpoint, double phase, before-impact interruption, post-impact control/damage, death, seek and restart")
	controller.free()
	arena.free()
	surface.free()
	container.free()
	await process_frame
	quit(0)
