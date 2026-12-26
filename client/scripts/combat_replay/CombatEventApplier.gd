extends RefCounted

signal combatant_selected(combatant_id: String)
signal debug_message(message: String)

const ReplayCombatantScript := preload("res://scripts/combat_replay/ReplayCombatant.gd")
const ReplayCombatant3DScript := preload("res://scripts/combat_replay/ReplayCombatant3D.gd")
const _DEFERRED_EVENT_TYPES := {
	"BATTLE_PREPARED": true,
	"PHASE_CHANGED": true,
	"STOP": true,
	"CHECKPOINT_WRITTEN": true,
	"SKILL_FAILED": true,
	"EFFECTIVE_COMBAT_STATS": true,
}

var _arena_surface: Control
var _combatant_container: Control
var _projectile_layer: Control
var _aoe_layer: Control
var _arena_3d: Node
var _combatant_root_3d: Node3D
var _world_bounds_cm: Dictionary = {}
var _participants_by_id: Dictionary = {}
var _combatants_by_id: Dictionary = {}
var _selected_combatant_id: String = ""
var _current_tick: int = 0
var _current_time_ms: float = 0.0
var _tick_rate: int = 1
var _tick_duration_ms: float = 1000.0
var _battle_state: Dictionary = _new_battle_state()


func configure(
	arena_surface: Control,
	combatant_container: Control,
	projectile_layer: Control = null,
	aoe_layer: Control = null,
	arena_3d: Node = null,
) -> void:
	_arena_surface = arena_surface
	_combatant_container = combatant_container
	_projectile_layer = projectile_layer
	_aoe_layer = aoe_layer
	_arena_3d = arena_3d
	if _arena_3d != null and _arena_3d.has_method("get_combatant_root"):
		_combatant_root_3d = _arena_3d.call("get_combatant_root") as Node3D
	_configure_layer(_projectile_layer)
	_configure_layer(_aoe_layer)


func reset_replay(initial_state: Dictionary, world_bounds_cm: Dictionary) -> void:
	_world_bounds_cm = world_bounds_cm.duplicate(true)
	_clear_combatant_nodes()
	_participants_by_id.clear()
	_combatants_by_id.clear()
	_selected_combatant_id = ""
	_current_tick = 0
	_current_time_ms = 0.0
	_tick_rate = max(1, int(initial_state.get("tick_rate", 1)))
	_tick_duration_ms = 1000.0 / float(_tick_rate)
	_battle_state = _new_battle_state()

	if _arena_3d != null:
		if _arena_3d.has_method("set_world_bounds"):
			_arena_3d.call("set_world_bounds", _world_bounds_cm)
		if _arena_3d.has_method("reset_dynamic_nodes"):
			_arena_3d.call("reset_dynamic_nodes")
		if _arena_3d.has_method("get_combatant_root"):
			_combatant_root_3d = _arena_3d.call("get_combatant_root") as Node3D

	_reset_layers()

	var participants: Array = initial_state.get("participants", [])
	for participant: Dictionary in participants:
		var combatant_id: String = str(participant.get("combatant_id", ""))
		if combatant_id == "":
			_emit_debug("[CombatReplay] Initial snapshot participant missing combatant_id; skipped.")
			continue
		if _combatants_by_id.has(combatant_id):
			_emit_debug("[CombatReplay] Duplicate initial snapshot combatant_id=%s ignored." % combatant_id)
			continue
		var participant_snapshot: Dictionary = _participant_with_spawn_fallback(participant)
		_participants_by_id[combatant_id] = participant_snapshot.duplicate(true)
		var combatant: ReplayCombatantScript = _create_combatant_node(combatant_id)
		combatant.configure_from_snapshot(participant_snapshot)
		combatant.set_current_action("ready")
		combatant.set_debug_tick(_current_tick)

	if not participants.is_empty():
		var first_participant: Dictionary = participants[0]
		select_combatant(str(first_participant.get("combatant_id", "")))

	refresh_layouts()
	_emit_debug("[CombatReplay] Replay reset combatant_count=%d." % _combatants_by_id.size())


func restore_checkpoint(
	initial_state: Dictionary,
	checkpoint: Dictionary,
	world_bounds_cm: Dictionary,
) -> void:
	reset_replay(initial_state, world_bounds_cm)
	_current_tick = int(checkpoint.get("tick", 0))
	_current_time_ms = float(_current_tick) * _tick_duration_ms
	var checkpoint_arena_state: Dictionary = checkpoint.get("arena_state", {})
	_battle_state["phase"] = str(checkpoint_arena_state.get("phase", "RESTORED"))

	var combatant_states: Array = checkpoint.get("combatant_states", [])
	for combatant_state: Dictionary in combatant_states:
		var combatant_id: String = str(combatant_state.get("combatant_id", ""))
		if combatant_id == "":
			continue
		var combatant: ReplayCombatantScript = _ensure_combatant(combatant_id, combatant_state)
		if combatant == null:
			continue
		combatant.apply_runtime_state(_state_with_max_hp(combatant_state, combatant))
		combatant.set_current_action("checkpoint@%d" % int(checkpoint.get("tick", 0)))
		combatant.set_debug_tick(_current_tick)
		if combatant.is_dead:
			combatant.mark_death()

	var arena_state: Dictionary = checkpoint_arena_state
	if not arena_state.is_empty():
		_battle_state["winner_team"] = str(arena_state.get("winner_team", ""))
		_battle_state["end_reason"] = str(arena_state.get("end_reason", ""))
		_battle_state["ended"] = str(arena_state.get("phase", "")) == "ENDED"
	refresh_layouts()


func apply_event(event: Dictionary) -> void:
	var event_type: String = str(event.get("event_type", "")).to_upper()
	_current_tick = max(_current_tick, int(event.get("tick", _current_tick)))
	_current_time_ms = max(_current_time_ms, float(event.get("time_ms", _current_time_ms)))
	_battle_state["last_event_type"] = event_type
	_battle_state["phase"] = str(event.get("phase", _battle_state.get("phase", "ENGAGEMENT")))
	_set_layer_time()

	match event_type:
		"BATTLE_STARTED":
			_apply_battle_started(event)
		"SPAWN":
			_apply_spawn(event)
		"MOVE":
			_apply_move(event)
		"ATTACK_START", "BASIC_ATTACK_START":
			_apply_attack_start(event)
		"ATTACK":
			_apply_attack(event)
		"DAMAGE":
			_apply_damage(event)
		"HAZARD_DAMAGE":
			_apply_hazard_damage(event)
		"MISS":
			_apply_miss(event)
		"DODGE":
			_apply_dodge(event)
		"HEAL":
			_apply_heal(event)
		"SKILL_CAST_START":
			_apply_skill_cast_start(event)
		"SKILL_CAST_COMMIT":
			_apply_skill_cast_commit(event)
		"SKILL_CAST_END":
			_apply_skill_cast_end(event)
		"SKILL_INTERRUPTED":
			_apply_skill_interrupted(event)
		"PROJECTILE_SPAWNED":
			_apply_projectile_spawned(event)
		"PROJECTILE_IMPACT":
			_apply_projectile_impact(event)
		"TARGET_LOCKED":
			_apply_target_locked(event)
		"TARGET_SPOTTED":
			_apply_target_spotted(event)
		"TARGET_LOST":
			_apply_target_lost(event)
		"TERRAIN_ENTERED", "TERRAIN_EXITED":
			_apply_terrain_zone_event(event)
		"STAMINA_SPENT":
			_apply_stamina_spent(event)
		"STAMINA_RESTORED":
			_apply_stamina_restored(event)
		"COOLDOWN_STARTED":
			_apply_cooldown_started(event)
		"COOLDOWN_READY":
			_apply_cooldown_ready(event)
		"BUFF_APPLIED", "BUFF_REFRESHED":
			_apply_effect_upsert(event, "buff")
		"BUFF_EXPIRED":
			_apply_effect_expired(event, "buff")
		"DEBUFF_APPLIED", "DEBUFF_REFRESHED":
			_apply_effect_upsert(event, "debuff")
		"DEBUFF_EXPIRED":
			_apply_effect_expired(event, "debuff")
		"CONTROL_APPLIED", "CONTROL_REFRESHED":
			_apply_effect_upsert(event, "control")
		"CONTROL_EXPIRED":
			_apply_effect_expired(event, "control")
		"DEATH":
			_apply_death(event)
		"KILL":
			_apply_kill(event)
		"BATTLE_ENDED":
			_apply_battle_ended(event)
		_:
			if _DEFERRED_EVENT_TYPES.has(event_type):
				_emit_debug("[CombatReplay] Deferred visualization for %s." % event_type)
			else:
				var message: String = "[CombatReplay] Unsupported event type %s payload=%s" % [
					event_type,
					JSON.stringify(event.get("payload", {})),
				]
				push_error(message)
				_emit_debug(message)

	_maybe_visualize_aoe(event)
	refresh_layouts()


