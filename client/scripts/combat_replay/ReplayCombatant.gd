extends Control

signal selected(combatant_id: String)

const _CARD_SIZE := Vector2(124.0, 84.0)
const _CONTROL_PRECEDENCE := {
	"stun": 5,
	"root": 4,
	"silence": 3,
	"fear": 2,
	"dominate": 1,
	"none": 0,
}
const _DEFAULT_MOVE_DURATION_MS := 180.0
const _BACKGROUND_NODE_NAME := "Background"
const _MARGIN_NODE_NAME := "Margin"
const _CONTENT_NODE_NAME := "Content"
const _NAME_LABEL_NODE_NAME := "NameLabel"
const _HP_BAR_NODE_NAME := "HpBar"
const _DETAIL_LABEL_NODE_NAME := "DetailLabel"

var combatant_id: String = ""
var hero_id: int = 0
var user_id: int = 0
var team_id: String = "?"
var display_name: String = ""
var hp: int = 1
var max_hp: int = 1
var stamina: int = 0
var position_cm: Vector2 = Vector2.ZERO
var facing_deg: int = 0
var runtime_state: String = "ready"
var current_control_state: String = "none"
var current_action: String = ""
var last_hit_zone: String = ""
const AnatomyContract := preload("res://scripts/combat_replay/ReplayAnatomyContract.gd")
var anatomy_version: int = 1
var zone_order: Array = AnatomyContract.LEGACY_ZONES.duplicate()
var zone_trauma: Dictionary = {"HEAD": 0.0, "TORSO": 0.0, "ARMS": 0.0, "LEGS": 0.0}
var injuries: Dictionary = {}
var chain_depth: int = 0
var initiative_until_tick: int = 0
var initiative_reason: String = ""
var parry_active_until_tick: int = 0
var parry_recovery_until_tick: int = 0
var current_target_id: String = ""
var last_movement_intent: String = ""
var last_movement_reason: String = ""
var last_movement_path_debug: Dictionary = {}
var active_zone_memberships: Dictionary = {}
var last_terrain_event: Dictionary = {}
var guard_active: bool = false
var guard_lockout_until_tick: int = 0
var posture_current: float = 100.0
var posture_max: float = 100.0
var knockdown_phase: String = ""
var is_dead: bool = false

var _active_effects_by_key: Dictionary = {}
var _cooldowns_until_tick: Dictionary = {}
var _is_selected: bool = false
var _is_target_marker: bool = false
var _incoming_target_count: int = 0
var _debug_current_tick: int = 0
var _display_position_cm: Vector2 = Vector2.ZERO
var _move_start_cm: Vector2 = Vector2.ZERO
var _move_end_cm: Vector2 = Vector2.ZERO
var _move_start_time_ms: float = 0.0
var _move_end_time_ms: float = 0.0
var _move_path_points_cm: Array[Vector2] = []
var _move_path_segment_start_times_ms: Array[float] = []
var _move_path_segment_end_times_ms: Array[float] = []
var _flash_color: Color = Color.TRANSPARENT
var _flash_alpha: float = 0.0
var _feedback_time_ms := 0.0
var _flash_started_ms := -1.0
var _flash_peak_alpha := 0.0
var _pulse_started_ms := -1.0
var _feedback_reduced_motion := false

var _background: ColorRect
var _name_label: Label
var _hp_bar: ProgressBar
var _detail_label: Label
var _missing_ui_warnings: Dictionary = {}
var _ui_build_failed: bool = false
var _visual_3d: Node
var _batch_ui_updates := false
var _ui_update_pending := false


func _ready() -> void:
	mouse_filter = Control.MOUSE_FILTER_STOP
	size = _CARD_SIZE
	custom_minimum_size = _CARD_SIZE
	_ui_build_failed = false
	_build_ui()
	_refresh_ui()


func bind_3d_visual(visual: Node) -> void:
	_visual_3d = visual
	_call_visual_3d("set_ui_batching", [_batch_ui_updates])
	_sync_3d_state()


func set_ui_batching(enabled: bool) -> void:
	_batch_ui_updates = enabled
	_call_visual_3d("set_ui_batching", [enabled])
	if not enabled and _ui_update_pending:
		_ui_update_pending = false
		_refresh_ui()


func get_3d_visual() -> Node:
	return _visual_3d


func configure_from_snapshot(snapshot: Dictionary) -> void:
	restore_anatomy_state(snapshot)
	last_hit_zone = ""
	combatant_id = str(snapshot.get("combatant_id", combatant_id))
	hero_id = int(snapshot.get("hero_id", hero_id))
	user_id = int(snapshot.get("user_id", user_id))
	team_id = str(snapshot.get("team_id", team_id))
	display_name = str(snapshot.get("display_name", snapshot.get("name", combatant_id)))
	max_hp = max(1, int(snapshot.get("max_hp", max_hp)))
	hp = clamp(int(snapshot.get("starting_hp", snapshot.get("hp", hp))), 0, max_hp)
	stamina = max(0, int(snapshot.get("starting_stamina", snapshot.get("stamina", stamina))))
	position_cm = Vector2(
		float(int(snapshot.get("spawn_x_cm", snapshot.get("position_x_cm", int(position_cm.x))))),
		float(int(snapshot.get("spawn_z_cm", snapshot.get("position_z_cm", int(position_cm.y))))),
	)
	facing_deg = int(snapshot.get("spawn_facing_deg", snapshot.get("facing_deg", facing_deg)))
	runtime_state = str(snapshot.get("state", runtime_state))
	current_control_state = str(snapshot.get("control_state", current_control_state))
	current_target_id = str(snapshot.get("current_target_id", current_target_id))
	set_cooldowns_until_tick(snapshot.get("cooldowns_until_tick", {}))
	is_dead = runtime_state == "dead" or hp <= 0
	_snap_render_position()
	_call_visual_3d("configure_from_snapshot", [snapshot])
	_refresh_ui()


