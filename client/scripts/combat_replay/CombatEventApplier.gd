extends RefCounted

signal combatant_selected(combatant_id: String)
signal debug_message(message: String)

const ReplayCombatantScript := preload("res://scripts/combat_replay/ReplayCombatant.gd")
const ReplayCombatant3DScript := preload("res://scripts/combat_replay/ReplayCombatant3D.gd")
const ReplayPresentationFocusScript := preload("res://scripts/combat_replay/ReplayPresentationFocus.gd")
const ReplayPresentationLabelLayoutScript := preload("res://scripts/combat_replay/ReplayPresentationLabelLayout.gd")
const ReplayCompatibilityScript := preload("res://scripts/combat_replay/ReplayCompatibility.gd")
const _DEFERRED_EVENT_TYPES := {
	"BATTLE_PREPARED": true,
	"PHASE_CHANGED": true,
	"STOP": true,
	"CHECKPOINT_WRITTEN": true,
	"SKILL_FAILED": true,
	"COUNTER_WINDOW_OPEN": true,
	"COUNTER_WINDOW_OPENED": true,
	"COUNTER_WINDOW_CLOSE": true,
	"COUNTER_ATTACK_START": true,
	"COUNTER_ATTACK": true,
	"COUNTER_MISS": true,
	"COUNTER_DODGE": true,
	"COUNTER_DAMAGE": true,
	"RETREAT_ENTER": true,
	"RETREAT_EXIT": true,
	"EFFECTIVE_COMBAT_STATS": true,
	"SEARCH_POINT_SELECTED": true,
	"SEARCH_POINT_REACHED": true,
	"DECISION_BLOCKED": true,
}
const _KNOWN_ATTACK_ANIMATION_HINTS := {
	"basic_attack": true,
	"basic_jab": true,
	"basic_cross": true,
	"basic_hook": true,
	"basic_heavy": true,
	"warden_punch_left": true,
	"warden_punch_right": true,
	"basic_tired_light": true,
	"counter_punch": true,
	"heavy_attack": true,
	"cast": true,
	"projectile_cast": true,
	"jab": true,
	"cross": true,
	"hook": true,
	"heavy": true,
	"tired_light": true,
	"counter": true,
	"counter_attack": true,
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
var _raid_profile: bool = false
var _validated_segment_arena: bool = false
var _experimental_traversal_enabled: bool = false
var _battle_state: Dictionary = _new_battle_state()
var _unknown_animation_hint_logs: Dictionary = {}
var _recent_attack_actions: Dictionary = {}
var _cancelled_attack_actions: Dictionary = {}
var _presentation_focus: ReplayPresentationFocusScript = ReplayPresentationFocusScript.new()
var _presentation_label_layout: ReplayPresentationLabelLayoutScript = ReplayPresentationLabelLayoutScript.new()
var _last_presentation_labels: Dictionary = {}
var _presentation_focus_revision: int = 0
var _cached_focus_revision: int = -1
var _cached_focus_snapshot: Dictionary = {}
var _batching_presentation: bool = false
var _batching_playback_frame: bool = false
var _profile_event_refresh_us := 0
var _profile_actor_clock_us := 0
var _profile_focus_us := 0
var _profile_replay := OS.get_environment("REPLAY_PROFILE") == "1"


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


func set_experimental_traversal_enabled(enabled: bool) -> void:
	# Deliberately never enabled by production replay loading. This switch is
	# for isolated synthetic fixtures until a real capability is negotiated.
	_experimental_traversal_enabled = enabled


func reset_replay(initial_state: Dictionary, world_bounds_cm: Dictionary) -> void:
	_raid_profile = str(initial_state.get("combat_profile", "")) in ["raid_full_hero_v2", "raid_full_hero_v2_precision_v1", "raid_full_hero_v2_precision_v2"]
	_validated_segment_arena = str(initial_state.get("arena_id", "")) in ["signal_ring_v1", "relay_station_v1", "vault_warden_lair_v1"]
	_world_bounds_cm = world_bounds_cm.duplicate(true)
	_clear_combatant_nodes()
	_participants_by_id.clear()
	_combatants_by_id.clear()
	_selected_combatant_id = ""
	_recent_attack_actions.clear()
	_cancelled_attack_actions.clear()
	_presentation_focus.reset()
	_last_presentation_labels.clear()
	_presentation_focus_revision = 0
	_cached_focus_revision = -1
	_cached_focus_snapshot.clear()
	_current_tick = 0
	_current_time_ms = 0.0
	_tick_rate = max(1, int(initial_state.get("tick_rate", 1)))
	_tick_duration_ms = 1000.0 / float(_tick_rate)
	_battle_state = _new_battle_state()
	if _raid_profile:
		_battle_state["winner_team"] = null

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
		if _experimental_traversal_enabled and combatant_state.get("terminal_airborne") is Dictionary:
			var terminal_check: Dictionary = ReplayCompatibilityScript.validate_experimental_traversal("TRAVERSAL_INTERRUPTED", combatant_state.terminal_airborne)
			var terminal_reason := str(combatant_state.terminal_airborne.get("reason", ""))
			var terminal_actor_matches: bool = (terminal_reason == "death" and combatant.is_dead) or (terminal_reason == "battle_ended" and not combatant.is_dead)
			if bool(terminal_check.get("ok", false)) and str(combatant_state.terminal_airborne.get("outcome", "")) == "terminal_airborne" and terminal_actor_matches and _world_point(combatant_state.terminal_airborne.get("position", {}), Vector2.INF) == combatant.position_cm:
				combatant.restore_terminal_airborne(combatant_state.terminal_airborne, _tick_duration_ms)
		if _experimental_traversal_enabled and combatant_state.get("active_traversal") is Dictionary and not combatant_state.active_traversal.is_empty():
			var traversal_check: Dictionary = ReplayCompatibilityScript.validate_experimental_traversal("TRAVERSAL_START", combatant_state.active_traversal)
			if bool(traversal_check.get("ok", false)):
				combatant.begin_traversal(combatant_state.active_traversal, _tick_duration_ms)
		if combatant_state.has("warden_phase"):
			var exposure_start: Variant = combatant_state.get("warden_exposure_start_tick")
			var exposure_end: Variant = combatant_state.get("warden_exposure_end_tick")
			var start_ms := float(exposure_start) * _tick_duration_ms if exposure_start != null else -1.0
			var end_ms := float(exposure_end) * _tick_duration_ms if exposure_end != null else -1.0
			combatant.set_warden_state(int(combatant_state["warden_phase"]), start_ms, end_ms)
		combatant.set_current_action("checkpoint@%d" % int(checkpoint.get("tick", 0)))
		combatant.set_debug_tick(_current_tick)
		if not combatant.is_dead and str(combatant_state.get("control_state", "none")) == "none" and not bool(combatant_state.get("is_downed", false)):
			var pose := ""
			var pose_until := 0
			if combatant_state.get("parry_target_id") != null:
				pose = "parry_start"
				pose_until = int(combatant_state.get("parry_active_until_tick", 0))
			elif int(combatant_state.get("parry_recovery_until_tick", 0)) > _current_tick:
				pose = "parry_success" if combatant_state.get("last_parry_outcome") == "success" else "parry_failed"
				pose_until = int(combatant_state["parry_recovery_until_tick"])
			elif combatant_state.get("last_basic_attack_outcome") == "parried" and int(combatant_state.get("attack_recovery_until_tick", 0)) > _current_tick:
				pose = "parry_deflected"
				pose_until = int(combatant_state["attack_recovery_until_tick"])
			if pose != "" and pose_until > _current_tick:
				combatant.play_timed_replay_action(pose, {"event_time_ms": _current_time_ms, "duration_ms": (pose_until - _current_tick) * _tick_duration_ms, "seek_to_end": true})
				combatant.set_current_action(pose)
		if combatant.is_dead:
			combatant.mark_death()

	var arena_state: Dictionary = checkpoint_arena_state
	if not arena_state.is_empty():
		_battle_state["winner_team"] = arena_state.get("winner_team") if _raid_profile else str(arena_state.get("winner_team", ""))
		_battle_state["end_reason"] = str(arena_state.get("end_reason", ""))
		_battle_state["ended"] = str(arena_state.get("phase", "")) == "ENDED"
	refresh_layouts()


func rebuild_attack_presentation(events: Array, applied_event_count: int, checkpoint: Dictionary) -> void:
	# Restore lifecycle deduplication from authoritative history after a seek.
	var latest: Dictionary = {}
	for index in range(min(applied_event_count, events.size())):
		var event: Dictionary = events[index]
		var kind: String = str(event.get("event_type", ""))
		var cid: String = str(event.get("actor_combatant_id", ""))
		var payload: Dictionary = _event_payload(event)
		if kind in ["BASIC_ATTACK_START", "ATTACK_START", "ATTACK", "MISS", "DODGE"]:
			_should_play_attack_visual(event)
			if kind == "ATTACK_START" and str(payload.get("warden_action", "")) not in ["vault_breaker", "stone_sweep", "fault_slam"]: latest[cid] = event
		elif kind == "SKILL_CAST_START" and str(payload.get("warden_action", "")) in ["vault_breaker", "stone_sweep", "fault_slam"]:
			latest[cid] = event
		elif kind == "SKILL_INTERRUPTED":
			latest.erase(cid)
		elif kind == "ATTACK_CANCELLED":
			latest.erase(cid)
			if payload.get("reason") == "parried":
				_cancelled_attack_actions["%s:%s" % [cid, payload.get("active_tick")]] = true
	for state: Dictionary in checkpoint.get("combatant_states", []):
		var cid: String = str(state.get("combatant_id", ""))
		if not latest.has(cid) or not _combatants_by_id.has(cid): continue
		var event: Dictionary = latest[cid]
		var warden_action := str(_event_payload(event).get("warden_action", ""))
		var is_warden: bool = warden_action in ["stone_fist", "vault_breaker", "stone_sweep", "fault_slam"]
		var active_warden: bool = is_warden and int(_event_payload(event).get("recovery_until_tick", 0)) > _current_tick
		if state.get("attack_phase") not in ["startup", "active"] and not active_warden: continue
		var actor: ReplayCombatantScript = _combatants_by_id[cid]
		if actor.is_dead or actor.knockdown_phase != "" or actor.current_control_state != "none": continue
		var timing: Dictionary = _event_timing(event)
		if not is_warden and not timing.has("arena_contact_ms"):
			timing["seek_to_end"] = true
		actor.play_timed_replay_action(str(_event_payload(event).get("animation_hint", "basic_attack")), timing)
		if is_warden:
			_set_warden_telegraph(actor, event)


func rebuild_movement_presentation(events: Array, applied_event_count: int, checkpoint: Dictionary) -> void:
	# Checkpoints store the authoritative end of a server tick; the visual MOVE
	# interval begins at that tick. Reconstruct a still-active interval from the
	# exact applied event history so a seek shows the same path as playback.
	var latest: Dictionary = {}
	var actor_snap_types := ["STOP", "ATTACK_START", "BASIC_ATTACK_START", "ATTACK", "HAZARD_DAMAGE", "SKILL_CAST_START", "SKILL_CAST_COMMIT"]
	var target_snap_types := ["DAMAGE", "DODGE", "HEAL"]
	for index in range(min(applied_event_count, events.size())):
		var event: Dictionary = events[index]
		var kind: String = str(event.get("event_type", ""))
		var actor_id: String = str(event.get("actor_combatant_id", ""))
		if kind == "MOVE":
			var chain: Array = latest.get(actor_id, [])
			if not chain.is_empty():
				var previous: Dictionary = chain.back()
				var previous_payload: Dictionary = _event_payload(previous)
				var payload: Dictionary = _event_payload(event)
				var previous_to: Vector2 = _world_point(previous_payload.get("to", {}), Vector2.INF)
				var current_from: Vector2 = _world_point(payload.get("from", {}), Vector2.INF)
				if not is_equal_approx(_event_time_ms(previous), _event_time_ms(event)) or previous_to != current_from:
					chain = []
			chain.append(event)
			latest[actor_id] = chain
		elif kind == "SPAWN":
			latest.erase(actor_id)
		elif event.get("position_x_cm") != null or event.get("position_z_cm") != null:
			# Match only handlers that actually call _apply_optional_position.
			if kind in actor_snap_types:
				latest.erase(actor_id)
			elif kind in target_snap_types:
				latest.erase(_primary_target_id(event))
	var checkpoint_time_ms: float = float(checkpoint.get("tick", 0)) * _tick_duration_ms
	for state: Dictionary in checkpoint.get("combatant_states", []):
		var cid: String = str(state.get("combatant_id", ""))
		if not latest.has(cid) or not _combatants_by_id.has(cid):
			continue
		var chain: Array = latest[cid]
		var event: Dictionary = chain.back()
		var start_ms: float = _event_time_ms(event)
		var duration_ms: float = _event_duration_ms(event, _tick_duration_ms)
		if checkpoint_time_ms < start_ms or checkpoint_time_ms >= start_ms + maxf(50.0, duration_ms):
			continue
		var combatant: ReplayCombatantScript = _combatants_by_id[cid]
		var payload: Dictionary = _event_payload(event)
		var to_position: Vector2 = _world_point(payload.get("to", {}), combatant.position_cm)
		# Never invent a route when checkpoint and event identities disagree.
		if to_position != combatant.position_cm:
			continue
		var facing: int = combatant.facing_deg
		var reason: String = str(payload.get("movement_reason", ""))
		combatant.set_locomotion_forced(reason == "forced_knockback" or str(payload.get("movement_intent", "")) == "forced")
		var first_payload: Dictionary = _event_payload(chain.front())
		var from_position: Vector2 = _world_point(first_payload.get("from", {}), combatant.position_cm)
		combatant.snap_to_world_position(from_position, true)
		var path_points: Array[Vector2] = []
		for chain_event: Dictionary in chain:
			var chain_payload: Dictionary = _event_payload(chain_event)
			var segment_from: Vector2 = _world_point(chain_payload.get("from", {}), from_position)
			var segment_to: Vector2 = _world_point(chain_payload.get("to", {}), to_position)
			for point: Vector2 in _movement_path_points(chain_payload, segment_from, segment_to):
				_append_unique_path_point(path_points, point)
		if path_points.size() > 2:
			combatant.move_along_world_path(path_points, start_ms, duration_ms)
		else:
			combatant.move_to_world_position(to_position, start_ms, duration_ms)
		if _experimental_traversal_enabled:
			for chain_event: Dictionary in chain:
				var segment_payload: Dictionary = _event_payload(chain_event)
				if bool(ReplayCompatibilityScript.validate_experimental_traversal_move(segment_payload).get("ok", false)):
					combatant.track_traversal_segment(segment_payload, start_ms, duration_ms)
		combatant.set_facing(facing)


func rebuild_projectile_visuals(events: Array, applied_event_count: int) -> void:
	if _projectile_layer == null or not _projectile_layer.has_method("reconstruct_from_timeline"):
		return
	_projectile_layer.call("reconstruct_from_timeline", events, applied_event_count, _current_time_ms)


static func is_presentation_diagnostic(event: Dictionary) -> bool:
	# An optional AoE payload has presentation effects even on a deferred type.
	var payload: Variant = event.get("payload", {})
	return str(event.get("event_type", "")).to_upper() == "DECISION_BLOCKED" and payload is Dictionary and str(payload.get("aoe_shape", "")).is_empty()


func apply_event(event: Dictionary) -> void:
	var event_type: String = str(event.get("event_type", "")).to_upper()
	_current_tick = max(_current_tick, int(event.get("tick", _current_tick)))
	_current_time_ms = max(_current_time_ms, float(event.get("time_ms", _current_time_ms)))
	_battle_state["last_event_type"] = event_type
	_battle_state["phase"] = str(event.get("phase", _battle_state.get("phase", "ENGAGEMENT")))
	_presentation_focus.record_event(event)
	_presentation_focus_revision += 1
	# A combatant can turn toward the selected target without moving or
	# attacking. Even a blocked decision carries that actor's recorded facing.
	# Keep the fast path: no actors created, no animation, no repeated redraw.
	if event_type == "DECISION_BLOCKED" and event.get("facing_deg") != null:
		var turning: ReplayCombatantScript = _combatants_by_id.get(str(event.get("actor_combatant_id", "")))
		if turning != null and turning.facing_deg != int(event.facing_deg):
			turning.set_facing(int(event.facing_deg))
	if is_presentation_diagnostic(event):
		# No further combatant or overlay work. The controller synchronizes visual
		# time once after this playback frame or manual step. The event remains in
		# the authoritative timeline/last-event state, without repeated log spam.
		return
	_set_layer_time()

	match event_type:
		"BATTLE_STARTED":
			_apply_battle_started(event)
		"SPAWN":
			_apply_spawn(event)
		"MOVE":
			_apply_move(event)
		"TRAVERSAL_START":
			var traversal_actor: ReplayCombatantScript = _ensure_combatant(str(event.get("actor_combatant_id", "")))
			var traversal_check: Dictionary = ReplayCompatibilityScript.validate_experimental_traversal(event_type, _event_payload(event))
			if _experimental_traversal_enabled and traversal_actor != null and bool(traversal_check.get("ok", false)):
				traversal_actor.begin_traversal(_event_payload(event), _tick_duration_ms)
		"TRAVERSAL_LANDED", "TRAVERSAL_INTERRUPTED":
			var traversal_actor: ReplayCombatantScript = _ensure_combatant(str(event.get("actor_combatant_id", "")))
			var traversal_check: Dictionary = ReplayCompatibilityScript.validate_experimental_traversal(event_type, _event_payload(event))
			if _experimental_traversal_enabled and traversal_actor != null and bool(traversal_check.get("ok", false)):
				traversal_actor.finish_traversal(_event_payload(event), _tick_duration_ms, event_type == "TRAVERSAL_INTERRUPTED")
		"STOP":
			_apply_stop(event)
		"ATTACK_START", "BASIC_ATTACK_START":
			_apply_attack_start(event)
		"ATTACK":
			_apply_attack(event)
		"KNOCKDOWN", "DOWNED", "GET_UP_START", "GET_UP_COMPLETE":
			_apply_knockdown(event)
		"GUARD_ENTER", "GUARD_EXIT", "BLOCK", "PERFECT_BLOCK", "POSTURE_DAMAGE", "POSTURE_RECOVERED", "GUARD_BREAK":
			_apply_defense(event)
		"ATTACK_CANCELLED":
			var actor: ReplayCombatantScript = _ensure_combatant(str(event.get("actor_combatant_id", "")))
			if actor != null:
				var cancelled: Dictionary = _event_payload(event)
				if cancelled.get("reason") == "parried":
					_cancelled_attack_actions["%s:%s" % [event.get("actor_combatant_id"), cancelled.get("active_tick")]] = true
					var cancel_timing := _event_timing(event)
					cancel_timing["interrupt"] = true
					actor.play_timed_replay_action("parry_deflected", cancel_timing)
					actor.set_current_action("parry_deflected")
				else:
					actor.play_timed_replay_action("idle", {"interrupt": true})
					actor.set_current_action("interrupted")
		"PARRY_START", "PARRY", "PARRY_FAILED":
			var defender: ReplayCombatantScript = _ensure_combatant(str(event.get("actor_combatant_id", "")))
			if defender != null and not defender.is_dead:
				var parry: Dictionary = _event_payload(event)
				defender.parry_active_until_tick = int(parry.get("parry_active_until_tick", 0))
				defender.parry_recovery_until_tick = int(parry.get("defender_recovery_until_tick", parry.get("recovery_until_tick", 0)))
				defender.play_timed_replay_action(str(parry.get("animation_hint", "idle")), _event_timing(event))
				defender.set_current_action(str(parry.get("animation_hint", "idle")))
		"WALL_IMPACT":
			pass # Diagnostic only; MOVE already owns the final position.
		"HIT_REACTION":
			_apply_hit_reaction(event)
		"TRAUMA_CHANGED", "INJURY_APPLIED", "INJURY_WORSENED":
			var injured: ReplayCombatantScript = _resolve_target(event)
			if injured != null:
				injured.apply_trauma_state(_event_payload(event), str(event.get("event_type")) != "TRAUMA_CHANGED")
		"DAMAGE":
			_apply_damage(event)
		"PHASE_CHANGED":
			var phase_payload := _event_payload(event)
			if str(phase_payload.get("content_revision", "")) == "mvp-vault-warden-r2" and phase_payload.has("warden_phase"):
				var phase_actor: ReplayCombatantScript = _ensure_combatant(str(event.get("actor_combatant_id", "")))
				if phase_actor != null:
					phase_actor.set_warden_phase(int(phase_payload["warden_phase"]), _event_time_ms(event))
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
		"PROJECTILE_BLOCKED":
			_apply_projectile_blocked(event)
		"TARGET_LOCKED":
			_apply_target_locked(event)
		"TARGET_SPOTTED", "TARGET_REVEALED":
			_apply_target_spotted(event)
		"TARGET_LOST":
			_apply_target_lost(event)
		"TERRAIN_ENTERED", "TERRAIN_EXITED":
			_apply_terrain_zone_event(event)
		"STAMINA_SPENT", "STAMINA_EXHAUSTED":
			_apply_stamina_spent(event)
		"STAMINA_RESTORED", "STAMINA_RECOVERED":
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
	var profile_refresh_start := Time.get_ticks_usec() if _profile_replay else 0
	if _batching_playback_frame:
		# Animation locks, traversal and locomotion consult each actor's logical
		# replay clock during the next event. Advance it at the same event boundary
		# as the ordinary layout path, including actors not mentioned by this event.
		for combatant_id in _combatants_by_id.keys():
			var combatant: ReplayCombatantScript = _combatants_by_id[combatant_id] as ReplayCombatantScript
			combatant.set_debug_tick(_current_tick)
			combatant.set_3d_replay_time(_current_time_ms)
		var profile_focus_start := Time.get_ticks_usec() if _profile_replay else 0
		if _profile_replay:
			_profile_actor_clock_us += profile_focus_start - profile_refresh_start
		# Preserve tick-based focus dwell while deferring 2D positioning,
		# marker/label projection and camera framing until the frame is drawn.
		get_presentation_focus_snapshot(false)
		if _profile_replay:
			_profile_focus_us += Time.get_ticks_usec() - profile_focus_start
	else:
		refresh_layouts()
	if _profile_replay:
		_profile_event_refresh_us += Time.get_ticks_usec() - profile_refresh_start


func set_presentation_batching(enabled: bool) -> void:
	_batching_presentation = enabled
	if not enabled:
		refresh_layouts()


func set_playback_frame_batching(enabled: bool) -> void:
	_batching_playback_frame = enabled
	for combatant: ReplayCombatantScript in _combatants_by_id.values():
		combatant.set_ui_batching(enabled)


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

	if _batching_presentation:
		# Preserve per-event visual time, projectile lifecycle and focus dwell.
		# Intermediate marker/label redraws cannot be seen during a sync seek.
		get_presentation_focus_snapshot()
	else:
		_refresh_target_markers()
		_refresh_presentation_labels()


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


func get_all_combatant_snapshots() -> Array[Dictionary]:
	var snapshots: Array[Dictionary] = []
	for combatant_id: Variant in _combatants_by_id.keys():
		var combatant: ReplayCombatantScript = _combatants_by_id[combatant_id] as ReplayCombatantScript
		if combatant == null or not is_instance_valid(combatant):
			continue
		combatant.set_debug_tick(_current_tick)
		snapshots.append(combatant.get_debug_snapshot())
	snapshots.sort_custom(func(a: Dictionary, b: Dictionary) -> bool:
		var team_a: String = str(a.get("team_id", ""))
		var team_b: String = str(b.get("team_id", ""))
		if team_a == team_b:
			return str(a.get("combatant_id", "")) < str(b.get("combatant_id", ""))
		return team_a < team_b
	)
	return snapshots


func get_presentation_bounds_world() -> Array:
	var bounds: Array = []
	var fallback_bounds: Array = []
	for combatant_id: Variant in _combatants_by_id.keys():
		var combatant: ReplayCombatantScript = _combatants_by_id[combatant_id] as ReplayCombatantScript
		if combatant == null or not combatant.has_method("get_3d_visual"):
			continue
		var visual: Variant = combatant.call("get_3d_visual")
		if visual != null and is_instance_valid(visual) and visual.has_method("get_visual_bounds_world"):
			var value: Variant = visual.call("get_visual_bounds_world")
			if value is AABB:
				fallback_bounds.append(value)
				var snapshot: Dictionary = combatant.get_debug_snapshot()
				if not bool(snapshot.get("is_dead", false)):
					bounds.append(value)
	# If every participant is terminal, retain a useful final frame rather than
	# returning an empty camera input.
	return bounds if not bounds.is_empty() else fallback_bounds


func get_presentation_focus_bounds_world() -> Dictionary:
	var focus := get_presentation_focus_snapshot()
	var wanted: Array = focus.get("focus_ids", []) as Array
	var focused_bounds: Array = []
	var all_bounds: Array = []
	var living_bounds: Array = []
	for combatant_id: Variant in _combatants_by_id.keys():
		var combatant: ReplayCombatantScript = _combatants_by_id[combatant_id] as ReplayCombatantScript
		if combatant == null or not combatant.has_method("get_3d_visual"):
			continue
		var visual: Variant = combatant.call("get_3d_visual")
		if visual == null or not is_instance_valid(visual) or not visual.has_method("get_visual_bounds_world"):
			continue
		var value: Variant = visual.call("get_visual_bounds_world")
		if value is AABB:
			all_bounds.append(value)
			if not combatant.is_dead:
				living_bounds.append(value)
			if wanted.has(str(combatant_id)):
				focused_bounds.append(value)
	if focused_bounds.is_empty():
		focused_bounds = all_bounds
	return {"focus": focus, "bounds": focused_bounds, "fallback_bounds": all_bounds, "living_bounds": living_bounds}


func get_presentation_focus_snapshot(copy_result: bool = true) -> Dictionary:
	# The event loop only advances focus policy and discards the result. Avoid
	# copying its full activity history there; public callers keep owned copies.
	if _cached_focus_revision == _presentation_focus_revision and not _cached_focus_snapshot.is_empty():
		return _cached_focus_snapshot.duplicate(true) if copy_result else _cached_focus_snapshot
	# During playback batching, apply_event has already synchronized every
	# actor's debug tick before this focus update. The focus policy needs only
	# a small subset of the full, deeply copied debug snapshots; do not build
	# those large snapshots again for every intermediate event. Manual steps,
	# seek and non-batched calls retain the ordinary full-snapshot path.
	var focus_inputs := _get_batched_focus_inputs() if _batching_playback_frame else get_all_combatant_snapshots()
	_cached_focus_snapshot = _presentation_focus.select_focus(focus_inputs, _current_tick)
	_cached_focus_revision = _presentation_focus_revision
	return _cached_focus_snapshot.duplicate(true) if copy_result else _cached_focus_snapshot


func _get_batched_focus_inputs() -> Array[Dictionary]:
	var inputs: Array[Dictionary] = []
	for combatant_id: Variant in _combatants_by_id.keys():
		var combatant: ReplayCombatantScript = _combatants_by_id[combatant_id] as ReplayCombatantScript
		if combatant == null or not is_instance_valid(combatant):
			continue
		inputs.append({"combatant_id": combatant.combatant_id, "team_id": combatant.team_id,
			"position_x_cm": int(combatant.position_cm.x), "position_z_cm": int(combatant.position_cm.y),
			"is_dead": combatant.is_dead, "state": combatant.runtime_state, "current_action": combatant.current_action})
	# Keep the same input order as get_all_combatant_snapshots, even though the
	# current focus selector also sorts its live actors by ID.
	inputs.sort_custom(func(a: Dictionary, b: Dictionary) -> bool:
		var team_a: String = str(a.get("team_id", ""))
		var team_b: String = str(b.get("team_id", ""))
		if team_a == team_b:
			return str(a.get("combatant_id", "")) < str(b.get("combatant_id", ""))
		return team_a < team_b
	)
	return inputs


func get_presentation_label_layout_snapshot() -> Dictionary:
	return _last_presentation_labels.duplicate(true)


func rebuild_presentation_focus(events: Array, applied_count: int) -> void:
	# Checkpoint restore skips historical event application for gameplay state;
	# rebuild only the presentation history so camera focus is seek-stable.
	_presentation_focus.reset()
	_presentation_focus_revision = 0
	_cached_focus_revision = -1
	_cached_focus_snapshot.clear()
	var limit: int = clamp(applied_count, 0, events.size())
	for index: int in range(limit):
		var event: Variant = events[index]
		if event is Dictionary:
			_presentation_focus.record_event(event as Dictionary)
			_presentation_focus_revision += 1


func _refresh_presentation_labels() -> void:
	if _arena_3d == null or not is_instance_valid(_arena_3d):
		return
	var focus: Dictionary = get_presentation_focus_snapshot()
	var focus_ids: Array = focus.get("focus_ids", []) as Array
	var mode := str(focus.get("mode", "TACTICAL_OVERVIEW"))
	var max_labels := 0
	var labels_enabled: bool = _arena_3d.has_method("are_presentation_labels_visible") and bool(_arena_3d.call("are_presentation_labels_visible"))
	if labels_enabled:
		match mode:
			"ACTION_FOCUS": max_labels = 2
			"ACTIVE_CLUSTER": max_labels = 4
			"LAST_SURVIVOR": max_labels = 1
			_: max_labels = 2
	var entries: Array = []
	var visible_ids: Array[String] = []
	for id_value: Variant in focus_ids:
		var id := str(id_value)
		if id == "" or not _combatants_by_id.has(id) or visible_ids.size() >= max_labels:
			continue
		var combatant: ReplayCombatantScript = _combatants_by_id[id] as ReplayCombatantScript
		var visual: Variant = combatant.get_3d_visual() if combatant != null else null
		if visual == null or not is_instance_valid(visual):
			continue
		var anchor := Vector2.ZERO
		if _arena_3d.has_method("project_presentation_label_anchor"):
			anchor = _arena_3d.call("project_presentation_label_anchor", visual)
		entries.append({
			"id": id,
			"anchor": anchor,
			"size": Vector2(150, 34),
			"priority": 100 - visible_ids.size(),
			"depth": float(visible_ids.size()),
		})
		visible_ids.append(id)
	var viewport := Rect2(Vector2.ZERO, Vector2(900, 620))
	if _arena_3d.has_method("get_presentation_viewport_rect"):
		viewport = _arena_3d.call("get_presentation_viewport_rect")
	var result: Dictionary = _presentation_label_layout.layout(entries, viewport, _last_presentation_labels)
	for combatant_id: Variant in _combatants_by_id.keys():
		var combatant: ReplayCombatantScript = _combatants_by_id[combatant_id] as ReplayCombatantScript
		if combatant == null:
			continue
		var visual: Variant = combatant.get_3d_visual()
		if visual == null or not is_instance_valid(visual):
			continue
		var id := str(combatant_id)
		var placement: Dictionary = result.get("placements", {}).get(id, {}) as Dictionary
		var shown: bool = not placement.is_empty() and not (result.get("hidden_ids", []) as Array).has(id)
		if visual.has_method("set_presentation_label_visible"):
			visual.call("set_presentation_label_visible", shown)
		if shown and visual.has_method("set_presentation_label_screen_offset"):
			var offset: Vector2 = placement.get("offset", Vector2.ZERO)
			offset = Vector2(clamp(offset.x, -170.0, 170.0), clamp(offset.y, -80.0, 80.0))
			placement["offset"] = offset
			(result["placements"] as Dictionary)[id] = placement
			visual.call("set_presentation_label_screen_offset", offset)
	_last_presentation_labels = result.duplicate(true)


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
	for key in ["anatomy_version", "zone_order", "zone_trauma", "injuries"]:
		if payload.has(key):
			fallback_data[key] = payload[key]
	var existed: bool = _combatants_by_id.has(combatant_id)
	var combatant: ReplayCombatantScript = _ensure_combatant(combatant_id, fallback_data)
	if combatant == null:
		return
	if payload.get("anatomy_version", 1) == 2:
		combatant.restore_anatomy_state(payload)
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
	var moved_distance_cm: float = from_position.distance_to(to_position)
	var movement_reason: String = str(payload.get("movement_reason", payload.get("movement_state", "engage")))
	combatant.set_locomotion_forced(movement_reason == "forced_knockback" or str(payload.get("movement_intent", "")) == "forced")
	var path_points: Array[Vector2] = _movement_path_points(payload, from_position, to_position)
	# Multiple authoritative displacements can share a tick (e.g. pursuit and
	# knockback). Preserve each legal segment instead of snapping to the second
	# origin or interpolating a direct shortcut through a corner.
	if combatant._move_end_time_ms > combatant._move_start_time_ms and is_equal_approx(combatant._move_start_time_ms, event_time_ms) and combatant.position_cm == from_position:
		var combined: Array[Vector2] = combatant._move_path_points_cm.duplicate()
		if combined.is_empty():
			combined = [combatant._move_start_cm, combatant._move_end_cm]
		for point: Vector2 in path_points:
			_append_unique_path_point(combined, point)
		path_points = combined
	else:
		combatant.snap_to_world_position(from_position, true)
	if path_points.size() > 2:
		combatant.move_along_world_path(path_points, event_time_ms, duration_ms)
	else:
		combatant.move_to_world_position(to_position, event_time_ms, duration_ms)
	if _experimental_traversal_enabled and bool(ReplayCompatibilityScript.validate_experimental_traversal_move(payload).get("ok", false)):
		combatant.track_traversal_segment(payload, event_time_ms, duration_ms)
	combatant.set_facing(int(event.get("facing_deg", combatant.facing_deg)))
	combatant.set_runtime_state("moving" if moved_distance_cm > 2.0 else "active")
	var target_id: String = _primary_target_id(event)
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
	if moved_distance_cm <= 2.0:
		combatant.return_to_idle_if_free()


func _apply_stop(event: Dictionary) -> void:
	var combatant: ReplayCombatantScript = _ensure_combatant(str(event.get("actor_combatant_id", "")))
	if combatant == null:
		return
	_apply_optional_position(event, combatant)
	combatant.set_runtime_state("active")
	combatant.set_current_action("stop")
	combatant.return_to_idle_if_free()


func _apply_attack_start(event: Dictionary) -> void:
	var payload: Dictionary = _event_payload(event)
	var attacker: ReplayCombatantScript = _ensure_combatant(str(event.get("actor_combatant_id", "")))
	if attacker == null:
		return
	# Authoritative metadata only; the client never schedules a continuation.
	attacker.chain_depth = int(payload.get("chain_depth", 0))
	attacker.initiative_until_tick = int(payload.get("initiative_until_tick", 0))
	attacker.initiative_reason = str(payload.get("initiative_reason") if payload.get("initiative_reason") != null else "")
	var target_id: String = _primary_target_id(event)
	_face_target_if_known(attacker, target_id)
	_play_attack_event_action(attacker, event, "basic_attack")
	attacker.pulse_attack(_event_time_ms(event))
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
	_play_attack_event_action(attacker, event, "basic_attack")
	attacker.pulse_attack(_event_time_ms(event))
	attacker.set_runtime_state("active")
	attacker.set_current_target_id(target_id)
	attacker.set_current_action("%s -> %s" % [
		str(payload.get("attack_type", "attack")),
		target_id if target_id != "" else "?",
	])
	_apply_optional_position(event, attacker)


func _apply_defense(event: Dictionary) -> void:
	var target: ReplayCombatantScript = _resolve_target(event)
	if target == null or target.is_dead:
		return
	var payload: Dictionary = _event_payload(event)
	var kind: String = str(event.get("event_type", ""))
	if kind == "GUARD_ENTER":
		target.set_guard_active(true)
	elif kind in ["GUARD_EXIT", "GUARD_BREAK"]:
		target.set_guard_active(false)
	if kind in ["BLOCK", "PERFECT_BLOCK", "GUARD_BREAK"]:
		target.flash_effect("debuff" if kind == "GUARD_BREAK" else "buff", _event_time_ms(event))
	target.posture_current = float(payload.get("posture_after", payload.get("posture_current", target.posture_current)))
	target.posture_max = float(payload.get("posture_max", target.posture_max))
	target.guard_lockout_until_tick = int(payload.get("guard_lockout_until_tick", target.guard_lockout_until_tick))
	if kind not in ["POSTURE_DAMAGE", "POSTURE_RECOVERED"]:
		var timing: Dictionary = _event_timing(event)
		if kind not in ["GUARD_ENTER", "GUARD_EXIT"]:
			timing["duration_ms"] = int(payload.get("reaction_ticks", 2)) * _tick_duration_ms
		target.play_timed_replay_action(str(payload.get("animation_hint", "idle")), timing)
		target.set_current_action(kind.to_lower())


func _apply_knockdown(event: Dictionary) -> void:
	var target: ReplayCombatantScript = _resolve_target(event)
	if target == null or target.is_dead:
		return
	var kind: String = str(event.get("event_type", ""))
	if kind == "GET_UP_COMPLETE":
		target.set_knockdown_phase("")
		target.play_replay_action("idle")
	elif kind == "GET_UP_START":
		target.set_knockdown_phase("get_up")
		target.play_timed_replay_action("get_up", _event_timing(event))
	else:
		target.set_knockdown_phase("downed")
		if kind == "KNOCKDOWN":
			var payload: Dictionary = _event_payload(event)
			var timing: Dictionary = _event_timing(event)
			# Finish the fall before the authoritative get-up deadline, then hold.
			timing["duration_ms"] = min(400.0, max(1, int(payload.get("downed_until_tick", _current_tick + 1)) - _current_tick) * _tick_duration_ms)
			target.play_timed_replay_action(str(payload.get("animation_hint", "knockdown_back")), timing)


func _apply_hit_reaction(event: Dictionary) -> void:
	var target: ReplayCombatantScript = _resolve_target(event)
	var payload: Dictionary = _event_payload(event)
	if target == null or target.hp <= 0 or str(payload.get("reaction", "none")) == "none":
		return
	# Position is exclusively applied by canonical MOVE; this event is visual.
	var timing: Dictionary = _event_timing(event)
	timing["duration_ms"] = maxi(1, int(payload.get("hit_stagger_ticks", 0))) * _tick_duration_ms
	var action: String = str(payload.get("animation_hint", "hit_light"))
	if payload.get("defense_modifiers", {}).is_empty() and action in ["hit_light", "hit_medium"]:
		action = {"HEAD": "hit_head", "TORSO": "hit_body", "ARMS": "hit_arm", "LEFT_ARM": "hit_arm", "RIGHT_ARM": "hit_arm", "LEGS": "hit_leg", "LEFT_LEG": "hit_leg", "RIGHT_LEG": "hit_leg"}.get(str(payload.get("hit_zone", "")), action)
	target.play_timed_replay_action(action, timing)


func _apply_damage(event: Dictionary) -> void:
	var payload: Dictionary = _event_payload(event)
	var target: ReplayCombatantScript = _resolve_target(event)
	if target == null:
		_emit_debug("[CombatReplay] DAMAGE event missing target_id.")
		return

	if payload.has("hit_zone"):
		target.last_hit_zone = str(payload["hit_zone"])
	var remaining_hp: Variant = payload.get("remaining_hp", payload.get("resulting_hp", null))
	if remaining_hp == null:
		var amount: int = int(payload.get("amount", 0))
		target.set_hp(target.hp - amount)
	else:
		target.set_hp(int(remaining_hp))
	var warden_modifier: Variant = payload.get("warden_modifier")
	if target.hp > 0 and warden_modifier is Dictionary and str(warden_modifier.get("reason", "")) == "stone_plates":
		target.show_warden_plate_glint(_event_time_ms(event))
	var blocked: bool = str(payload.get("outcome", "hit")) in ["block", "perfect_block"]
	if blocked:
		target.flash_effect("buff", _event_time_ms(event))
	else:
		target.flash_damage(_event_time_ms(event))
	if not blocked and not bool(payload.get("has_hit_reaction", false)):
		if bool(payload.get("knockback", false)) or bool(payload.get("is_crit", payload.get("is_critical", false))):
			target.play_timed_replay_action("knockback", _event_timing(event))
		elif str(payload.get("hit_location", "")).to_lower() == "head":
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
		combatant.flash_damage(_event_time_ms(event))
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
	_play_attack_event_action(attacker, event, "basic_attack")
	attacker.pulse_attack(_event_time_ms(event))
	if target_id != "" and _combatants_by_id.has(target_id):
		var target: ReplayCombatantScript = _combatants_by_id[target_id] as ReplayCombatantScript
		target.set_current_action("missed by %s" % attacker.combatant_id)
		target.set_runtime_state("active")
	_battle_state["last_event_payload"] = payload.duplicate(true)


func _apply_dodge(event: Dictionary) -> void:
	var payload: Dictionary = _event_payload(event)
	var attacker: ReplayCombatantScript = _ensure_combatant(str(event.get("actor_combatant_id", "")))
	var target: ReplayCombatantScript = _resolve_target(event)
	var target_id: String = _primary_target_id(event)
	if attacker != null:
		_face_target_if_known(attacker, target_id)
		attacker.set_current_target_id(target_id)
		attacker.set_current_action("dodged by %s" % (target_id if target_id != "" else "?"))
	if target != null:
		target.set_current_action("dodge")
		target.set_runtime_state("active")
		target.play_timed_replay_action("dodge", _event_timing(event))
		_apply_optional_position(event, target)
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
	target.flash_heal(_event_time_ms(event))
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
	if caster.is_warden_v2():
		caster.set_3d_replay_time(_current_time_ms)
	if caster.is_warden_v2() and payload.has("committed_facing_deg") and str(payload.get("warden_action", "")) in ["vault_breaker", "stone_sweep", "fault_slam"]:
		caster.set_facing(int(payload["committed_facing_deg"]))
	else:
		_face_target_if_known(caster, target_id)
	_play_event_action(caster, event, "cast")
	_set_warden_telegraph(caster, event)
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
	var is_warden: bool = caster.is_warden_v2() and str(payload.get("warden_action", "")) in ["vault_breaker", "stone_sweep", "fault_slam"]
	if not is_warden:
		_face_target_if_known(caster, target_id)
		_play_event_action(caster, event, "cast_release")
	caster.pulse_attack(_event_time_ms(event))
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
	caster.return_to_idle_if_free()


func _apply_skill_interrupted(event: Dictionary) -> void:
	var payload: Dictionary = event.get("payload", {})
	var caster: ReplayCombatantScript = _ensure_combatant(str(event.get("actor_combatant_id", "")))
	if caster == null:
		return
	if caster.is_warden_v2():
		caster.play_timed_replay_action("idle", {"interrupt": true})
	caster.set_runtime_state("controlled")
	caster.set_current_action("interrupt %s" % str(payload.get("interrupted_by_control", payload.get("reason", "interrupt"))))
	if payload.has("interrupted_by_control"):
		caster.set_current_control_state(str(payload.get("interrupted_by_control", "none")))
	caster.flash_effect("control", _event_time_ms(event))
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
	attacker.pulse_attack(_event_time_ms(event))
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


func _apply_projectile_blocked(event: Dictionary) -> void:
	var payload: Dictionary = event.get("payload", {})
	if _projectile_layer != null and _projectile_layer.has_method("blocked_projectile"):
		_projectile_layer.call("blocked_projectile", event)
	var target_id: String = str(payload.get("target_id", _primary_target_id(event)))
	if target_id != "" and _combatants_by_id.has(target_id):
		var target: ReplayCombatantScript = _combatants_by_id[target_id] as ReplayCombatantScript
		if target != null:
			target.set_current_action("blocked projectile %s" % str(payload.get("projectile_id", "projectile")))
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
	elif payload.has("after"):
		# Fractional authoritative regeneration must be projected from its final
		# value. Adding int(amount) loses every sub-unit tick and diverges from
		# checkpoint restoration (e.g. 0.596 -> 1.424 -> 2.252).
		combatant.stamina = max(0, int(payload.get("after", combatant.stamina)))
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
	if target.is_warden_v2() and payload.get("warden_status") == "core_exposed":
		if payload.has("start_tick") and payload.has("expires_at_tick"):
			target.set_warden_exposure(float(payload["start_tick"]) * _tick_duration_ms, float(payload["expires_at_tick"]) * _tick_duration_ms)
		# This bounded status has no generic effect instance/expiry event. Do not
		# add an immortal generic buff row to the replay UI.
		return

	var effect_data: Dictionary = {
		"effect_instance_id": str(payload.get("effect_instance_id", _effect_key(payload, event))),
		"effect_type": str(payload.get("effect_type", effect_category)),
		"effect_target": str(payload.get("effect_target", "")),
		"effect_category": effect_category,
		"hit_zone": str(payload.get("hit_zone", "")),
		"localized_effect": str(payload.get("localized_effect", "")),
		"guard_posture_received_pct": payload.get("guard_posture_received_pct", 0.0),
		"stagger_received_pct": payload.get("stagger_received_pct", 0.0),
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
	target.flash_effect(effect_category, _event_time_ms(event))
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
	# KILL carries the killer's facing, not the victim's. Recomputing it
	# from animation positions loses the server angle (e.g. 353 becomes -7).
	if event.get("facing_deg") != null:
		killer.set_facing(int(event.facing_deg))
	else:
		_face_target_if_known(killer, victim_id)
	killer.set_current_action("kill -> %s" % (victim_id if victim_id != "" else "?"))
	killer.set_runtime_state("active")
	_play_attack_event_action(killer, event, "basic_attack")
	killer.pulse_attack(_event_time_ms(event))


func _apply_battle_ended(event: Dictionary) -> void:
	var payload: Dictionary = event.get("payload", {})
	_battle_state["ended"] = true
	_battle_state["winner_team"] = payload.get("winner_team") if _raid_profile else str(payload.get("winner_team", ""))
	_battle_state["end_reason"] = str(payload.get("end_reason", ""))
	if payload.get("final_state_available") == false:
		_battle_state["final_state_available"] = false
		_battle_state["final_state_status"] = str(payload.get("final_state_status", "UNAVAILABLE"))
		_battle_state["verified_prefix_only"] = true
	_battle_state["phase"] = str(event.get("phase", "ENDED"))
	if _projectile_layer != null and _projectile_layer.has_method("reset"):
		_projectile_layer.call("reset")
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
	# The 2D combatant cards are a developer inspector, not production Replay
	# labels.  Keep them opt-in so a 5v5 frame cannot stack ten verbose cards;
	# the dedicated team health HUD remains available.
	combatant.visible = OS.get_environment("ARENA_REPLAY_DEBUG_LABELS") == "1"
	combatant.selected.connect(_on_combatant_selected)
	if _combatant_container != null:
		_combatant_container.add_child(combatant)
	var visual_3d: ReplayCombatant3DScript = _create_combatant_visual_3d(combatant_id)
	if visual_3d != null:
		combatant.bind_3d_visual(visual_3d)
	combatant.set_ui_batching(_batching_playback_frame)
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
	var initial_snapshot: Dictionary = _as_dictionary(_participants_by_id.get(combatant_id, {}))
	if visual.has_method("set_initial_snapshot"):
		visual.call("set_initial_snapshot", initial_snapshot)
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
	var localized: String = str(effect_data.get("localized_effect", ""))
	if localized != "":
		return {"HEAD_HIT": "Head impact", "ARM_HIT": "Guard weakened", "LEG_HIT": "Movement slowed"}.get(localized, localized)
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
	if layer == _projectile_layer and layer.has_method("set_target_position_provider"):
		layer.call("set_target_position_provider", Callable(self, "_projectile_target_position"))


func _reset_layers() -> void:
	if _projectile_layer != null:
		if _projectile_layer.has_method("configure"):
			_projectile_layer.call("configure", _arena_surface, _arena_3d)
		if _projectile_layer.has_method("set_target_position_provider"):
			_projectile_layer.call("set_target_position_provider", Callable(self, "_projectile_target_position"))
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
		"impact_position": payload.get("impact_position", payload.get("target_point", {})),
		"blocked_obstacle_id": str(payload.get("blocked_by_obstacle_id", "")),
		"visual_mode_hint": str(payload.get("trajectory_type", payload.get("projectile_trajectory", ""))),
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
	if combatant.is_warden_v2():
		combatant.set_3d_replay_time(_current_time_ms)
	if combatant.is_warden_special_locked():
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


func _projectile_target_position(combatant_id: String, replay_time_ms: float) -> Variant:
	if combatant_id == "" or not _combatants_by_id.has(combatant_id):
		return null
	var combatant: ReplayCombatantScript = _combatants_by_id[combatant_id] as ReplayCombatantScript
	if combatant == null:
		return null
	return combatant.get_render_position_cm(max(0.0, replay_time_ms))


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
	if payload.has("recovery_until_tick") and payload.has("active_tick"):
		timing["duration_ms"] = maxi(1, int(payload["recovery_until_tick"]) - int(event.get("tick", 0))) * _tick_duration_ms
		if str(payload.get("warden_action", "")) in ["stone_fist", "vault_breaker", "stone_sweep", "fault_slam"]:
			timing["impact_time_ms"] = float(timing["event_time_ms"]) + maxi(0, int(payload["active_tick"]) - int(event.get("tick", 0))) * _tick_duration_ms
		elif _arena_3d != null and _arena_3d.has_method("is_arena_broadcast") and _arena_3d.call("is_arena_broadcast") and str(payload.get("attack_type", "")) == "basic":
			# The server owns every deadline. Only a PvP clip's pose is moved.
			timing["arena_contact_ms"] = int(payload["active_tick"]) * _tick_duration_ms
		timing.erase("effective_attack_interval_ticks")
	elif bool(payload.get("counter", false)) and payload.has("recovery_ticks"):
		timing["duration_ms"] = maxi(1, int(payload["recovery_ticks"])) * _tick_duration_ms
		timing.erase("effective_attack_interval_ticks")
	return timing


func _set_warden_telegraph(caster: ReplayCombatantScript, event: Dictionary) -> void:
	if not caster.is_warden_v2():
		return
	var payload := _event_payload(event)
	var key := str(payload.get("warden_action", ""))
	if key not in ["stone_sweep", "fault_slam"] or not payload.has("active_tick"):
		return
	var geometry: Variant = payload.get("warden_geometry")
	if not (geometry is Dictionary) or geometry.get("distance_convention") != "round_to_even_center_cm":
		return
	var expected_shape := "cone" if key == "stone_sweep" else "circle"
	if geometry.get("shape") != expected_shape or not geometry.has("facing_deg") or not geometry.has("radius_cm"):
		return
	if key == "stone_sweep" and float(geometry.get("angle_deg", 0)) != 120.0:
		return
	var origin: Variant = geometry.get("origin")
	if not (origin is Array) or origin.size() != 2:
		return
	var radius_m := float(geometry["radius_cm"]) / 100.0
	var timing := _event_timing(event)
	var logical := "warden_sweep" if key == "stone_sweep" else "warden_slam"
	caster.set_warden_telegraph(logical, Vector2(float(origin[0]), float(origin[1])), float(geometry["facing_deg"]), radius_m, float(timing["event_time_ms"]), float(timing.get("impact_time_ms", timing["event_time_ms"])))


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


func _play_attack_event_action(
	combatant: ReplayCombatantScript,
	event: Dictionary,
	fallback_action: String,
) -> void:
	if combatant == null:
		return
	# Per-victim ATTACK rows are resolutions of the committed special, not new
	# strikes, and must neither replace its pose nor reset its timeline.
	if combatant.is_warden_special_locked():
		return
	if not _should_play_attack_visual(event):
		return
	var payload: Dictionary = _event_payload(event)
	var payload_hint: String = str(payload.get("animation_hint", "")).strip_edges()
	if payload_hint != "":
		_log_unknown_attack_animation_hint_once(payload_hint)
		combatant.play_timed_replay_action(payload_hint, _event_timing(event))
		return
	var attack_variant: String = str(payload.get("attack_variant", "")).strip_edges().to_lower()
	match attack_variant:
		"jab", "basic_jab":
			combatant.play_timed_replay_action("basic_jab", _event_timing(event))
			return
		"cross", "basic_cross":
			combatant.play_timed_replay_action("basic_cross", _event_timing(event))
			return
		"hook", "basic_hook":
			combatant.play_timed_replay_action("basic_hook", _event_timing(event))
			return
		"heavy", "basic_heavy":
			combatant.play_timed_replay_action("basic_heavy", _event_timing(event))
			return
		"tired_light", "basic_tired_light":
			combatant.play_timed_replay_action("basic_tired_light", _event_timing(event))
			return
		"counter_punch":
			combatant.play_timed_replay_action("counter_punch", _event_timing(event))
			return
	combatant.play_timed_replay_action(_animation_hint(event, fallback_action), _event_timing(event))


func _should_play_attack_visual(event: Dictionary) -> bool:
	var actor_id := str(event.get("actor_combatant_id", "")).strip_edges()
	if actor_id == "":
		return true
	var payload := _event_payload(event)
	if _cancelled_attack_actions.has("%s:%s" % [actor_id, payload.get("active_tick")]):
		return false
	var target_id := _primary_target_id(event)
	var attack_type := str(payload.get("attack_type", payload.get("skill_code", "attack"))).strip_edges().to_lower()
	var tick := int(event.get("tick", 0))
	var explicit_id := str(payload.get("action_id", payload.get("attack_id", payload.get("correlation_id", "")))).strip_edges()
	var key := explicit_id if explicit_id != "" else "%s|%s|%s" % [actor_id, target_id, attack_type]
	var phased: bool = payload.has("active_tick")
	if phased:
		key += "|active:%d" % int(payload["active_tick"])
	var previous: Dictionary = _recent_attack_actions.get(key, {}) as Dictionary
	var previous_tick := int(previous.get("tick", -1000000))
	var event_type := str(event.get("event_type", "")).to_upper()
	# BASIC_ATTACK_START/ATTACK_START/ATTACK/MISS/DODGE are lifecycle rows for
	# one authoritative action.  The start row owns the one-shot visual; later
	# rows may update state but must not restart it.
	if not previous.is_empty() and (phased or tick <= previous_tick + 2) and event_type in ["ATTACK_START", "BASIC_ATTACK_START", "ATTACK", "MISS", "DODGE"]:
		return false
	_recent_attack_actions[key] = {"tick": tick, "event_type": event_type}
	# Keep the dictionary bounded during long replays.
	if _recent_attack_actions.size() > 256:
		var stale_keys: Array[String] = []
		for stored_key: Variant in _recent_attack_actions.keys():
			var row: Dictionary = _recent_attack_actions[stored_key] as Dictionary
			if tick - int(row.get("tick", tick)) > 120:
				stale_keys.append(str(stored_key))
		for stale_key: String in stale_keys:
			_recent_attack_actions.erase(stale_key)
	return true


func _log_unknown_attack_animation_hint_once(animation_hint: String) -> void:
	var key: String = animation_hint.strip_edges().to_lower()
	if key == "" or _KNOWN_ATTACK_ANIMATION_HINTS.has(key):
		return
	if _unknown_animation_hint_logs.has(key):
		return
	_unknown_animation_hint_logs[key] = true
	print("[CombatReplay] Unknown attack animation_hint=%s; mapper fallback may be used." % animation_hint)


func _world_point(raw_point: Variant, fallback: Vector2) -> Vector2:
	if raw_point is Dictionary:
		var point: Dictionary = raw_point
		if point.has("x") and point.has("z"):
			return Vector2(float(_coerce_int(point.get("x", 0))), float(_coerce_int(point.get("z", 0))))
	return fallback


func _movement_path_points(payload: Dictionary, from_position: Vector2, to_position: Vector2) -> Array[Vector2]:
	var points: Array[Vector2] = []
	_append_unique_path_point(points, from_position)
	# New arena MOVE rows contain a server-validated swept segment. Waypoints
	# describe the future plan, not a trajectory traversed during this tick.
	# Historical arenas retain their existing presentation contract.
	if _validated_segment_arena:
		_append_unique_path_point(points, to_position)
		return points
	var move_distance_cm: float = from_position.distance_to(to_position)
	var raw_waypoints: Variant = payload.get("path_waypoints", [])
	if raw_waypoints is Array:
		var waypoints: Array = raw_waypoints
		for raw_waypoint: Variant in waypoints:
			var waypoint: Vector2 = _path_waypoint(raw_waypoint, from_position)
			if waypoint == from_position:
				continue
			var distance_from_start: float = from_position.distance_to(waypoint)
			if distance_from_start < move_distance_cm - 1.0 or waypoint.distance_to(to_position) <= 2.0:
				_append_unique_path_point(points, waypoint)
	_append_unique_path_point(points, to_position)
	return points


func _path_waypoint(raw_waypoint: Variant, fallback: Vector2) -> Vector2:
	if raw_waypoint is Dictionary:
		var waypoint: Dictionary = raw_waypoint
		if waypoint.has("position_cm"):
			return _path_waypoint(waypoint.get("position_cm", {}), fallback)
		if waypoint.has("x") and waypoint.has("z"):
			return Vector2(
				float(_coerce_int(waypoint.get("x", 0))),
				float(_coerce_int(waypoint.get("z", 0))),
			)
	return fallback


func _append_unique_path_point(points: Array[Vector2], point: Vector2) -> void:
	if points.is_empty() or points[points.size() - 1] != point:
		points.append(point)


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