func refresh_layouts() -> void:
	if _arena_surface == null:
		return
	for combatant_id in _combatants_by_id.keys():
		var combatant: ReplayCombatantScript = _combatants_by_id[combatant_id] as ReplayCombatantScript
		combatant.set_debug_tick(_current_tick)
		combatant.set_view_position(_to_view_position(combatant.get_render_position_cm(_current_time_ms)))
		combatant.set_3d_replay_time(_current_time_ms)

	if _projectile_layer != null:
		if _projectile_layer.has_method("refresh_layouts"):
			_projectile_layer.call("refresh_layouts")
		if _projectile_layer.has_method("set_replay_time"):
			_projectile_layer.call("set_replay_time", _current_time_ms)

	if _aoe_layer != null:
		if _aoe_layer.has_method("refresh_layouts"):
			_aoe_layer.call("refresh_layouts")
		if _aoe_layer.has_method("set_replay_time"):
			_aoe_layer.call("set_replay_time", _current_time_ms)

	_refresh_target_markers()


func set_replay_time(current_time_ms: float, current_tick: int) -> void:
	_current_time_ms = max(0.0, current_time_ms)
	_current_tick = max(0, current_tick)
	refresh_layouts()


func select_combatant(combatant_id: String) -> void:
	_selected_combatant_id = combatant_id.strip_edges()
	for id in _combatants_by_id.keys():
		var combatant: ReplayCombatantScript = _combatants_by_id[id] as ReplayCombatantScript
		combatant.set_selected(id == _selected_combatant_id)
	_refresh_target_markers()


func get_selected_combatant_snapshot() -> Dictionary:
	if _selected_combatant_id == "" or not _combatants_by_id.has(_selected_combatant_id):
		return {}
	var combatant: ReplayCombatantScript = _combatants_by_id[_selected_combatant_id] as ReplayCombatantScript
	combatant.set_debug_tick(_current_tick)
	return combatant.get_debug_snapshot()


func get_battle_state_snapshot() -> Dictionary:
	return _battle_state.duplicate(true)


func _apply_battle_started(event: Dictionary) -> void:
	var payload: Dictionary = event.get("payload", {})
	if payload.has("tick_rate"):
		_tick_rate = max(1, int(payload.get("tick_rate", _tick_rate)))
		_tick_duration_ms = 1000.0 / float(_tick_rate)
		if _projectile_layer != null and _projectile_layer.has_method("set_tick_rate"):
			_projectile_layer.call("set_tick_rate", _tick_rate)
	_battle_state["started"] = true
	_battle_state["phase"] = str(event.get("phase", "OPENING"))
	_emit_debug("[CombatReplay] Battle started.")


func _apply_spawn(event: Dictionary) -> void:
	var payload: Dictionary = event.get("payload", {})
	var combatant_id: String = str(event.get("actor_combatant_id", payload.get("combatant_id", ""))).strip_edges()
	if combatant_id == "":
		_emit_debug("[CombatReplay] SPAWN missing combatant_id; skipped payload=%s" % JSON.stringify(payload))
		return
	var fallback_data: Dictionary = {
		"combatant_id": combatant_id,
		"hero_id": int(payload.get("hero_id", 0)),
		"team_id": str(payload.get("team_id", "?")),
		"max_hp": max(1, int(payload.get("max_hp", 1))),
		"starting_hp": int(payload.get("hp", payload.get("max_hp", 1))),
		"spawn_x_cm": int(event.get("position_x_cm", 0)),
		"spawn_z_cm": int(event.get("position_z_cm", 0)),
		"spawn_facing_deg": int(event.get("facing_deg", 0)),
	}
	var existed: bool = _combatants_by_id.has(combatant_id)
	var combatant: ReplayCombatantScript = _ensure_combatant(combatant_id, fallback_data)
	if combatant == null:
		return
	if existed:
		_emit_debug("[CombatReplay] SPAWN updated existing combatant_id=%s." % combatant_id)
	combatant.set_max_hp(max(1, int(payload.get("max_hp", combatant.max_hp))))
	combatant.set_hp(int(payload.get("hp", combatant.hp)))
	combatant.stamina = int(payload.get("stamina", combatant.stamina))
	var spawn_position: Vector2 = Vector2(
		float(int(event.get("position_x_cm", combatant.position_cm.x))),
		float(int(event.get("position_z_cm", combatant.position_cm.y))),
	)
	combatant.snap_to_world_position(spawn_position)
	combatant.set_facing(int(event.get("facing_deg", combatant.facing_deg)))
	combatant.set_runtime_state("active")
	combatant.set_current_action("spawn")
	combatant.play_replay_action("idle")


func _apply_move(event: Dictionary) -> void:
	var payload: Dictionary = _event_payload(event)
	var combatant: ReplayCombatantScript = _ensure_combatant(str(event.get("actor_combatant_id", "")))
	if combatant == null:
		return
	var from_position: Vector2 = _world_point(payload.get("from", {}), combatant.position_cm)
	var to_position: Vector2 = _world_point(
		payload.get("to", {}),
		Vector2(
			float(int(event.get("position_x_cm", combatant.position_cm.x))),
			float(int(event.get("position_z_cm", combatant.position_cm.y))),
		)
	)
	var event_time_ms: float = _event_time_ms(event)
	var duration_ms: float = _event_duration_ms(event, _tick_duration_ms)
	combatant.snap_to_world_position(from_position)
	combatant.move_to_world_position(to_position, event_time_ms, duration_ms)
	combatant.set_facing(int(event.get("facing_deg", combatant.facing_deg)))
	combatant.set_runtime_state("moving")
	var target_id: String = _primary_target_id(event)
	var movement_reason: String = str(payload.get("movement_reason", payload.get("movement_state", "engage")))
	var movement_intent: String = str(payload.get("movement_intent", movement_reason))
	var intent_reason: String = str(payload.get("intent_reason", movement_reason))
	var path_debug: Dictionary = {}
	if payload.has("path_id"):
		var raw_path_waypoints: Variant = payload.get("path_waypoints", [])
		var path_waypoint_count: int = raw_path_waypoints.size() if raw_path_waypoints is Array else 0
		path_debug = {
			"path_id": str(payload.get("path_id", "")),
			"path_next_waypoint_index": int(payload.get("path_next_waypoint_index", -1)),
			"path_fallback_used": bool(payload.get("path_fallback_used", false)),
			"path_waypoint_count": path_waypoint_count,
		}
	combatant.set_current_target_id(target_id)
	combatant.set_last_movement_debug(movement_intent, intent_reason, path_debug)
	_battle_state["last_movement_debug"] = {
		"combatant_id": combatant.combatant_id,
		"movement_intent": movement_intent,
		"intent_reason": intent_reason,
		"movement_reason": movement_reason,
		"target_id": target_id,
		"path_debug": path_debug,
	}
	combatant.set_current_action("%s:%s -> %s" % [movement_intent, intent_reason, target_id if target_id != "" else "?"])
	_play_event_action(combatant, event, "run")