func apply_runtime_state(state: Dictionary) -> void:
	restore_anatomy_state(state)
	last_hit_zone = str(state.get("last_hit_zone") if state.get("last_hit_zone") != null else "")
	chain_depth = int(state.get("chain_depth", 0))
	initiative_until_tick = int(state.get("initiative_until_tick", 0))
	initiative_reason = str(state.get("initiative_reason") if state.get("initiative_reason") != null else "")
	parry_active_until_tick = int(state.get("parry_active_until_tick", 0))
	parry_recovery_until_tick = int(state.get("parry_recovery_until_tick", 0))
	guard_active = bool(state.get("guard_active", false))
	guard_lockout_until_tick = int(state.get("guard_lockout_until_tick", 0))
	posture_current = float(state.get("posture_current", posture_current))
	posture_max = float(state.get("posture_max", posture_max))
	knockdown_phase = ("get_up" if bool(state.get("knockdown_get_up_started", false)) else "downed") if bool(state.get("is_downed", false)) else ""
	if state.has("hero_id"):
		hero_id = int(state.get("hero_id", hero_id))
	if state.has("team_id"):
		team_id = str(state.get("team_id", team_id))
	if state.has("hp"):
		hp = clamp(int(state.get("hp", hp)), 0, max_hp)
	if state.has("max_hp"):
		max_hp = max(1, int(state.get("max_hp", max_hp)))
		hp = clamp(hp, 0, max_hp)
	if state.has("stamina"):
		stamina = max(0, int(state.get("stamina", stamina)))
	if state.has("position_x_cm"):
		position_cm.x = float(int(state.get("position_x_cm", int(position_cm.x))))
	if state.has("position_z_cm"):
		position_cm.y = float(int(state.get("position_z_cm", int(position_cm.y))))
	if state.has("facing_deg"):
		facing_deg = int(state.get("facing_deg", facing_deg))
	runtime_state = str(state.get("state", runtime_state))
	is_dead = runtime_state == "dead" or hp <= 0
	current_target_id = str(state.get("current_target_id", current_target_id))
	last_movement_intent = str(state.get("last_movement_intent", last_movement_intent))
	if state.has("current_terrain_zone_ids"):
		active_zone_memberships["terrain"] = _string_array(state.get("current_terrain_zone_ids", []))
	if state.has("current_water_zone_ids"):
		active_zone_memberships["water"] = _string_array(state.get("current_water_zone_ids", []))
	if state.has("current_hazard_zone_ids"):
		active_zone_memberships["hazard"] = _string_array(state.get("current_hazard_zone_ids", []))
	if state.has("current_elevation_zone_ids"):
		active_zone_memberships["elevation"] = _string_array(state.get("current_elevation_zone_ids", []))
	if state.has("current_cover_zone_ids"):
		active_zone_memberships["cover"] = _string_array(state.get("current_cover_zone_ids", []))
	set_active_effects(state.get("active_effects", []))
	if state.has("cooldowns_until_tick"):
		set_cooldowns_until_tick(state.get("cooldowns_until_tick", {}))
	if state.has("control_state"):
		current_control_state = str(state.get("control_state", "none"))
	_snap_render_position()
	_call_visual_3d("apply_runtime_state", [state])
	_refresh_ui()


func set_view_position(view_position: Vector2) -> void:
	position = view_position - (size * 0.5)
	queue_redraw()


func set_facing(value: int) -> void:
	if is_warden_special_locked():
		return
	facing_deg = value
	_call_visual_3d("set_facing", [facing_deg])
	queue_redraw()
	_refresh_ui()


func set_hp(value: int) -> void:
	hp = clamp(value, 0, max_hp)
	is_dead = hp <= 0 or runtime_state == "dead"
	_call_visual_3d("set_hp", [hp, max_hp])
	_refresh_ui()


func set_max_hp(value: int) -> void:
	max_hp = max(1, value)
	hp = clamp(hp, 0, max_hp)
	_call_visual_3d("set_hp", [hp, max_hp])
	_refresh_ui()


func set_runtime_state(value: String) -> void:
	runtime_state = value
	is_dead = runtime_state == "dead" or hp <= 0
	modulate = Color(1.0, 1.0, 1.0, 0.58) if is_dead else Color.WHITE
	_call_visual_3d("set_runtime_state", [runtime_state])
	_refresh_ui()


func set_current_action(value: String) -> void:
	current_action = value
	_sync_3d_state()
	_call_visual_3d("set_current_action", [current_action])
	_refresh_ui()


func set_selected(value: bool) -> void:
	_is_selected = value
	_call_visual_3d("set_selected", [_is_selected])
	queue_redraw()
	_refresh_ui()


func set_current_control_state(value: String) -> void:
	current_control_state = value
	_call_visual_3d("set_current_control_state", [current_control_state])
	_refresh_ui()


func set_current_target_id(value: String) -> void:
	current_target_id = value.strip_edges()
	_call_visual_3d("set_current_target_id", [current_target_id])
	_refresh_ui()


func set_last_movement_debug(intent: String, reason: String, path_debug: Dictionary = {}) -> void:
	last_movement_intent = intent.strip_edges()
	last_movement_reason = reason.strip_edges()
	last_movement_path_debug = path_debug.duplicate(true)
	set_meta("movement_intent", last_movement_intent)
	set_meta("intent_reason", last_movement_reason)
	set_meta("movement_path_debug", last_movement_path_debug)
	_refresh_ui()