func _apply_attack_start(event: Dictionary) -> void:
	var payload: Dictionary = _event_payload(event)
	var attacker: ReplayCombatantScript = _ensure_combatant(str(event.get("actor_combatant_id", "")))
	if attacker == null:
		return
	var target_id: String = _primary_target_id(event)
	_face_target_if_known(attacker, target_id)
	_play_event_action(attacker, event, "basic_attack")
	attacker.pulse_attack()
	attacker.set_runtime_state("active")
	attacker.set_current_target_id(target_id)
	attacker.set_current_action("start %s -> %s" % [
		str(payload.get("attack_type", "attack")),
		target_id if target_id != "" else "?",
	])
	_apply_optional_position(event, attacker)


func _apply_attack(event: Dictionary) -> void:
	var payload: Dictionary = _event_payload(event)
	var attacker: ReplayCombatantScript = _ensure_combatant(str(event.get("actor_combatant_id", "")))
	if attacker == null:
		return
	var target_id: String = _primary_target_id(event)
	_face_target_if_known(attacker, target_id)
	attacker.set_runtime_state("active")
	attacker.set_current_target_id(target_id)
	attacker.set_current_action("%s -> %s" % [
		str(payload.get("attack_type", "attack")),
		target_id if target_id != "" else "?",
	])
	_apply_optional_position(event, attacker)


func _apply_damage(event: Dictionary) -> void:
	var payload: Dictionary = _event_payload(event)
	var target: ReplayCombatantScript = _resolve_target(event)
	if target == null:
		_emit_debug("[CombatReplay] DAMAGE event missing target_id.")
		return

	var remaining_hp: Variant = payload.get("remaining_hp", payload.get("resulting_hp", null))
	if remaining_hp == null:
		var amount: int = int(payload.get("amount", 0))
		target.set_hp(target.hp - amount)
	else:
		target.set_hp(int(remaining_hp))
	target.flash_damage()
	if str(payload.get("hit_location", "")).to_lower() == "head":
		target.play_timed_replay_action("hit_head", _event_timing(event))
	else:
		_play_event_action(target, event, "hit_react")
	_apply_optional_position(event, target)
	target.set_facing(int(event.get("facing_deg", target.facing_deg)))
	var crit_text: String = " crit" if bool(payload.get("is_crit", payload.get("is_critical", false))) else ""
	target.set_current_action("damage %s%s" % [str(payload.get("amount", "?")), crit_text])
	target.set_runtime_state("dead" if target.hp <= 0 else "active")
	if target.hp <= 0:
		target.mark_death()

	var actor_id: String = str(event.get("actor_combatant_id", ""))
	if actor_id != "" and actor_id != target.combatant_id:
		var attacker: ReplayCombatantScript = _ensure_combatant(actor_id)
		if attacker == null:
			return
		_face_target_if_known(attacker, target.combatant_id)
		attacker.set_current_target_id(target.combatant_id)
		attacker.set_current_action("hit %s" % target.combatant_id)


func _apply_hazard_damage(event: Dictionary) -> void:
	var payload: Dictionary = _event_payload(event)
	var combatant: ReplayCombatantScript = _ensure_combatant(str(event.get("actor_combatant_id", "")))
	if combatant == null:
		return
	var remaining_hp: Variant = payload.get("remaining_hp", null)
	if remaining_hp != null:
		combatant.set_hp(int(remaining_hp))
	elif int(payload.get("amount", 0)) > 0:
		combatant.set_hp(combatant.hp - int(payload.get("amount", 0)))
	if int(payload.get("amount", 0)) > 0:
		combatant.flash_damage()
		_play_event_action(combatant, event, "hit_react")
	_apply_optional_position(event, combatant)
	combatant.set_runtime_state("dead" if combatant.hp <= 0 else "active")
	combatant.set_current_action("hazard %s:%s -%s" % [
		str(payload.get("hazard_type", "hazard")),
		str(payload.get("zone_id", "?")),
		str(payload.get("amount", 0)),
	])
	if combatant.hp <= 0:
		combatant.mark_death()
	_battle_state["last_terrain_event"] = {
		"event_type": "HAZARD_DAMAGE",
		"tick": int(event.get("tick", 0)),
		"actor_combatant_id": combatant.combatant_id,
		"zone_id": str(payload.get("zone_id", "")),
		"hazard_type": str(payload.get("hazard_type", "")),
		"amount": int(payload.get("amount", 0)),
		"remaining_hp": int(combatant.hp),
	}


func _apply_miss(event: Dictionary) -> void:
	var payload: Dictionary = _event_payload(event)
	var attacker: ReplayCombatantScript = _ensure_combatant(str(event.get("actor_combatant_id", "")))
	if attacker == null:
		return
	var target_id: String = _primary_target_id(event)
	_face_target_if_known(attacker, target_id)
	attacker.set_current_target_id(target_id)
	attacker.set_current_action("miss -> %s" % (target_id if target_id != "" else "?"))
	attacker.set_runtime_state("active")
	_play_event_action(attacker, event, "idle")
	if target_id != "" and _combatants_by_id.has(target_id):
		var target: ReplayCombatantScript = _combatants_by_id[target_id] as ReplayCombatantScript
		target.set_current_action("missed by %s" % attacker.combatant_id)
		target.set_runtime_state("active")
	_battle_state["last_event_payload"] = payload.duplicate(true)


func _apply_dodge(event: Dictionary) -> void:
	var payload: Dictionary = _event_payload(event)
	var attacker: ReplayCombatantScript = _ensure_combatant(str(event.get("actor_combatant_id", "")))
	if attacker == null:
		return
	var target: ReplayCombatantScript = _resolve_target(event)
	var target_id: String = _primary_target_id(event)
	_face_target_if_known(attacker, target_id)
	attacker.set_current_target_id(target_id)
	attacker.set_current_action("dodged by %s" % (target_id if target_id != "" else "?"))
	if target != null:
		target.set_current_action("dodge")
		target.set_runtime_state("active")
		_play_event_action(target, event, "idle")
	_battle_state["last_event_payload"] = payload.duplicate(true)