func apply_terrain_zone_event(event_type: String, zone_type: String, zone_id: String, tags: Array = []) -> void:
	var normalized_type: String = zone_type.strip_edges()
	var normalized_id: String = zone_id.strip_edges()
	if normalized_type == "" or normalized_id == "":
		return
	var zones: Array = active_zone_memberships.get(normalized_type, [])
	if event_type == "TERRAIN_ENTERED":
		if not zones.has(normalized_id):
			zones.append(normalized_id)
			zones.sort()
	elif event_type == "TERRAIN_EXITED":
		zones.erase(normalized_id)
	active_zone_memberships[normalized_type] = zones
	last_terrain_event = {
		"event_type": event_type,
		"zone_type": normalized_type,
		"zone_id": normalized_id,
		"tags": tags.duplicate(true),
	}
	set_meta("active_zone_memberships", active_zone_memberships.duplicate(true))
	set_meta("last_terrain_event", last_terrain_event.duplicate(true))
	_refresh_ui()


func set_cooldowns_until_tick(raw_cooldowns: Variant) -> void:
	_cooldowns_until_tick.clear()
	if raw_cooldowns is Dictionary:
		for raw_key in raw_cooldowns.keys():
			var skill_key: String = str(raw_key).strip_edges()
			if skill_key == "":
				continue
			_cooldowns_until_tick[skill_key] = _to_int(raw_cooldowns[raw_key], -1)
	_refresh_ui()


func start_cooldown(skill_key: String, ready_at_tick: int) -> void:
	var normalized_key: String = skill_key.strip_edges()
	if normalized_key == "":
		return
	_cooldowns_until_tick[normalized_key] = max(0, ready_at_tick)
	_refresh_ui()


func clear_cooldown(skill_key: String) -> void:
	var normalized_key: String = skill_key.strip_edges()
	if normalized_key == "":
		return
	_cooldowns_until_tick.erase(normalized_key)
	_refresh_ui()


func set_incoming_target_count(value: int) -> void:
	_incoming_target_count = max(0, value)
	_call_visual_3d("set_incoming_target_count", [_incoming_target_count])
	queue_redraw()
	_refresh_ui()


func set_target_marker(value: bool) -> void:
	_is_target_marker = value
	_call_visual_3d("set_target_marker", [_is_target_marker])
	queue_redraw()
	_refresh_ui()


func set_debug_tick(value: int) -> void:
	var next_tick := maxi(0, value)
	if next_tick == _debug_current_tick:
		return
	_debug_current_tick = next_tick
	_call_visual_3d("set_debug_tick", [_debug_current_tick])
	_refresh_ui()


func clear_effects() -> void:
	_active_effects_by_key.clear()
	_recompute_control_state()
	_refresh_ui()


func set_active_effects(raw_effects: Variant) -> void:
	_active_effects_by_key.clear()
	if raw_effects is Array:
		for raw_effect in raw_effects:
			if not (raw_effect is Dictionary):
				continue
			var effect: Dictionary = raw_effect.duplicate(true)
			var payload: Dictionary = effect.get("payload", {})
			for key in ["hit_zone", "localized_effect", "guard_posture_received_pct", "stagger_received_pct"]:
				if payload.has(key): effect[key] = payload[key]
			var effect_key: String = str(effect.get("effect_instance_id", effect.get("control_state", effect.get("effect_type", "effect"))))
			_active_effects_by_key[effect_key] = effect.duplicate(true)
	_recompute_control_state()
	_refresh_ui()


func upsert_effect(effect_key: String, effect_data: Dictionary) -> void:
	if effect_key == "":
		return
	_active_effects_by_key[effect_key] = effect_data.duplicate(true)
	_recompute_control_state()
	_refresh_ui()


func remove_effect(effect_key: String) -> void:
	if not _active_effects_by_key.has(effect_key):
		return
	_active_effects_by_key.erase(effect_key)
	_recompute_control_state()
	_refresh_ui()


func snap_to_world_position(world_position_cm: Vector2, preserve_locomotion: bool = false) -> void:
	position_cm = world_position_cm
	_snap_render_position()
	_call_visual_3d("snap_to_world_position", [position_cm, preserve_locomotion])
	_refresh_ui()


func set_locomotion_forced(value: bool) -> void:
	_call_visual_3d("set_locomotion_forced", [value])


func begin_traversal(state: Dictionary, tick_duration_ms: float) -> void:
	_call_visual_3d("begin_traversal", [state, tick_duration_ms])


func finish_traversal(state: Dictionary, tick_duration_ms: float, interrupted: bool) -> void:
	_call_visual_3d("finish_traversal", [state, tick_duration_ms, interrupted])


func restore_terminal_airborne(state: Dictionary, tick_duration_ms: float = 100.0) -> void:
	_call_visual_3d("restore_terminal_airborne", [state, tick_duration_ms])


func track_traversal_segment(payload: Dictionary, start_ms: float, duration_ms: float) -> void:
	_call_visual_3d("track_traversal_segment", [payload, start_ms, duration_ms])


func move_to_world_position(
	world_position_cm: Vector2,
	start_time_ms: float,
	duration_ms: float = _DEFAULT_MOVE_DURATION_MS,
) -> void:
	_clear_move_path()
	var render_position: Vector2 = get_render_position_cm(start_time_ms)
	_move_start_cm = render_position
	_move_end_cm = world_position_cm
	_move_start_time_ms = start_time_ms
	_move_end_time_ms = start_time_ms + max(50.0, duration_ms)
	position_cm = world_position_cm
	_display_position_cm = render_position
	_call_visual_3d("move_to_world_position", [world_position_cm, start_time_ms, duration_ms])
	_refresh_ui()