func _apply_heal(event: Dictionary) -> void:
	var payload: Dictionary = event.get("payload", {})
	var target: ReplayCombatantScript = _resolve_target(event)
	if target == null:
		_emit_debug("[CombatReplay] HEAL event missing target_id.")
		return

	var resulting_hp: Variant = payload.get("resulting_hp", payload.get("remaining_hp", null))
	if resulting_hp == null:
		var amount: int = int(payload.get("amount", 0))
		target.set_hp(target.hp + amount)
	else:
		target.set_hp(int(resulting_hp))
	target.flash_heal()
	_apply_optional_position(event, target)
	target.set_current_action("heal %s" % str(payload.get("amount", "?")))
	target.set_runtime_state("active")

	var actor_id: String = str(event.get("actor_combatant_id", ""))
	if actor_id != "":
		var healer: ReplayCombatantScript = _ensure_combatant(actor_id)
		if healer == null:
			return
		var skill_code: String = str(payload.get("skill_code", payload.get("source_skill_code", "heal")))
		healer.set_current_target_id(target.combatant_id)
		healer.set_current_action("%s -> %s" % [skill_code, target.combatant_id])


func _apply_skill_cast_start(event: Dictionary) -> void:
	var payload: Dictionary = _event_payload(event)
	var caster: ReplayCombatantScript = _ensure_combatant(str(event.get("actor_combatant_id", "")))
	if caster == null:
		return
	var target_id: String = _primary_target_id(event)
	caster.set_runtime_state("casting")
	caster.set_current_target_id(target_id)
	_face_target_if_known(caster, target_id)
	_play_event_action(caster, event, "cast")
	caster.set_current_action("cast %s" % str(payload.get("skill_code", payload.get("source_skill_code", "skill"))))
	_apply_optional_position(event, caster)


func _apply_skill_cast_commit(event: Dictionary) -> void:
	var payload: Dictionary = _event_payload(event)
	var caster: ReplayCombatantScript = _ensure_combatant(str(event.get("actor_combatant_id", "")))
	if caster == null:
		return
	var target_id: String = _primary_target_id(event)
	caster.set_runtime_state("casting")
	caster.set_current_target_id(target_id)
	_face_target_if_known(caster, target_id)
	_play_event_action(caster, event, "cast_release")
	caster.pulse_attack()
	caster.set_current_action("commit %s" % str(payload.get("skill_code", payload.get("source_skill_code", "skill"))))
	_apply_optional_position(event, caster)


func _apply_skill_cast_end(event: Dictionary) -> void:
	var payload: Dictionary = event.get("payload", {})
	var caster: ReplayCombatantScript = _ensure_combatant(str(event.get("actor_combatant_id", "")))
	if caster == null:
		return
	caster.set_runtime_state("active")
	caster.set_current_target_id(_primary_target_id(event))
	caster.set_current_action("end %s" % str(payload.get("skill_code", payload.get("source_skill_code", "skill"))))
	caster.play_replay_action("idle")


func _apply_skill_interrupted(event: Dictionary) -> void:
	var payload: Dictionary = event.get("payload", {})
	var caster: ReplayCombatantScript = _ensure_combatant(str(event.get("actor_combatant_id", "")))
	if caster == null:
		return
	caster.set_runtime_state("controlled")
	caster.set_current_action("interrupt %s" % str(payload.get("interrupted_by_control", payload.get("reason", "interrupt"))))
	if payload.has("interrupted_by_control"):
		caster.set_current_control_state(str(payload.get("interrupted_by_control", "none")))
	caster.flash_effect("control")
	if caster.current_control_state == "stun":
		caster.play_replay_action("stun_idle")


func _apply_projectile_spawned(event: Dictionary) -> void:
	var payload: Dictionary = _event_payload(event)
	var attacker: ReplayCombatantScript = _ensure_combatant(str(payload.get("source_combatant_id", event.get("actor_combatant_id", ""))))
	if attacker == null:
		return
	var target_id: String = str(payload.get("target_id", _primary_target_id(event)))
	attacker.set_current_target_id(target_id)
	_face_target_if_known(attacker, target_id)
	attacker.set_current_action("projectile %s -> %s" % [
		str(payload.get("projectile_id", "?")),
		target_id if target_id != "" else "?",
	])
	_play_event_action(attacker, event, "projectile_cast")
	attacker.pulse_attack()
	if _projectile_layer != null and _projectile_layer.has_method("spawn_projectile"):
		_projectile_layer.call("spawn_projectile", event)
	_battle_state["last_projectile_event"] = _projectile_debug_snapshot(event)


func _apply_projectile_impact(event: Dictionary) -> void:
	var payload: Dictionary = event.get("payload", {})
	if _projectile_layer != null and _projectile_layer.has_method("impact_projectile"):
		_projectile_layer.call("impact_projectile", event)
	var target_id: String = str(payload.get("target_id", _primary_target_id(event)))
	if target_id != "" and _combatants_by_id.has(target_id):
		var target: ReplayCombatantScript = _combatants_by_id[target_id] as ReplayCombatantScript
		target.set_current_action("impact %s" % str(payload.get("projectile_id", "projectile")))
	_battle_state["last_projectile_event"] = _projectile_debug_snapshot(event)


func _apply_target_locked(event: Dictionary) -> void:
	var payload: Dictionary = event.get("payload", {})
	var combatant: ReplayCombatantScript = _ensure_combatant(str(event.get("actor_combatant_id", "")))
	if combatant == null:
		return
	var target_id: String = str(payload.get("target_id", _primary_target_id(event)))
	combatant.set_current_target_id(target_id)
	combatant.set_current_action("target -> %s" % (target_id if target_id != "" else "?"))
	_battle_state["last_target_event"] = {
		"event_type": "TARGET_LOCKED",
		"tick": int(event.get("tick", 0)),
		"actor_combatant_id": combatant.combatant_id,
		"target_id": target_id,
		"previous_target_id": str(payload.get("previous_target_id", "")),
	}


func _apply_target_spotted(event: Dictionary) -> void:
	var payload: Dictionary = event.get("payload", {})
	var combatant: ReplayCombatantScript = _ensure_combatant(str(event.get("actor_combatant_id", "")))
	var target_id: String = str(payload.get("target_id", _primary_target_id(event)))
	if combatant != null:
		combatant.set_current_action("spotted -> %s" % (target_id if target_id != "" else "?"))
	_battle_state["last_target_event"] = {
		"event_type": "TARGET_SPOTTED",
		"tick": int(event.get("tick", 0)),
		"actor_combatant_id": str(event.get("actor_combatant_id", "")),
		"target_id": target_id,
		"spotted_by": payload.get("spotted_by", []),
	}


func _apply_target_lost(event: Dictionary) -> void:
	var payload: Dictionary = event.get("payload", {})
	var combatant: ReplayCombatantScript = _ensure_combatant(str(event.get("actor_combatant_id", "")))
	if combatant != null:
		combatant.set_current_target_id("")
		combatant.set_current_action("target lost")
	_battle_state["last_target_event"] = {
		"event_type": "TARGET_LOST",
		"tick": int(event.get("tick", 0)),
		"actor_combatant_id": combatant.combatant_id if combatant != null else str(event.get("actor_combatant_id", "")),
		"target_id": str(payload.get("target_id", payload.get("previous_target_id", ""))),
		"previous_target_id": str(payload.get("previous_target_id", "")),
	}