func move_along_world_path(
	path_points_cm: Array[Vector2],
	start_time_ms: float,
	duration_ms: float = _DEFAULT_MOVE_DURATION_MS,
) -> void:
	var sanitized_points: Array[Vector2] = _dedupe_path_points(path_points_cm)
	if sanitized_points.size() < 2:
		if sanitized_points.size() == 1:
			move_to_world_position(sanitized_points[0], start_time_ms, duration_ms)
		return

	_move_path_points_cm = sanitized_points
	_move_path_segment_start_times_ms.clear()
	_move_path_segment_end_times_ms.clear()
	_move_start_cm = sanitized_points[0]
	_move_end_cm = sanitized_points[sanitized_points.size() - 1]
	_move_start_time_ms = start_time_ms
	_move_end_time_ms = start_time_ms + max(50.0, duration_ms)
	position_cm = _move_end_cm
	_display_position_cm = _move_start_cm

	var total_distance: float = _path_total_distance(_move_path_points_cm)
	var cursor_ms: float = _move_start_time_ms
	var total_duration_ms: float = max(50.0, duration_ms)
	for index: int in range(0, _move_path_points_cm.size() - 1):
		var segment_distance: float = _move_path_points_cm[index].distance_to(_move_path_points_cm[index + 1])
		var ratio: float = segment_distance / total_distance if total_distance > 2.0 else 1.0 / float(max(1, _move_path_points_cm.size() - 1))
		var segment_duration: float = max(1.0, total_duration_ms * ratio)
		_move_path_segment_start_times_ms.append(cursor_ms)
		cursor_ms = min(_move_end_time_ms, cursor_ms + segment_duration)
		_move_path_segment_end_times_ms.append(cursor_ms)

	_call_visual_3d("move_along_world_path", [_move_path_points_cm, start_time_ms, duration_ms])
	_refresh_ui()


func get_render_position_cm(current_time_ms: float) -> Vector2:
	if _move_path_points_cm.size() >= 2:
		return _render_position_on_path(current_time_ms)
	if _move_end_time_ms <= _move_start_time_ms:
		_display_position_cm = position_cm
		return _display_position_cm
	if current_time_ms <= _move_start_time_ms:
		_display_position_cm = _move_start_cm
		return _display_position_cm
	if current_time_ms >= _move_end_time_ms:
		_display_position_cm = position_cm
		return _display_position_cm
	var move_progress: float = clamp(
		(current_time_ms - _move_start_time_ms) / max(1.0, _move_end_time_ms - _move_start_time_ms),
		0.0,
		1.0,
	)
	_display_position_cm = _move_start_cm.lerp(_move_end_cm, move_progress)
	return _display_position_cm


func pulse_attack(event_time_ms: float = -1.0) -> void:
	_pulse_started_ms = event_time_ms if event_time_ms >= 0.0 else _feedback_time_ms
	_read_feedback_preferences()
	_update_feedback_clock()


func flash_damage(event_time_ms: float = -1.0) -> void:
	_call_visual_3d("flash_damage", [event_time_ms])
	_animate_flash(Color(1.0, 0.22, 0.22, 1.0), 0.34, event_time_ms)


func flash_heal(event_time_ms: float = -1.0) -> void:
	_call_visual_3d("flash_heal", [event_time_ms])
	_animate_flash(Color(0.22, 1.0, 0.42, 1.0), 0.28, event_time_ms)


func flash_effect(effect_category: String, event_time_ms: float = -1.0) -> void:
	_call_visual_3d("flash_effect", [effect_category, event_time_ms])
	match effect_category:
		"buff":
			_animate_flash(Color(0.35, 0.92, 1.0, 1.0), 0.22, event_time_ms)
		"debuff":
			_animate_flash(Color(0.96, 0.58, 0.22, 1.0), 0.22, event_time_ms)
		"control":
			_animate_flash(Color(1.0, 0.46, 0.20, 1.0), 0.26, event_time_ms)
		_:
			_animate_flash(Color(1.0, 1.0, 1.0, 1.0), 0.18, event_time_ms)


func mark_death() -> void:
	set_runtime_state("dead")
	_call_visual_3d("mark_death")
	if not is_inside_tree():
		return
	var tween: Tween = create_tween()
	tween.tween_property(self, "modulate", Color(1.0, 1.0, 1.0, 0.58), 0.16)


func play_replay_action(logical_action: String) -> void:
	play_timed_replay_action(logical_action)


func set_warden_phase(phase: int, transition_start_ms: float) -> void:
	_call_visual_3d("set_warden_phase", [phase, transition_start_ms])


func set_warden_state(phase: int, exposure_start_ms: float, exposure_end_ms: float) -> void:
	_call_visual_3d("set_warden_state", [phase, exposure_start_ms, exposure_end_ms])


func show_warden_plate_glint(time_ms: float) -> void:
	_call_visual_3d("show_warden_plate_glint", [time_ms])


func set_warden_exposure(start_ms: float, end_ms: float) -> void:
	_call_visual_3d("set_warden_exposure", [start_ms, end_ms])


func set_warden_telegraph(action: String, origin_cm: Vector2, facing_deg: float, radius_m: float, start_ms: float, impact_ms: float) -> void:
	_call_visual_3d("set_warden_telegraph", [action, origin_cm, facing_deg, radius_m, start_ms, impact_ms])


func is_warden_v2() -> bool:
	return _visual_3d != null and is_instance_valid(_visual_3d) and _visual_3d.has_method("is_warden_v2") and bool(_visual_3d.call("is_warden_v2"))


func is_warden_special_locked() -> bool:
	return _visual_3d != null and is_instance_valid(_visual_3d) and _visual_3d.has_method("is_warden_special_locked") and bool(_visual_3d.call("is_warden_special_locked"))


func play_timed_replay_action(logical_action: String, timing: Dictionary = {}) -> void:
	if knockdown_phase != "" and logical_action not in ["knockdown_front", "knockdown_back", "get_up", "death"]:
		return
	_call_visual_3d("play_timed_action", [logical_action, timing])


func return_to_idle_if_free() -> void:
	_call_visual_3d("return_to_idle_if_free")


func set_3d_replay_time(current_time_ms: float) -> void:
	_feedback_time_ms = maxf(0.0, current_time_ms)
	_update_feedback_clock()
	_call_visual_3d("set_replay_time", [current_time_ms])


func face_world_position(target_position_cm: Vector2) -> void:
	var direction: Vector2 = target_position_cm - position_cm
	if direction.length_squared() > 0.001:
		facing_deg = int(round(rad_to_deg(atan2(direction.y, direction.x))))
		_call_visual_3d("set_facing", [facing_deg])
		queue_redraw()
	_call_visual_3d("face_world_position", [target_position_cm])


func get_debug_snapshot() -> Dictionary:
	return {
		"combatant_id": combatant_id,
		"hero_id": hero_id,
		"user_id": user_id,
		"display_name": display_name,
		"team_id": team_id,
		"hp": hp,
		"max_hp": max_hp,
		"stamina": stamina,
		"position_x_cm": int(position_cm.x),
		"position_z_cm": int(position_cm.y),
		"facing_deg": facing_deg,
		"state": runtime_state,
		"control_state": current_control_state,
		"current_target_id": current_target_id,
		"last_movement_intent": last_movement_intent,
		"last_movement_reason": last_movement_reason,
		"last_movement_path_debug": last_movement_path_debug.duplicate(true),
		"active_zone_memberships": active_zone_memberships.duplicate(true),
		"last_terrain_event": last_terrain_event.duplicate(true),
		"cooldowns": _cooldown_summary(),
		"cooldowns_until_tick": _cooldowns_until_tick.duplicate(true),
		"active_effects": _active_effects_summary(),
		"last_hit_zone": last_hit_zone,
		"anatomy_version": anatomy_version,
		"zone_order": zone_order.duplicate(),
		"zone_trauma": zone_trauma.duplicate(true),
		"injuries": injuries.duplicate(true),
		"current_action": current_action,
		"incoming_target_count": _incoming_target_count,
		"is_target_marker": _is_target_marker,
		"is_dead": is_dead,
		"knockdown_phase": knockdown_phase,
		"guard_active": guard_active, "posture_current": posture_current, "posture_max": posture_max,
		"chain_depth": chain_depth, "initiative_until_tick": initiative_until_tick, "initiative_reason": initiative_reason,
		"parry_active_until_tick": parry_active_until_tick, "parry_recovery_until_tick": parry_recovery_until_tick,
		"guard_lockout_until_tick": guard_lockout_until_tick, "current_tick": _debug_current_tick,
	}


func _gui_input(event: InputEvent) -> void:
	if event is InputEventMouseButton and event.button_index == MOUSE_BUTTON_LEFT and event.pressed:
		selected.emit(combatant_id)
		accept_event()


func _draw() -> void:
	var rect: Rect2 = Rect2(Vector2.ZERO, size)
	var border_color: Color = Palette.CYAN if _is_selected else Palette.BORDER_DIM
	if team_id == "b":
		border_color = Palette.RED if _is_selected else Color(0.45, 0.12, 0.12)
	if is_dead:
		border_color = Palette.TEXT_MUTED
	draw_rect(rect, border_color, false, 2.0)

	if _flash_alpha > 0.0:
		draw_rect(rect.grow(-2.0), Color(_flash_color.r, _flash_color.g, _flash_color.b, _flash_alpha), true)

	var center: Vector2 = Vector2(size.x * 0.5, size.y * 0.58)
	var radians: float = deg_to_rad(float(facing_deg))
	var direction: Vector2 = Vector2(cos(radians), sin(radians))
	var tip: Vector2 = center + (direction * 20.0)
	draw_line(center, tip, Palette.GOLD, 3.0)
	draw_circle(tip, 3.0, Palette.GOLD)

	if _incoming_target_count > 0:
		draw_arc(center, 30.0, 0.0, TAU, 28, Color(1.0, 0.52, 0.18, 0.84), 2.0)
	if _is_target_marker:
		var marker_color: Color = Color(1.0, 0.92, 0.22, 0.95)
		draw_line(Vector2(size.x * 0.5, -4.0), Vector2(size.x * 0.5, 10.0), marker_color, 2.0)
		draw_line(Vector2(size.x * 0.5 - 7.0, 3.0), Vector2(size.x * 0.5 + 7.0, 3.0), marker_color, 2.0)
		draw_arc(Vector2(size.x * 0.5, 3.0), 11.0, 0.0, TAU, 24, marker_color, 2.0)

	var font: Font = get_theme_default_font()
	if font != null:
		if current_target_id != "":
			draw_string(
				font,
				Vector2(8.0, 14.0),
				"T:%s" % current_target_id,
				HORIZONTAL_ALIGNMENT_LEFT,
				-1.0,
				get_theme_default_font_size(),
				Color(1.0, 0.92, 0.22, 0.96)
			)
		if current_control_state != "" and current_control_state != "none":
			draw_string(
				font,
				Vector2(8.0, size.y - 8.0),
				current_control_state.to_upper(),
				HORIZONTAL_ALIGNMENT_LEFT,
				-1.0,
				get_theme_default_font_size(),
				Color(1.0, 0.58, 0.28, 0.96)
			)