func _apply_terrain_zone_event(event: Dictionary) -> void:
	var payload: Dictionary = event.get("payload", {})
	var combatant: ReplayCombatantScript = _ensure_combatant(str(event.get("actor_combatant_id", "")))
	if combatant == null:
		return
	var event_type: String = str(event.get("event_type", "")).to_upper()
	var zone_type: String = str(payload.get("zone_type", "terrain"))
	var zone_id: String = str(payload.get("zone_id", ""))
	var tags: Array = payload.get("tags", []) if payload.get("tags", []) is Array else []
	combatant.apply_terrain_zone_event(event_type, zone_type, zone_id, tags)
	combatant.set_current_action("%s %s:%s" % [
		"enter" if event_type == "TERRAIN_ENTERED" else "exit",
		zone_type,
		zone_id,
	])
	_battle_state["last_terrain_event"] = {
		"event_type": event_type,
		"tick": int(event.get("tick", 0)),
		"actor_combatant_id": combatant.combatant_id,
		"zone_type": zone_type,
		"zone_id": zone_id,
		"tags": tags.duplicate(true),
	}


func _apply_stamina_spent(event: Dictionary) -> void:
	var payload: Dictionary = event.get("payload", {})
	var combatant: ReplayCombatantScript = _ensure_combatant(str(event.get("actor_combatant_id", "")))
	if combatant == null:
		return
	if payload.has("remaining_stamina"):
		combatant.stamina = max(0, int(payload.get("remaining_stamina", combatant.stamina)))
	else:
		combatant.stamina = max(0, combatant.stamina - int(payload.get("amount", 0)))
	combatant.set_current_action("stamina -%s %s" % [
		str(payload.get("amount", "?")),
		str(payload.get("skill_code", payload.get("skill_id", ""))),
	])
	_battle_state["last_stamina_event"] = {
		"tick": int(event.get("tick", 0)),
		"actor_combatant_id": combatant.combatant_id,
		"skill_code": str(payload.get("skill_code", "")),
		"amount": int(payload.get("amount", 0)),
		"remaining_stamina": combatant.stamina,
	}


func _apply_stamina_restored(event: Dictionary) -> void:
	var payload: Dictionary = event.get("payload", {})
	var combatant: ReplayCombatantScript = _ensure_combatant(str(event.get("actor_combatant_id", "")))
	if combatant == null:
		return
	if payload.has("remaining_stamina"):
		combatant.stamina = max(0, int(payload.get("remaining_stamina", combatant.stamina)))
	else:
		combatant.stamina = max(0, combatant.stamina + int(payload.get("amount", 0)))
	combatant.set_current_action("stamina +%s" % str(payload.get("amount", "?")))
	_battle_state["last_stamina_event"] = {
		"tick": int(event.get("tick", 0)),
		"actor_combatant_id": combatant.combatant_id,
		"amount": int(payload.get("amount", 0)),
		"remaining_stamina": combatant.stamina,
	}


func _apply_cooldown_started(event: Dictionary) -> void:
	var payload: Dictionary = event.get("payload", {})
	var combatant: ReplayCombatantScript = _ensure_combatant(str(event.get("actor_combatant_id", "")))
	if combatant == null:
		return
	var skill_key: String = _cooldown_skill_key(payload)
	combatant.start_cooldown(skill_key, int(payload.get("ready_at_tick", _current_tick)))
	combatant.set_current_action("cooldown %s -> %d" % [
		skill_key,
		int(payload.get("ready_at_tick", _current_tick)),
	])
	_battle_state["last_cooldown_event"] = {
		"event_type": "COOLDOWN_STARTED",
		"tick": int(event.get("tick", 0)),
		"actor_combatant_id": combatant.combatant_id,
		"skill_key": skill_key,
		"cooldown_ticks": int(payload.get("cooldown_ticks", 0)),
		"ready_at_tick": int(payload.get("ready_at_tick", _current_tick)),
	}


func _apply_cooldown_ready(event: Dictionary) -> void:
	var payload: Dictionary = event.get("payload", {})
	var combatant: ReplayCombatantScript = _ensure_combatant(str(event.get("actor_combatant_id", "")))
	if combatant == null:
		return
	var skill_key: String = _cooldown_skill_key(payload)
	combatant.clear_cooldown(skill_key)
	combatant.set_current_action("cooldown ready %s" % skill_key)
	_battle_state["last_cooldown_event"] = {
		"event_type": "COOLDOWN_READY",
		"tick": int(event.get("tick", 0)),
		"actor_combatant_id": combatant.combatant_id,
		"skill_key": skill_key,
	}


func _apply_effect_upsert(event: Dictionary, effect_category: String) -> void:
	var payload: Dictionary = event.get("payload", {})
	var target: ReplayCombatantScript = _resolve_target(event)
	if target == null:
		_emit_debug("[CombatReplay] %s event missing target_id." % str(event.get("event_type", effect_category)))
		return

	var effect_data: Dictionary = {
		"effect_instance_id": str(payload.get("effect_instance_id", _effect_key(payload, event))),
		"effect_type": str(payload.get("effect_type", effect_category)),
		"effect_target": str(payload.get("effect_target", "")),
		"effect_category": effect_category,
		"control_state": str(payload.get("control_state", "")),
		"stat_key": str(payload.get("stat_key", "")),
		"magnitude": payload.get("magnitude", payload.get("amount", 0)),
		"expires_at_tick": int(payload.get("expires_at_tick", int(event.get("tick", 0)))),
		"duration_ticks": int(payload.get("duration_ticks", 0)),
		"skill_code": str(payload.get("skill_code", payload.get("source_skill_code", ""))),
	}
	target.upsert_effect(_effect_key(payload, event), effect_data)
	target.set_current_action("%s:%s" % [
		effect_category,
		_effect_label(effect_data),
	])
	target.flash_effect(effect_category)
	if effect_category == "control" and effect_data["control_state"] != "":
		target.set_runtime_state("controlled")
		target.set_current_control_state(str(effect_data["control_state"]))
		if str(effect_data["control_state"]) == "stun":
			target.play_replay_action("stun_idle")


func _apply_effect_expired(event: Dictionary, effect_category: String) -> void:
	var payload: Dictionary = event.get("payload", {})
	var target: ReplayCombatantScript = _resolve_target(event)
	if target == null:
		_emit_debug("[CombatReplay] %s expiry missing target_id." % effect_category)
		return
	target.remove_effect(_effect_key(payload, event))
	target.set_current_action("%s expired" % effect_category)
	if effect_category == "control":
		target.set_runtime_state("active" if not target.is_dead else "dead")
		target.play_replay_action("idle" if not target.is_dead else "death")


func _apply_death(event: Dictionary) -> void:
	var payload: Dictionary = event.get("payload", {})
	var victim_id: String = str(event.get("actor_combatant_id", payload.get("target_id", "")))
	var victim: ReplayCombatantScript = _ensure_combatant(victim_id)
	if victim == null:
		return
	victim.set_hp(0)
	victim.set_runtime_state("dead")
	victim.set_current_action("death")
	victim.clear_effects()
	victim.set_current_control_state("none")
	victim.set_current_target_id("")
	victim.mark_death()
	_play_event_action(victim, event, "death")


func _apply_kill(event: Dictionary) -> void:
	var payload: Dictionary = event.get("payload", {})
	var killer: ReplayCombatantScript = _ensure_combatant(str(event.get("actor_combatant_id", "")))
	if killer == null:
		return
	var victim_id: String = _primary_target_id(event)
	if victim_id == "":
		victim_id = str(payload.get("victim_id", ""))
	killer.set_current_target_id(victim_id)
	_face_target_if_known(killer, victim_id)
	killer.set_current_action("kill -> %s" % (victim_id if victim_id != "" else "?"))
	killer.set_runtime_state("active")
	killer.play_replay_action("basic_attack")
	killer.pulse_attack()


func _apply_battle_ended(event: Dictionary) -> void:
	var payload: Dictionary = event.get("payload", {})
	_battle_state["ended"] = true
	_battle_state["winner_team"] = str(payload.get("winner_team", ""))
	_battle_state["end_reason"] = str(payload.get("end_reason", ""))
	_battle_state["phase"] = str(event.get("phase", "ENDED"))
	_emit_debug(
		"[CombatReplay] Battle ended winner=%s reason=%s." % [
			_battle_state["winner_team"],
			_battle_state["end_reason"],
		]
	)


func _create_combatant_node(combatant_id: String) -> ReplayCombatantScript:
	if combatant_id.strip_edges() == "":
		_emit_debug("[CombatReplay] Refused to create combatant with empty combatant_id.")
		return null
	if _combatants_by_id.has(combatant_id):
		return _combatants_by_id[combatant_id] as ReplayCombatantScript
	var combatant: ReplayCombatantScript = ReplayCombatantScript.new()
	combatant.name = "ReplayCombatant_%s" % combatant_id
	combatant.selected.connect(_on_combatant_selected)
	if _combatant_container != null:
		_combatant_container.add_child(combatant)
	var visual_3d: ReplayCombatant3DScript = _create_combatant_visual_3d(combatant_id)
	if visual_3d != null:
		combatant.bind_3d_visual(visual_3d)
	_combatants_by_id[combatant_id] = combatant
	return combatant


func _clear_combatant_nodes() -> void:
	if _combatant_container != null:
		for child: Node in _combatant_container.get_children():
			child.free()
	if _combatant_root_3d != null:
		for child: Node in _combatant_root_3d.get_children():
			if str(child.name).begins_with("ReplayCombatant3D_"):
				child.free()


func _create_combatant_visual_3d(combatant_id: String) -> ReplayCombatant3DScript:
	if _combatant_root_3d == null:
		return null
	var visual: ReplayCombatant3DScript = ReplayCombatant3DScript.new()
	visual.name = "ReplayCombatant3D_%s" % combatant_id
	_combatant_root_3d.add_child(visual)
	if visual.has_method("set_arena_controller"):
		visual.call("set_arena_controller", _arena_3d)
	return visual


func _ensure_combatant(combatant_id: String, fallback_data: Dictionary = {}) -> ReplayCombatantScript:
	combatant_id = combatant_id.strip_edges()
	if combatant_id == "":
		_emit_debug("[CombatReplay] Event missing combatant_id; skipped anonymous combatant creation.")
		return null
	if _combatants_by_id.has(combatant_id):
		return _combatants_by_id[combatant_id] as ReplayCombatantScript

	var participant: Dictionary = _as_dictionary(_participants_by_id.get(combatant_id, {}))
	if participant.is_empty():
		participant = {
			"combatant_id": combatant_id,
			"display_name": combatant_id,
			"hero_id": int(fallback_data.get("hero_id", 0)),
			"user_id": int(fallback_data.get("user_id", 0)),
			"team_id": str(fallback_data.get("team_id", "?")),
			"slot_index": 0,
			"max_hp": max(1, int(fallback_data.get("max_hp", 1))),
			"starting_hp": int(fallback_data.get("starting_hp", fallback_data.get("hp", 1))),
			"stamina_base": int(fallback_data.get("stamina_base", 0)),
			"starting_stamina": int(fallback_data.get("starting_stamina", fallback_data.get("stamina", 0))),
			"current_target_id": str(fallback_data.get("current_target_id", "")),
			"cooldowns_until_tick": _as_dictionary(fallback_data.get("cooldowns_until_tick", {})),
		}
		_copy_spawn_fields_if_present(participant, fallback_data)
		participant = _participant_with_spawn_fallback(participant)
		_participants_by_id[combatant_id] = participant.duplicate(true)
	else:
		participant = _participant_with_spawn_fallback(participant)
		_participants_by_id[combatant_id] = participant.duplicate(true)

	var combatant: ReplayCombatantScript = _create_combatant_node(combatant_id)
	combatant.configure_from_snapshot(participant)
	return combatant


func _copy_spawn_fields_if_present(participant: Dictionary, fallback_data: Dictionary) -> void:
	if fallback_data.has("spawn_x_cm"):
		participant["spawn_x_cm"] = int(fallback_data.get("spawn_x_cm", 0))
	elif fallback_data.has("position_x_cm"):
		participant["spawn_x_cm"] = int(fallback_data.get("position_x_cm", 0))

	if fallback_data.has("spawn_z_cm"):
		participant["spawn_z_cm"] = int(fallback_data.get("spawn_z_cm", 0))
	elif fallback_data.has("position_z_cm"):
		participant["spawn_z_cm"] = int(fallback_data.get("position_z_cm", 0))

	if fallback_data.has("spawn_facing_deg"):
		participant["spawn_facing_deg"] = int(fallback_data.get("spawn_facing_deg", 0))
	elif fallback_data.has("facing_deg"):
		participant["spawn_facing_deg"] = int(fallback_data.get("facing_deg", 0))


func _participant_with_spawn_fallback(participant: Dictionary) -> Dictionary:
	var normalized: Dictionary = participant.duplicate(true)
	if _has_authoritative_spawn_position(normalized):
		return normalized
	if _arena_3d == null:
		return normalized
	if not _arena_3d.has_method("get_spawn_transform") or not _arena_3d.has_method("world_to_server_cm_position"):
		return normalized

	var team_id: String = str(normalized.get("team_id", ""))
	var slot_index: int = int(normalized.get("slot_index", 0))
	var spawn_transform_variant: Variant = _arena_3d.call("get_spawn_transform", team_id, slot_index)
	if not (spawn_transform_variant is Transform3D):
		return normalized

	var spawn_transform: Transform3D = spawn_transform_variant
	var server_position_variant: Variant = _arena_3d.call("world_to_server_cm_position", spawn_transform.origin)
	if not (server_position_variant is Dictionary):
		return normalized

	var server_position: Dictionary = server_position_variant
	normalized["spawn_x_cm"] = int(server_position.get("x", 0))
	normalized["spawn_z_cm"] = int(server_position.get("z", 0))
	return normalized


func _has_authoritative_spawn_position(snapshot: Dictionary) -> bool:
	return (
		(snapshot.has("spawn_x_cm") and snapshot.has("spawn_z_cm"))
		or (snapshot.has("position_x_cm") and snapshot.has("position_z_cm"))
	)


func _resolve_target(event: Dictionary) -> ReplayCombatantScript:
	var target_id: String = _primary_target_id(event)
	if target_id == "":
		return null
	return _ensure_combatant(target_id)


func _primary_target_id(event: Dictionary) -> String:
	var target_ids: Array = event.get("target_ids", [])
	if not target_ids.is_empty():
		return str(target_ids[0])
	var payload: Dictionary = event.get("payload", {})
	return str(payload.get("target_id", payload.get("victim_id", payload.get("previous_target_id", ""))))


func _apply_optional_position(event: Dictionary, combatant: ReplayCombatantScript) -> void:
	var next_position: Vector2 = combatant.position_cm
	var position_changed: bool = false
	if event.get("position_x_cm", null) != null:
		next_position.x = float(int(event.get("position_x_cm", int(next_position.x))))
		position_changed = true
	if event.get("position_z_cm", null) != null:
		next_position.y = float(int(event.get("position_z_cm", int(next_position.y))))
		position_changed = true
	if position_changed:
		combatant.snap_to_world_position(next_position)
	if event.get("facing_deg", null) != null:
		combatant.set_facing(int(event.get("facing_deg", combatant.facing_deg)))