func _build_ui() -> void:
	if _has_complete_ui() or _ui_build_failed:
		return
	_clear_invalid_ui_refs()

	var had_partial_ui: bool = _has_any_ui_ref()
	var should_warn_missing_ui: bool = had_partial_ui or get_child_count() > 0

	if _background == null:
		_background = get_node_or_null(NodePath(_BACKGROUND_NODE_NAME)) as ColorRect
	if _background == null:
		if should_warn_missing_ui:
			_warn_missing_ui_node_once(_BACKGROUND_NODE_NAME)
		_background = ColorRect.new()
		_background.name = _BACKGROUND_NODE_NAME
		_background.anchor_right = 1.0
		_background.anchor_bottom = 1.0
		_background.mouse_filter = Control.MOUSE_FILTER_IGNORE
		add_child(_background)

	var margin: MarginContainer = get_node_or_null(NodePath(_MARGIN_NODE_NAME)) as MarginContainer
	if margin == null:
		if should_warn_missing_ui:
			_warn_missing_ui_node_once(_MARGIN_NODE_NAME)
		margin = MarginContainer.new()
		margin.name = _MARGIN_NODE_NAME
		margin.anchor_right = 1.0
		margin.anchor_bottom = 1.0
		margin.mouse_filter = Control.MOUSE_FILTER_IGNORE
		margin.add_theme_constant_override("margin_left", 8)
		margin.add_theme_constant_override("margin_top", 6)
		margin.add_theme_constant_override("margin_right", 8)
		margin.add_theme_constant_override("margin_bottom", 6)
		add_child(margin)

	var content: VBoxContainer = margin.get_node_or_null(NodePath(_CONTENT_NODE_NAME)) as VBoxContainer
	if content == null:
		if should_warn_missing_ui:
			_warn_missing_ui_node_once(_CONTENT_NODE_NAME)
		content = VBoxContainer.new()
		content.name = _CONTENT_NODE_NAME
		content.add_theme_constant_override("separation", 4)
		content.mouse_filter = Control.MOUSE_FILTER_IGNORE
		margin.add_child(content)

	if _name_label == null:
		_name_label = content.get_node_or_null(NodePath(_NAME_LABEL_NODE_NAME)) as Label
	if _name_label == null:
		if should_warn_missing_ui:
			_warn_missing_ui_node_once(_NAME_LABEL_NODE_NAME)
		_name_label = Label.new()
		_name_label.name = _NAME_LABEL_NODE_NAME
		_name_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		_name_label.mouse_filter = Control.MOUSE_FILTER_IGNORE
		content.add_child(_name_label)

	if _hp_bar == null:
		_hp_bar = content.get_node_or_null(NodePath(_HP_BAR_NODE_NAME)) as ProgressBar
	if _hp_bar == null:
		if should_warn_missing_ui:
			_warn_missing_ui_node_once(_HP_BAR_NODE_NAME)
		_hp_bar = ProgressBar.new()
		_hp_bar.name = _HP_BAR_NODE_NAME
		_hp_bar.min_value = 0
		_hp_bar.max_value = 100
		_hp_bar.show_percentage = false
		_hp_bar.custom_minimum_size = Vector2(0, 14)
		_hp_bar.mouse_filter = Control.MOUSE_FILTER_IGNORE
		content.add_child(_hp_bar)

	if _detail_label == null:
		_detail_label = content.get_node_or_null(NodePath(_DETAIL_LABEL_NODE_NAME)) as Label
	if _detail_label == null:
		if should_warn_missing_ui:
			_warn_missing_ui_node_once(_DETAIL_LABEL_NODE_NAME)
		_detail_label = Label.new()
		_detail_label.name = _DETAIL_LABEL_NODE_NAME
		_detail_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		_detail_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		_detail_label.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
		_detail_label.mouse_filter = Control.MOUSE_FILTER_IGNORE
		content.add_child(_detail_label)

	_ui_build_failed = not _has_complete_ui()


func _refresh_ui() -> void:
	if _batch_ui_updates:
		_ui_update_pending = true
		return
	if not _has_complete_ui() and not _ui_build_failed:
		_build_ui()
	if _background == null:
		_warn_missing_ui_node_once(_BACKGROUND_NODE_NAME)
		queue_redraw()
		return
	if _name_label == null:
		_warn_missing_ui_node_once(_NAME_LABEL_NODE_NAME)
	if _hp_bar == null:
		_warn_missing_ui_node_once(_HP_BAR_NODE_NAME)
	if _detail_label == null:
		_warn_missing_ui_node_once(_DETAIL_LABEL_NODE_NAME)
	if _name_label == null or _hp_bar == null or _detail_label == null:
		queue_redraw()
		return

	_background.color = _background_color()
	_name_label.text = display_name if display_name != "" else combatant_id
	_hp_bar.max_value = max_hp
	_hp_bar.value = hp

	var effect_count: int = _active_effects_by_key.size()
	var cooldown_count: int = _active_cooldowns().size()
	var state_bits: Array[String] = []
	state_bits.append("%d/%d HP" % [hp, max_hp])
	state_bits.append("sta:%d" % stamina)
	state_bits.append(current_control_state if current_control_state != "" else "none")
	if effect_count > 0:
		state_bits.append("fx:%d" % effect_count)
	for zone in zone_order:
		if injuries.has(zone):
			state_bits.append(injury_label(zone))
	if cooldown_count > 0:
		state_bits.append("cd:%d" % cooldown_count)
	if current_target_id != "":
		state_bits.append("T:%s" % current_target_id)
	if _incoming_target_count > 0:
		state_bits.append("IN:%d" % _incoming_target_count)
	if last_movement_intent != "":
		state_bits.append("MI:%s" % last_movement_intent)
	var zone_summary: String = _active_zone_summary()
	if zone_summary != "":
		state_bits.append(zone_summary)
	if current_action != "":
		_detail_label.text = "%s\n%s" % [" | ".join(state_bits), current_action]
	else:
		_detail_label.text = " | ".join(state_bits)

	queue_redraw()