func _effect_key(payload: Dictionary, event: Dictionary) -> String:
	var explicit_id: String = str(payload.get("effect_instance_id", ""))
	if explicit_id != "":
		return explicit_id
	var target_id: String = str(payload.get("target_id", _primary_target_id(event)))
	var source_id: String = str(payload.get("source_id", event.get("actor_combatant_id", "")))
	var effect_label: String = str(payload.get("control_state", payload.get("stat_key", payload.get("effect_type", "effect"))))
	return "%s:%s:%s" % [
		source_id,
		target_id,
		effect_label,
	]


func _effect_label(effect_data: Dictionary) -> String:
	var control_state: String = str(effect_data.get("control_state", ""))
	if control_state != "":
		return control_state
	var stat_key: String = str(effect_data.get("stat_key", ""))
	if stat_key != "":
		return stat_key
	return str(effect_data.get("effect_type", "effect"))


func _state_with_max_hp(state: Dictionary, combatant: ReplayCombatantScript) -> Dictionary:
	var normalized: Dictionary = state.duplicate(true)
	if not normalized.has("max_hp"):
		normalized["max_hp"] = combatant.max_hp
	return normalized


func _to_view_position(world_point_cm: Vector2) -> Vector2:
	if _arena_surface == null:
		return world_point_cm

	var bounds: Dictionary = _world_bounds_cm if not _world_bounds_cm.is_empty() else {
		"min_x_cm": 0,
		"max_x_cm": 1000,
		"min_z_cm": 0,
		"max_z_cm": 600,
	}
	var usable_size: Vector2 = _arena_surface.size - Vector2(96.0, 96.0)
	usable_size.x = max(1.0, usable_size.x)
	usable_size.y = max(1.0, usable_size.y)

	var width_cm: float = max(1.0, float(int(bounds.get("max_x_cm", 1000)) - int(bounds.get("min_x_cm", 0))))
	var height_cm: float = max(1.0, float(int(bounds.get("max_z_cm", 600)) - int(bounds.get("min_z_cm", 0))))
	var norm_x: float = (world_point_cm.x - float(int(bounds.get("min_x_cm", 0)))) / width_cm
	var norm_z: float = (world_point_cm.y - float(int(bounds.get("min_z_cm", 0)))) / height_cm
	return Vector2(48.0 + (norm_x * usable_size.x), 48.0 + (norm_z * usable_size.y))


func _on_combatant_selected(combatant_id: String) -> void:
	select_combatant(combatant_id)
	combatant_selected.emit(combatant_id)


func _configure_layer(layer: Control) -> void:
	if layer == null:
		return
	var callback: Callable = Callable(self, "_on_layer_debug_message")
	if layer.has_signal("debug_message") and not layer.is_connected("debug_message", callback):
		layer.connect("debug_message", callback)
	if layer.has_method("configure"):
		layer.call("configure", _arena_surface, _arena_3d)


func _reset_layers() -> void:
	if _projectile_layer != null:
		if _projectile_layer.has_method("configure"):
			_projectile_layer.call("configure", _arena_surface, _arena_3d)
		if _projectile_layer.has_method("set_world_bounds"):
			_projectile_layer.call("set_world_bounds", _world_bounds_cm)
		if _projectile_layer.has_method("set_tick_rate"):
			_projectile_layer.call("set_tick_rate", _tick_rate)
		if _projectile_layer.has_method("reset"):
			_projectile_layer.call("reset")
	if _aoe_layer != null:
		if _aoe_layer.has_method("configure"):
			_aoe_layer.call("configure", _arena_surface, _arena_3d)
		if _aoe_layer.has_method("set_world_bounds"):
			_aoe_layer.call("set_world_bounds", _world_bounds_cm)
		if _aoe_layer.has_method("reset"):
			_aoe_layer.call("reset")


func _set_layer_time() -> void:
	if _projectile_layer != null and _projectile_layer.has_method("set_replay_time"):
		_projectile_layer.call("set_replay_time", _current_time_ms)
	if _aoe_layer != null and _aoe_layer.has_method("set_replay_time"):
		_aoe_layer.call("set_replay_time", _current_time_ms)


func _refresh_target_markers() -> void:
	var incoming_counts: Dictionary = {}
	for combatant_id in _combatants_by_id.keys():
		var combatant: ReplayCombatantScript = _combatants_by_id[combatant_id] as ReplayCombatantScript
		var target_id: String = str(combatant.current_target_id)
		if target_id == "":
			continue
		incoming_counts[target_id] = int(incoming_counts.get(target_id, 0)) + 1

	var selected_target_id: String = ""
	if _selected_combatant_id != "" and _combatants_by_id.has(_selected_combatant_id):
		var selected_combatant: ReplayCombatantScript = _combatants_by_id[_selected_combatant_id] as ReplayCombatantScript
		selected_target_id = str(selected_combatant.current_target_id)

	for combatant_id in _combatants_by_id.keys():
		var combatant: ReplayCombatantScript = _combatants_by_id[combatant_id] as ReplayCombatantScript
		combatant.set_incoming_target_count(int(incoming_counts.get(combatant_id, 0)))
		combatant.set_target_marker(combatant_id == selected_target_id and selected_target_id != "")


func _maybe_visualize_aoe(event: Dictionary) -> void:
	if _aoe_layer == null or not _aoe_layer.has_method("show_overlay"):
		return
	var payload: Dictionary = event.get("payload", {})
	var shape: String = str(payload.get("aoe_shape", "")).to_lower()
	if shape == "":
		return
	var overlay_context: Dictionary = _build_aoe_overlay_context(event, shape)
	if bool(_aoe_layer.call("show_overlay", event, overlay_context)):
		_battle_state["last_aoe_event"] = _aoe_debug_snapshot(event, overlay_context)


func _build_aoe_overlay_context(event: Dictionary, shape: String) -> Dictionary:
	var actor_id: String = str(event.get("actor_combatant_id", ""))
	var target_id: String = _primary_target_id(event)
	var payload: Dictionary = event.get("payload", {})
	var actor_position: Vector2 = _combatant_position(actor_id, _event_world_position(event, Vector2.ZERO))
	var target_position: Vector2 = _combatant_position(target_id, _event_world_position(event, actor_position))
	var origin_cm: Vector2 = actor_position
	if payload.has("spawn_position"):
		origin_cm = _world_point(payload.get("spawn_position", {}), origin_cm)
	elif payload.has("from"):
		origin_cm = _world_point(payload.get("from", {}), origin_cm)

	var center_cm: Vector2 = _event_world_position(event, target_position)
	if payload.has("impact_position"):
		center_cm = _world_point(payload.get("impact_position", {}), center_cm)
	elif payload.has("to"):
		center_cm = _world_point(payload.get("to", {}), center_cm)
	elif shape == "circle":
		center_cm = target_position
	elif shape == "line":
		center_cm = origin_cm.lerp(target_position, 0.5)
	elif shape == "cone":
		var direction: Vector2 = target_position - origin_cm
		center_cm = origin_cm + (direction if direction != Vector2.ZERO else Vector2.RIGHT * 120.0) * 0.55

	return {
		"shape": shape,
		"origin_cm": origin_cm,
		"center_cm": center_cm,
		"target_cm": target_position,
		"color": _aoe_color(event),
	}


func _aoe_color(event: Dictionary) -> Color:
	var event_type: String = str(event.get("event_type", "")).to_upper()
	match event_type:
		"HEAL":
			return Color(0.28, 1.0, 0.48, 0.92)
		"CONTROL_APPLIED", "CONTROL_REFRESHED":
			return Color(1.0, 0.50, 0.18, 0.92)
		"DEBUFF_APPLIED", "DEBUFF_REFRESHED":
			return Color(1.0, 0.64, 0.22, 0.92)
		_:
			var actor_id: String = str(event.get("actor_combatant_id", ""))
			return Palette.CYAN if actor_id.begins_with("a") else Palette.GOLD


func _projectile_debug_snapshot(event: Dictionary) -> Dictionary:
	var payload: Dictionary = event.get("payload", {})
	return {
		"event_type": str(event.get("event_type", "")),
		"tick": int(event.get("tick", 0)),
		"seq": int(event.get("seq", -1)),
		"projectile_id": str(payload.get("projectile_id", "")),
		"source_combatant_id": str(payload.get("source_combatant_id", event.get("actor_combatant_id", ""))),
		"target_id": str(payload.get("target_id", _primary_target_id(event))),
		"source_skill_code": str(payload.get("source_skill_code", payload.get("skill_code", ""))),
		"impact_tick": int(payload.get("impact_tick", event.get("tick", 0))),
	}


func _aoe_debug_snapshot(event: Dictionary, overlay_context: Dictionary) -> Dictionary:
	var payload: Dictionary = event.get("payload", {})
	return {
		"event_type": str(event.get("event_type", "")),
		"tick": int(event.get("tick", 0)),
		"seq": int(event.get("seq", -1)),
		"shape": str(payload.get("aoe_shape", overlay_context.get("shape", ""))),
		"source_skill_code": str(payload.get("source_skill_code", payload.get("skill_code", ""))),
		"projectile_id": str(payload.get("projectile_id", "")),
		"actor_combatant_id": str(event.get("actor_combatant_id", "")),
		"target_id": _primary_target_id(event),
	}


func _face_target_if_known(combatant: ReplayCombatantScript, target_id: String) -> void:
	if combatant == null or target_id == "":
		return
	var target_position: Vector2 = _combatant_position(target_id, combatant.position_cm)
	if target_position == combatant.position_cm:
		return
	combatant.face_world_position(target_position)


func _combatant_position(combatant_id: String, fallback: Vector2) -> Vector2:
	if combatant_id == "" or not _combatants_by_id.has(combatant_id):
		return fallback
	var combatant: ReplayCombatantScript = _combatants_by_id[combatant_id] as ReplayCombatantScript
	return combatant.get_render_position_cm(_current_time_ms)


func _event_world_position(event: Dictionary, fallback: Vector2) -> Vector2:
	if event.get("position_x_cm", null) == null or event.get("position_z_cm", null) == null:
		return fallback
	return Vector2(
		float(int(event.get("position_x_cm", int(fallback.x)))),
		float(int(event.get("position_z_cm", int(fallback.y)))),
	)


func _event_payload(event: Dictionary) -> Dictionary:
	var payload_variant: Variant = event.get("payload", {})
	if payload_variant is Dictionary:
		var payload: Dictionary = payload_variant
		return payload
	return {}


func _event_hints(event: Dictionary) -> Dictionary:
	var hints_variant: Variant = event.get("presentation_hints", {})
	if hints_variant is Dictionary:
		var hints: Dictionary = hints_variant
		return hints
	return {}


func _event_time_ms(event: Dictionary) -> float:
	return float(event.get("time_ms", _current_time_ms))


func _event_timing(event: Dictionary) -> Dictionary:
	var payload: Dictionary = _event_payload(event)
	var hints: Dictionary = _event_hints(event)
	var timing: Dictionary = {
		"event_time_ms": _event_time_ms(event),
		"tick_duration_ms": _tick_duration_ms,
	}
	var timing_keys: Array[String] = [
		"effective_attack_interval_ticks",
		"cast_time_ticks",
		"projectile_speed_cm_per_tick",
		"movement_duration_ms",
		"cast_duration_ms",
		"projectile_travel_ticks",
		"projectile_travel_ms",
		"impact_time_ms",
		"duration_ms",
		"effective_duration_ms",
	]
	for key: String in timing_keys:
		if hints.has(key):
			timing[key] = hints.get(key)
		elif payload.has(key):
			timing[key] = payload.get(key)
	return timing


func _event_duration_ms(event: Dictionary, fallback_ms: float) -> float:
	var timing: Dictionary = _event_timing(event)
	var direct_keys: Array[String] = [
		"duration_ms",
		"effective_duration_ms",
		"movement_duration_ms",
		"cast_duration_ms",
		"projectile_travel_ms",
	]
	for key: String in direct_keys:
		if timing.has(key):
			var value: float = float(timing.get(key, 0.0))
			if value > 0.0:
				return value
	var tick_keys: Array[String] = [
		"effective_attack_interval_ticks",
		"cast_time_ticks",
		"projectile_travel_ticks",
	]
	for key: String in tick_keys:
		if timing.has(key):
			var tick_count: int = int(timing.get(key, 0))
			if tick_count > 0:
				return float(tick_count) * _tick_duration_ms
	return max(1.0, fallback_ms)


func _animation_hint(event: Dictionary, fallback: String) -> String:
	var hints: Dictionary = _event_hints(event)
	if hints.has("animation_hint"):
		var hinted: String = str(hints.get("animation_hint", "")).strip_edges()
		if hinted != "":
			return hinted
	var payload: Dictionary = _event_payload(event)
	if payload.has("animation_hint"):
		var payload_hint: String = str(payload.get("animation_hint", "")).strip_edges()
		if payload_hint != "":
			return payload_hint
	return fallback


func _play_event_action(
	combatant: ReplayCombatantScript,
	event: Dictionary,
	fallback_action: String,
) -> void:
	if combatant == null:
		return
	combatant.play_timed_replay_action(_animation_hint(event, fallback_action), _event_timing(event))


func _world_point(raw_point: Variant, fallback: Vector2) -> Vector2:
	if raw_point is Dictionary:
		var point: Dictionary = raw_point
		if point.has("x") and point.has("z"):
			return Vector2(float(_coerce_int(point.get("x", 0))), float(_coerce_int(point.get("z", 0))))
	return fallback


func _cooldown_skill_key(payload: Dictionary) -> String:
	var skill_code: String = str(payload.get("skill_code", "")).strip_edges()
	if skill_code != "":
		return skill_code
	return str(payload.get("skill_id", payload.get("source_skill_id", "skill"))).strip_edges()


func _new_battle_state() -> Dictionary:
	return {
		"phase": "READY",
		"started": false,
		"ended": false,
		"winner_team": "",
		"end_reason": "",
		"last_event_type": "",
		"last_projectile_event": {},
		"last_aoe_event": {},
		"last_target_event": {},
		"last_stamina_event": {},
		"last_cooldown_event": {},
	}


func _emit_debug(message: String) -> void:
	debug_message.emit(message)


func _on_layer_debug_message(message: String) -> void:
	_emit_debug(message)


func _as_dictionary(value: Variant) -> Dictionary:
	return value if value is Dictionary else {}


func _coerce_int(value: Variant) -> int:
	if value is int:
		return int(value)
	if value is float:
		return int(round(float(value)))
	var text: String = str(value).strip_edges()
	return int(text) if text.is_valid_int() else 0