func _background_color() -> Color:
	var base: Color = Palette.PANEL_BG_LIGHT
	if team_id == "a":
		base = Color(0.04, 0.18, 0.28, 0.92)
	elif team_id == "b":
		base = Color(0.24, 0.08, 0.08, 0.92)
	if is_dead:
		base = Color(0.10, 0.10, 0.12, 0.85)
	if _is_selected:
		base = base.lightened(0.18)
	return base


func _recompute_control_state() -> void:
	var strongest_state: String = "none"
	var strongest_rank: int = 0
	for effect in _active_effects_by_key.values():
		if not (effect is Dictionary):
			continue
		var effect_dict: Dictionary = effect
		var effect_control: String = str(effect_dict.get("control_state", ""))
		if effect_control == "":
			continue
		var rank: int = int(_CONTROL_PRECEDENCE.get(effect_control, 0))
		if rank > strongest_rank:
			strongest_rank = rank
			strongest_state = effect_control
	current_control_state = strongest_state if strongest_rank > 0 else "none"


func injury_label(zone: String) -> String:
	var names: Dictionary = AnatomyContract.NAMES
	return "%s injury (%s)" % [names.get(zone, zone), str(injuries.get(zone, "")).capitalize()]


func apply_trauma_state(payload: Dictionary, update_injury: bool) -> void:
	var zone: String = str(payload.get("hit_zone", ""))
	if not zone_trauma.has(zone):
		return
	zone_trauma[zone] = float(payload.get("trauma_after", zone_trauma[zone]))
	if update_injury:
		injuries[zone] = str(payload.get("new_severity", payload.get("severity", "MINOR")))
		_refresh_ui()


func _active_effects_summary() -> Array[String]:
	var summary: Array[String] = []
	for effect_key in _active_effects_by_key.keys():
		var effect: Dictionary = _active_effects_by_key[effect_key]
		var category: String = str(effect.get("effect_category", effect.get("category", "effect")))
		var label: String = str(effect.get("control_state", effect.get("stat_key", effect.get("effect_type", effect_key))))
		if not str(effect.get("localized_effect", "")).is_empty():
			label = str(effect["localized_effect"])
		var expires_at: int = int(effect.get("expires_at_tick", -1))
		summary.append("%s:%s@%d" % [category, label, expires_at])
	summary.sort()
	return summary


func _cooldown_summary() -> Array[String]:
	var summary: Array[String] = []
	for skill_key in _active_cooldowns():
		var ready_at_tick: int = int(_cooldowns_until_tick.get(skill_key, -1))
		var remaining: int = max(0, ready_at_tick - _debug_current_tick)
		summary.append("%s@%d(%d)" % [skill_key, ready_at_tick, remaining])
	summary.sort()
	return summary


func _active_cooldowns() -> Array[String]:
	var keys: Array[String] = []
	for raw_key in _cooldowns_until_tick.keys():
		var skill_key: String = str(raw_key)
		var ready_at_tick: int = int(_cooldowns_until_tick.get(raw_key, -1))
		if ready_at_tick <= _debug_current_tick:
			continue
		keys.append(skill_key)
	keys.sort()
	return keys


func _string_array(value: Variant) -> Array:
	var output: Array = []
	if value is Array:
		for item in value:
			var text: String = str(item).strip_edges()
			if text != "":
				output.append(text)
	output.sort()
	return output


func _active_zone_summary() -> String:
	var parts: Array[String] = []
	for zone_type in ["water", "hazard", "elevation", "cover"]:
		var zones: Array = active_zone_memberships.get(zone_type, [])
		if not zones.is_empty():
			parts.append("%s:%d" % [zone_type, zones.size()])
	return "zones " + ",".join(parts) if not parts.is_empty() else ""


func _snap_render_position() -> void:
	_display_position_cm = position_cm
	_move_start_cm = position_cm
	_move_end_cm = position_cm
	_move_start_time_ms = 0.0
	_move_end_time_ms = 0.0
	_clear_move_path()


func _clear_move_path() -> void:
	_move_path_points_cm.clear()
	_move_path_segment_start_times_ms.clear()
	_move_path_segment_end_times_ms.clear()


func _dedupe_path_points(path_points_cm: Array[Vector2]) -> Array[Vector2]:
	var sanitized: Array[Vector2] = []
	for point: Vector2 in path_points_cm:
		if sanitized.is_empty() or sanitized[sanitized.size() - 1] != point:
			sanitized.append(point)
	return sanitized


func _path_total_distance(path_points_cm: Array[Vector2]) -> float:
	var total: float = 0.0
	for index: int in range(0, max(0, path_points_cm.size() - 1)):
		total += path_points_cm[index].distance_to(path_points_cm[index + 1])
	return max(1.0, total)


func _render_position_on_path(current_time_ms: float) -> Vector2:
	if current_time_ms <= _move_start_time_ms:
		_display_position_cm = _move_path_points_cm[0]
		return _display_position_cm
	if current_time_ms >= _move_end_time_ms:
		_display_position_cm = position_cm
		return _display_position_cm

	for index: int in range(0, _move_path_segment_start_times_ms.size()):
		var segment_start: float = _move_path_segment_start_times_ms[index]
		var segment_end: float = _move_path_segment_end_times_ms[index]
		if current_time_ms < segment_start or current_time_ms > segment_end:
			continue
		var progress: float = clamp((current_time_ms - segment_start) / max(1.0, segment_end - segment_start), 0.0, 1.0)
		_display_position_cm = _move_path_points_cm[index].lerp(_move_path_points_cm[index + 1], progress)
		return _display_position_cm

	_display_position_cm = position_cm
	return _display_position_cm


func _animate_flash(color: Color, alpha: float, event_time_ms: float = -1.0) -> void:
	_flash_color = color
	_flash_started_ms = event_time_ms if event_time_ms >= 0.0 else _feedback_time_ms
	_read_feedback_preferences()
	_flash_peak_alpha = minf(alpha, 0.12) if _feedback_reduced_motion else alpha
	_update_feedback_clock()


func _read_feedback_preferences() -> void:
	var settings := get_node_or_null("/root/ClientSettings") if is_inside_tree() else null
	_feedback_reduced_motion = settings != null and settings.reduced_motion_enabled()


func _update_feedback_clock() -> void:
	var age := _feedback_time_ms - _flash_started_ms
	var next_alpha := _flash_peak_alpha * (1.0 - clampf(age / 240.0, 0.0, 1.0)) if _flash_started_ms >= 0.0 and age >= 0.0 else 0.0
	if not is_equal_approx(next_alpha, _flash_alpha):
		_flash_alpha = next_alpha
		queue_redraw()
	var pulse_age := _feedback_time_ms - _pulse_started_ms
	var pulse := 0.0
	if not _feedback_reduced_motion and _pulse_started_ms >= 0.0 and pulse_age >= 0.0 and pulse_age < 180.0:
		pulse = pulse_age / 80.0 if pulse_age < 80.0 else 1.0 - (pulse_age - 80.0) / 100.0
	var next_scale := Vector2.ONE * (1.0 + 0.06 * pulse)
	if not scale.is_equal_approx(next_scale):
		scale = next_scale


func _to_int(value: Variant, default_value: int = 0) -> int:
	if value is int:
		return int(value)
	if value is float:
		return int(round(float(value)))
	var text: String = str(value).strip_edges()
	return int(text) if text.is_valid_int() else default_value


func _has_complete_ui() -> bool:
	return (
		is_instance_valid(_background)
		and is_instance_valid(_name_label)
		and is_instance_valid(_hp_bar)
		and is_instance_valid(_detail_label)
	)


func _has_any_ui_ref() -> bool:
	return (
		is_instance_valid(_background)
		or is_instance_valid(_name_label)
		or is_instance_valid(_hp_bar)
		or is_instance_valid(_detail_label)
	)


func _clear_invalid_ui_refs() -> void:
	if not is_instance_valid(_background):
		_background = null
	if not is_instance_valid(_name_label):
		_name_label = null
	if not is_instance_valid(_hp_bar):
		_hp_bar = null
	if not is_instance_valid(_detail_label):
		_detail_label = null


func _warn_missing_ui_node_once(node_name: String) -> void:
	if _missing_ui_warnings.has(node_name):
		return
	_missing_ui_warnings[node_name] = true
	var combatant_label: String = combatant_id if combatant_id != "" else name
	push_warning(
		"[ReplayCombatant:%s] Missing UI node '%s'; rebuilding placeholder UI."
		% [combatant_label, node_name]
	)


func _sync_3d_state() -> void:
	_call_visual_3d("set_guard_active", [guard_active])
	_call_visual_3d("set_knockdown_phase", [knockdown_phase])
	_call_visual_3d("set_hp", [hp, max_hp])
	_call_visual_3d("set_stamina", [stamina])
	_call_visual_3d("set_runtime_state", [runtime_state])
	_call_visual_3d("set_current_control_state", [current_control_state])
	_call_visual_3d("set_current_target_id", [current_target_id])
	_call_visual_3d("set_selected", [_is_selected])
	_call_visual_3d("set_target_marker", [_is_target_marker])
	_call_visual_3d("set_incoming_target_count", [_incoming_target_count])
	_call_visual_3d("set_debug_tick", [_debug_current_tick])


func _call_visual_3d(method_name: String, args: Array = []) -> void:
	if _visual_3d == null or not is_instance_valid(_visual_3d):
		return
	if not _visual_3d.has_method(method_name):
		return
	_visual_3d.callv(method_name, args)


func set_knockdown_phase(value: String) -> void:
	knockdown_phase = value
	_call_visual_3d("set_knockdown_phase", [value])


func set_guard_active(value: bool) -> void:
	guard_active = value
	_call_visual_3d("set_guard_active", [value])


func restore_anatomy_state(state: Dictionary) -> void:
	anatomy_version = int(state.get("anatomy_version", 1))
	zone_order = (AnatomyContract.ZONES if anatomy_version == 2 else AnatomyContract.LEGACY_ZONES).duplicate()
	zone_trauma = {}
	for zone in zone_order:
		zone_trauma[zone] = float(state.get("zone_trauma", {}).get(zone, 0.0))
	injuries = state.get("injuries", {}).duplicate(true)
