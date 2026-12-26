extends Node3D

const CombatReplayArena3DScript := preload("res://scripts/combat_replay/CombatReplayArena3D.gd")
const HeroAnimationControllerScript := preload("res://scripts/presentation/HeroAnimationController.gd")
const HeroModelOrientationScript := preload("res://scripts/presentation/HeroModelOrientation.gd")
const ReplayPresentationGeometryScript := preload("res://scripts/presentation/ReplayPresentationGeometry.gd")
const Hero3DScene := preload("res://scenes/presentation/Hero3D.tscn")
const RaidBossVisualRegistryScript := preload("res://scripts/combat_replay/RaidBossVisualRegistry.gd")

const _DEFAULT_MOVE_DURATION_MS := 180.0
const _MOVE_EPSILON_CM := 2.0
const _ACTION_LOCK_DEFAULT_MS := 420.0
const _WARDEN_ACTIONS := ["warden_punch_left", "warden_punch_right", "warden_uppercut", "warden_sweep", "warden_slam"]

@export_file("*.glb", "*.gltf", "*.fbx", "*.tscn") var hero_model_scene_path: String = "res://3d_models/Character/Fight_idle/exported-model (1).glb"
@export var model_forward_yaw_offset_deg: float = 180.0
@export var hero_model_scale: float = 1.0
@export var debug_labels_visible: bool = false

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
var current_target_id: String = ""
var guard_active: bool = false
var posture_current: float = 100.0
var posture_max: float = 100.0
var knockdown_phase: String = ""
var is_dead: bool = false

var _animation_controller: HeroAnimationControllerScript = HeroAnimationControllerScript.new()
var _model_holder: Node3D
var _hero_visual: Node3D # Legacy member name; holds a Hero3D or a RaidBoss presentation scene.
var _label: Label3D
var _hp_back: MeshInstance3D
var _hp_fill: MeshInstance3D
var _team_ring: MeshInstance3D
var _slip_started_ms := -1.0
var _selection_marker: MeshInstance3D
var _target_marker: MeshInstance3D
var _flash_marker: MeshInstance3D
var _flash_material: StandardMaterial3D
var _flash_started_ms := -1.0
var _flash_color := Color.TRANSPARENT
var _flash_reduced_motion := false
var _current_logical_action: String = ""
var _missing_visual_warnings: Dictionary = {}
var _visual_status_logged: bool = false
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
var _last_replay_time_ms: float = 0.0
var _arena_controller: Node
var _is_moving_visual: bool = false
var _last_visual_position_cm: Vector2 = Vector2.ZERO
var _last_move_time_ms: float = 0.0
var _action_lock_until_ms: float = 0.0
var _forced_locomotion: bool = false
var _locomotion_speed_cm_s: float = 0.0
var _active_traversal: Dictionary = {}
var _traversal_tick_ms: float = 100.0
var _traversal_elevation_m: float = 0.0
var _terminal_airborne_height_m: float = -1.0
var _terminal_airborne_state: Dictionary = {}
var _traversal_segments: Array = []
var _traversal_segments_start_ms: float = -1.0
var _traversal_segments_duration_ms: float = 0.0
var _presentation_label_visible: bool = false
var _presentation_label_screen_offset: Vector2 = Vector2.ZERO
var _raid_boss_visual_descriptor: Dictionary = {}
var _local_raid_texture_limit := 0
var _presentation_height_m: float = 2.25
var _batch_ui_updates := false
var _ui_update_pending := false
var _profile_clock_enabled := OS.get_environment("REPLAY_PROFILE") == "1"
var _profile_clock_transform_us := 0
var _profile_clock_animation_us := 0
var _profile_clock_logic_us := 0
var _replay_clock_dirty := true


func set_initial_snapshot(snapshot: Dictionary) -> void:
	# Called before this visual enters the scene tree so Raid replays never render
	# a Hero3D between node creation and immutable snapshot configuration.
	_raid_boss_visual_descriptor = RaidBossVisualRegistryScript.resolve_snapshot(snapshot)
	var diagnostics: Dictionary = snapshot.get("snapshot_diagnostics", {}) if snapshot.get("snapshot_diagnostics", {}) is Dictionary else {}
	_local_raid_texture_limit = 1024 if diagnostics.get("actor_type") == "raid_boss" and diagnostics.get("canonical_boss_code") == "mvp_vault_warden" and diagnostics.get("content_revision") == "mvp-vault-warden-r1" and diagnostics.get("presentation_boss_key") == "raid_boss.oscar_creature_v1" else 0


func _ready() -> void:
	_build_visuals()
	_snap_render_position()
	_refresh_transform(0.0)
	_refresh_debug_ui()
	play_logical_action("idle")


func configure_from_snapshot(snapshot: Dictionary) -> void:
	_raid_boss_visual_descriptor = RaidBossVisualRegistryScript.resolve_snapshot(snapshot)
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
	is_dead = runtime_state == "dead" or hp <= 0
	_snap_render_position()
	_refresh_transform(0.0)
	_refresh_debug_ui()
	_configure_combatant_visual()
	play_logical_action("death" if is_dead else "idle")


func apply_runtime_state(state: Dictionary) -> void:
	guard_active = bool(state.get("guard_active", false))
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
	current_target_id = str(state.get("current_target_id", current_target_id))
	if state.has("control_state"):
		current_control_state = str(state.get("control_state", current_control_state))
	is_dead = runtime_state == "dead" or hp <= 0
	_snap_render_position()
	_refresh_transform(0.0)
	_refresh_debug_ui()
	if is_dead:
		play_logical_action("death")
	elif guard_active and knockdown_phase == "":
		play_logical_action("guard_idle")
	elif knockdown_phase != "":
		play_timed_action("get_up" if knockdown_phase == "get_up" else "knockdown_back", {"seek_to_end": true})


func set_replay_time(current_time_ms: float) -> void:
	var next_time := maxf(0.0, current_time_ms)
	if next_time == _last_replay_time_ms and not _replay_clock_dirty:
		return
	var profile_start := Time.get_ticks_usec() if _profile_clock_enabled else 0
	_last_replay_time_ms = next_time
	_update_contact_flash(next_time)
	if _slip_started_ms >= 0.0:
		var progress := clampf((next_time - _slip_started_ms) / 280.0, 0.0, 1.0)
		# Only the model leans; ground contact, facing, and the server position
		# stay fixed. A paid but unconfirmed attempt never triggers this.
		_model_holder.rotation.z = 0.18 * sin(PI * progress)
		if progress >= 1.0:
			_slip_started_ms = -1.0
			_model_holder.rotation.z = 0.0
	_refresh_transform(current_time_ms)
	var profile_animation_start := Time.get_ticks_usec() if _profile_clock_enabled else 0
	if _hero_visual != null and _hero_visual.has_method("advance_replay_animation_to"):
		_hero_visual.call("advance_replay_animation_to", _last_replay_time_ms)
	var profile_logic_start := Time.get_ticks_usec() if _profile_clock_enabled else 0
	_update_traversal_visual(_last_replay_time_ms)
	update_visual_locomotion(0.0)
	_replay_clock_dirty = false
	if _profile_clock_enabled:
		_profile_clock_transform_us += profile_animation_start - profile_start
		_profile_clock_animation_us += profile_logic_start - profile_animation_start
		_profile_clock_logic_us += Time.get_ticks_usec() - profile_logic_start


func set_arena_controller(arena_controller: Node) -> void:
	_arena_controller = arena_controller
	_update_team_ring()
	_refresh_transform(0.0)


func set_hp(value: int, new_max_hp: int = -1) -> void:
	if new_max_hp > 0:
		max_hp = max(1, new_max_hp)
	hp = clamp(value, 0, max_hp)
	is_dead = hp <= 0 or runtime_state == "dead"
	_refresh_debug_ui()


func set_stamina(value: int) -> void:
	stamina = max(0, value)
	_refresh_debug_ui()


func set_facing(value: int) -> void:
	facing_deg = value
	_apply_facing()


func set_runtime_state(value: String) -> void:
	runtime_state = value
	is_dead = runtime_state == "dead" or hp <= 0
	if is_dead:
		play_logical_action("death")
	_refresh_debug_ui()


func set_current_action(value: String) -> void:
	current_action = value
	_refresh_debug_ui()


func set_current_control_state(value: String) -> void:
	current_control_state = value
	if current_control_state == "stun":
		play_logical_action("stun_idle")
	_refresh_debug_ui()


func get_visual_bounds_world() -> AABB:
	if _hero_visual != null and is_instance_valid(_hero_visual) and _hero_visual.has_method("get_presentation_bounds"):
		var local_bounds: Variant = _hero_visual.call("get_presentation_bounds")
		if local_bounds is AABB:
			var local: AABB = local_bounds
			var points := [local.position, local.position + Vector3(local.size.x, 0, 0), local.position + Vector3(0, local.size.y, 0), local.position + Vector3(0, 0, local.size.z), local.end, local.position + Vector3(local.size.x, local.size.y, 0), local.position + Vector3(local.size.x, 0, local.size.z), local.position + Vector3(0, local.size.y, local.size.z)]
			var result := AABB()
			var has_bounds := false
			for point: Vector3 in points:
				var world_point := _hero_visual.global_transform * Transform3D(Basis.IDENTITY, point)
				var position: Vector3 = world_point.origin
				if not has_bounds:
					result = AABB(position, Vector3.ZERO)
					has_bounds = true
				else:
					result = result.expand(position)
			if has_bounds:
				return result
	return AABB(global_position + Vector3(-0.45, 0.0, -0.45), Vector3(0.9, 1.8, 0.9))


func get_presentation_status() -> Dictionary:
	if _hero_visual != null and is_instance_valid(_hero_visual) and _hero_visual.has_method("get_presentation_status"):
		return _hero_visual.call("get_presentation_status") as Dictionary
	return {"fallback": true, "model_path": "capsule_fallback"}


func get_projectile_origin_world() -> Vector3:
	if _hero_visual != null and is_instance_valid(_hero_visual) and _hero_visual.has_method("get_projectile_origin_world"):
		var result: Variant = _hero_visual.call("get_projectile_origin_world")
		if result is Vector3:
			return result
	return global_position + Vector3(0.0, max(1.0, _presentation_height_m * 0.58), 0.0)


func set_current_target_id(value: String) -> void:
	current_target_id = value.strip_edges()
	_refresh_debug_ui()


func set_selected(value: bool) -> void:
	_is_selected = value
	_refresh_markers()


func set_target_marker(value: bool) -> void:
	_is_target_marker = value
	_refresh_markers()


func set_incoming_target_count(value: int) -> void:
	_incoming_target_count = max(0, value)
	_refresh_markers()
	_refresh_debug_ui()


func set_debug_tick(value: int) -> void:
	var next_tick := maxi(0, value)
	if next_tick == _debug_current_tick:
		return
	_debug_current_tick = next_tick
	_refresh_debug_ui()


func set_ui_batching(enabled: bool) -> void:
	_batch_ui_updates = enabled
	if not enabled and _ui_update_pending:
		_ui_update_pending = false
		_refresh_debug_ui()


func set_overhead_health_visible(enabled: bool) -> void:
	if _hp_back != null and _hp_back.visible != enabled:
		_hp_back.visible = enabled
		_hp_fill.visible = enabled


func set_presentation_label_visible(visible: bool) -> void:
	_presentation_label_visible = visible
	if _label != null and is_instance_valid(_label):
		_label.visible = _presentation_label_visible
		_refresh_debug_ui()


func get_presentation_label_anchor_world() -> Vector3:
	# The label layout must project the same normalized height used by the
	# rendered Label3D.  Raid bosses are taller than heroes, so a fixed hero
	# anchor would make collision avoidance place the visible boss label wrong.
	return global_position + Vector3(0.0, _presentation_height_m + _traversal_elevation_m, 0.0)


func set_presentation_label_screen_offset(offset: Vector2) -> void:
	_presentation_label_screen_offset = offset
	if _label == null or not is_instance_valid(_label):
		return
	var base := Vector3(0.0, _presentation_height_m + _traversal_elevation_m, 0.0)
	if _arena_controller != null and is_instance_valid(_arena_controller) and _arena_controller.has_method("presentation_screen_offset_to_world"):
		var anchor := get_presentation_label_anchor_world()
		var world_offset: Variant = _arena_controller.call("presentation_screen_offset_to_world", anchor, offset)
		if world_offset is Vector3:
			_label.position = base + (world_offset as Vector3)
			return
	_label.position = base + Vector3(offset.x * 0.01, -offset.y * 0.01, 0.0)


func snap_to_world_position(world_position_cm: Vector2, preserve_locomotion: bool = false) -> void:
	position_cm = world_position_cm
	_snap_render_position()
	if not preserve_locomotion:
		_is_moving_visual = false
	_last_visual_position_cm = position_cm
	_refresh_transform(0.0)


func set_locomotion_forced(value: bool) -> void:
	_replay_clock_dirty = true
	_forced_locomotion = value


func begin_traversal(state: Dictionary, tick_duration_ms: float) -> void:
	_replay_clock_dirty = true
	# This is presentation state only. The server's MOVE events remain the
	# exclusive source for X/Z, including every segment and any interruption.
	if state.is_empty() or not state.has("start_tick") or not state.has("landing_tick"):
		return
	_active_traversal = state.duplicate(true)
	_traversal_segments.clear()
	_traversal_segments_start_ms = -1.0
	_terminal_airborne_height_m = -1.0
	_terminal_airborne_state.clear()
	_active_traversal["_landed"] = str(state.get("phase", state.get("state", "airborne"))) in ["landed", "landing", "recovery"]
	_traversal_tick_ms = maxf(1.0, tick_duration_ms)
	_is_moving_visual = false
	_update_traversal_visual(_last_replay_time_ms)


func finish_traversal(state: Dictionary, tick_duration_ms: float, interrupted: bool) -> void:
	_replay_clock_dirty = true
	if _active_traversal.is_empty() or str(state.get("traversal_id", "")) != str(_active_traversal.get("traversal_id", "")):
		return
	_traversal_tick_ms = maxf(1.0, tick_duration_ms)
	if interrupted:
		if str(state.get("outcome", "")) == "terminal_airborne":
			# Position remains owned by the server's preceding MOVE/checkpoint;
			# only the recorded terminal height affects the model transform.
			restore_terminal_airborne(state, tick_duration_ms)
			return
		if str(state.get("outcome", "")) == "ballistic_landing":
			# Server controls the remaining trajectory/landing. Keep the visual
			# arc and let a hit/control reaction own the skeleton meanwhile.
			_active_traversal["interrupted"] = true
			if _current_logical_action in ["move", "run", "idle"] and not is_dead:
				play_timed_action("knockback", {"event_time_ms": _last_replay_time_ms})
			_update_traversal_visual(_last_replay_time_ms)
			return
		_active_traversal.clear()
		_set_traversal_elevation(0.0)
		if not is_dead and knockdown_phase == "" and current_control_state == "none" and _action_lock_expired(_last_replay_time_ms):
			play_logical_action("idle")
		return
	_active_traversal["_landed"] = true
	_active_traversal["recovery_until_tick"] = int(state.get("recovery_until_tick", _active_traversal.get("landing_tick", 0)))
	_update_traversal_visual(_last_replay_time_ms)


func restore_terminal_airborne(state: Dictionary, tick_duration_ms: float = 100.0) -> void:
	_replay_clock_dirty = true
	_traversal_tick_ms = maxf(1.0, tick_duration_ms)
	_terminal_airborne_height_m = maxf(0.0, float(state.get("height_cm", 0.0))) * 0.01
	_terminal_airborne_state = state.duplicate(true)
	if _active_traversal.is_empty() and state.has("arc_height_cm"):
		_active_traversal = {"traversal_id": state.get("traversal_id"), "arc_height_cm": state.arc_height_cm}
	_update_traversal_visual(_last_replay_time_ms)


func track_traversal_segment(payload: Dictionary, start_ms: float, duration_ms: float) -> void:
	_replay_clock_dirty = true
	if _active_traversal.is_empty() or str(payload.get("traversal_id", "")) != str(_active_traversal.get("traversal_id", "")):
		return
	var from: Variant = payload.get("from")
	var to: Variant = payload.get("to")
	if not from is Dictionary or not to is Dictionary or not from.has("x") or not from.has("z") or not to.has("x") or not to.has("z"):
		return
	if not is_equal_approx(start_ms, _traversal_segments_start_ms):
		_traversal_segments.clear()
		_traversal_segments_start_ms = start_ms
	_traversal_segments_duration_ms = duration_ms
	_traversal_segments.append({"from": Vector2(from.x, from.z), "to": Vector2(to.x, to.z),
		"traversal_id": payload.get("traversal_id"), "arc_progress_from": payload.get("arc_progress_from"),
		"arc_progress_to": payload.get("arc_progress_to"), "arc_progress_denominator": payload.get("arc_progress_denominator")})
	_update_traversal_visual(_last_replay_time_ms)


func _update_traversal_visual(time_ms: float) -> void:
	if _model_holder == null:
		return
	if _terminal_airborne_height_m >= 0.0:
		var settle_ms: float = float(_terminal_airborne_state.get("settle_tick", _terminal_airborne_state.get("terminal_tick", 0))) * _traversal_tick_ms
		if time_ms < settle_ms and not _traversal_segments.is_empty() and _terminal_airborne_state.has("arc_height_cm"):
			var terminal_timeline: Dictionary = preload("res://scripts/combat_replay/ReplayTraversalTimeline.gd").height_at(_traversal_segments, time_ms, _traversal_segments_start_ms, _traversal_segments_duration_ms, float(_terminal_airborne_state.arc_height_cm))
			if bool(terminal_timeline.get("ok", false)):
				_set_traversal_elevation(float(terminal_timeline.height_cm) * 0.01)
				return
		_set_traversal_elevation(_terminal_airborne_height_m)
		return
	if _active_traversal.is_empty() or is_dead:
		_set_traversal_elevation(0.0)
		return
	var start_ms: float = float(_active_traversal.get("start_tick", 0)) * _traversal_tick_ms
	var end_ms: float = float(_active_traversal.get("landing_tick", 0)) * _traversal_tick_ms
	var landed: bool = bool(_active_traversal.get("_landed", false))
	if landed and time_ms >= float(_active_traversal.get("recovery_until_tick", 0)) * _traversal_tick_ms:
		_active_traversal.clear()
		_set_traversal_elevation(0.0)
		if _action_lock_expired(time_ms):
			play_logical_action("idle")
		return
	var progress: float = clampf((time_ms - start_ms) / maxf(1.0, end_ms - start_ms), 0.0, 1.0)
	var height_m: float = maxf(0.0, float(_active_traversal.get("arc_height_cm", 0.0))) * 0.01
	if not _traversal_segments.is_empty() and time_ms >= _traversal_segments_start_ms and time_ms <= _traversal_segments_start_ms + _traversal_segments_duration_ms:
		var timeline: Dictionary = preload("res://scripts/combat_replay/ReplayTraversalTimeline.gd").height_at(_traversal_segments, time_ms, _traversal_segments_start_ms, _traversal_segments_duration_ms, height_m * 100.0)
		if bool(timeline.get("ok", false)):
			progress = float(timeline.progress)
	_set_traversal_elevation(0.0 if landed else 4.0 * height_m * progress * (1.0 - progress))
	# Reactions and committed attacks always own the model while locked.
	if not bool(_active_traversal.get("interrupted", false)) and knockdown_phase == "" and _action_lock_expired(time_ms) and current_control_state == "none" and _hero_visual != null and _hero_visual.has_method("set_traversal_pose"):
		_hero_visual.call("set_traversal_pose", 1.0 if landed else progress)


func _set_traversal_elevation(height_m: float) -> void:
	if is_equal_approx(_traversal_elevation_m, height_m):
		return
	_traversal_elevation_m = height_m
	if _model_holder != null:
		_model_holder.position.y = height_m
	if _hp_back != null:
		_hp_back.position.y = maxf(1.95, _presentation_height_m - 0.30) + height_m
	if _hp_fill != null:
		_hp_fill.position.y = maxf(1.955, _presentation_height_m - 0.295) + height_m
	if _flash_marker != null:
		_flash_marker.position.y = maxf(0.85, _presentation_height_m * 0.46) + height_m
	set_presentation_label_screen_offset(_presentation_label_screen_offset)


func _start_locomotion(distance_cm: float, duration_ms: float, start_time_ms: float) -> void:
	_locomotion_speed_cm_s = distance_cm * 1000.0 / maxf(1.0, duration_ms)
	if not _active_traversal.is_empty():
		return
	if _forced_locomotion:
		_is_moving_visual = false
		if _current_logical_action in ["move", "run", "idle"]:
			play_timed_action("knockback", {"event_time_ms": start_time_ms, "duration_ms": duration_ms})
		return
	if not _action_lock_expired(start_time_ms):
		return
	if _current_logical_action not in ["move", "run"]:
		play_timed_action("move", {"event_time_ms": start_time_ms})
	_is_moving_visual = true
	_last_move_time_ms = start_time_ms
	if _hero_visual != null and _hero_visual.has_method("set_locomotion_speed"):
		if _hero_visual.has_method("advance_replay_animation_to"):
			_hero_visual.call("advance_replay_animation_to", start_time_ms)
		_hero_visual.call("set_locomotion_speed", _locomotion_speed_cm_s, start_time_ms)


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
	var move_direction: Vector2 = _move_end_cm - _move_start_cm
	if move_direction.length() > _MOVE_EPSILON_CM:
		facing_deg = int(round(rad_to_deg(atan2(move_direction.y, move_direction.x))))
		_start_locomotion(move_direction.length(), duration_ms, start_time_ms)
	else:
		_is_moving_visual = false
		_return_to_idle_if_free(start_time_ms)
	_refresh_transform(start_time_ms)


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
		var ratio: float = segment_distance / total_distance if total_distance > _MOVE_EPSILON_CM else 1.0 / float(max(1, _move_path_points_cm.size() - 1))
		var segment_duration: float = max(1.0, total_duration_ms * ratio)
		_move_path_segment_start_times_ms.append(cursor_ms)
		cursor_ms = min(_move_end_time_ms, cursor_ms + segment_duration)
		_move_path_segment_end_times_ms.append(cursor_ms)

	var first_direction: Vector2 = _move_path_points_cm[1] - _move_path_points_cm[0]
	if first_direction.length_squared() > 0.0 and (total_distance > _MOVE_EPSILON_CM or _forced_locomotion):
		facing_deg = int(round(rad_to_deg(atan2(first_direction.y, first_direction.x))))
		_start_locomotion(total_distance, duration_ms, start_time_ms)
	else:
		_is_moving_visual = false
		_return_to_idle_if_free(start_time_ms)
	_refresh_transform(start_time_ms)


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


func face_world_position(target_position_cm: Vector2) -> void:
	var render_position: Vector2 = get_render_position_cm(_last_replay_time_ms)
	var direction: Vector2 = target_position_cm - render_position
	if direction.length_squared() <= 0.001:
		return
	facing_deg = int(round(rad_to_deg(atan2(direction.y, direction.x))))
	_apply_facing()


func play_logical_action(logical_action: String) -> void:
	play_timed_action(logical_action, {})


func set_warden_phase(phase: int, transition_start_ms: float) -> void:
	_replay_clock_dirty = true
	if is_warden_v2() and _hero_visual != null and _hero_visual.has_method("set_warden_phase"):
		_hero_visual.call("set_warden_phase", phase, transition_start_ms)


func set_warden_state(phase: int, exposure_start_ms: float, exposure_end_ms: float) -> void:
	_replay_clock_dirty = true
	if is_warden_v2() and _hero_visual != null and _hero_visual.has_method("set_warden_state"):
		_hero_visual.call("set_warden_state", phase, exposure_start_ms, exposure_end_ms)


func show_warden_plate_glint(time_ms: float) -> void:
	_replay_clock_dirty = true
	if is_warden_v2() and _hero_visual != null and _hero_visual.has_method("show_warden_plate_glint"):
		_hero_visual.call("show_warden_plate_glint", time_ms)


func set_warden_exposure(start_ms: float, end_ms: float) -> void:
	_replay_clock_dirty = true
	if is_warden_v2() and _hero_visual != null and _hero_visual.has_method("set_warden_exposure"):
		_hero_visual.call("set_warden_exposure", start_ms, end_ms)


func set_warden_telegraph(action: String, origin_cm: Vector2, facing_deg: float, radius_m: float, start_ms: float, impact_ms: float) -> void:
	_replay_clock_dirty = true
	if is_warden_v2() and _hero_visual != null and _hero_visual.has_method("set_warden_telegraph"):
		_hero_visual.call("set_warden_telegraph", action, _server_vector2_cm_to_world_position(origin_cm), facing_deg, radius_m, start_ms, impact_ms)


func is_warden_v2() -> bool:
	return _raid_boss_visual_descriptor.get("visual_key") == "raid_boss.vault_warden_v2" and not bool(_raid_boss_visual_descriptor.get("fallback", false))


func is_warden_special_locked() -> bool:
	return is_warden_v2() and _current_logical_action in ["warden_uppercut", "warden_sweep", "warden_slam"] and not _action_lock_expired(_last_replay_time_ms)


func play_timed_action(logical_action: String, timing: Dictionary = {}) -> void:
	_replay_clock_dirty = true
	var action_key: String = _animation_controller.canonical_action(logical_action)
	if action_key == "":
		action_key = "idle"
	if knockdown_phase != "" and action_key not in ["knockdown_front", "knockdown_back", "get_up", "death"]:
		return
	if is_dead and action_key not in ["death", "knockback"]:
		return
	# An r2 committed punch owns its presentation through recovery. Cancellation
	# and terminal/control actions still take precedence; idle/ambient updates do
	# not erase an in-flight strike just before its authoritative impact.
	if _current_logical_action in _WARDEN_ACTIONS and not _action_lock_expired(_last_replay_time_ms) and not bool(timing.get("interrupt", false)) and action_key not in ["death", "stun_idle", "knockback"] and action_key not in _WARDEN_ACTIONS:
		if action_key.begins_with("hit_") and _hero_visual != null and _hero_visual.has_method("show_warden_hit"):
			_hero_visual.call("show_warden_hit", float(timing.get("event_time_ms", _last_replay_time_ms)))
		return

	_last_replay_time_ms = maxf(_last_replay_time_ms, float(timing.get("event_time_ms", _last_replay_time_ms)))
	if _team_ring != null:
		# A passive evasion during a committed swing is not ATTACK_CANCELLED.
		# The attack clip and its contact clock own the body until release.
		if action_key == "dodge" and _current_logical_action.begins_with("basic_") and not _action_lock_expired(_last_replay_time_ms):
			flash_effect("buff", _last_replay_time_ms)
			return
		if _slip_started_ms >= 0.0:
			_slip_started_ms = -1.0
			_model_holder.rotation.z = 0.0
		if action_key == "dodge":
			_slip_started_ms = _last_replay_time_ms
			_action_lock_until_ms = _last_replay_time_ms + 280.0
		elif action_key == "parry_success":
			flash_effect("buff", _last_replay_time_ms)
	_current_logical_action = action_key
	_update_action_lock(action_key, timing)
	if action_key not in ["run", "move"]:
		_is_moving_visual = false
	_ensure_hero_visual()
	if _hero_visual != null and _hero_visual.has_method("play_action"):
		var action_time: float = maxf(_last_replay_time_ms, float(timing.get("event_time_ms", _last_replay_time_ms)))
		if _hero_visual.has_method("advance_replay_animation_to"):
			_hero_visual.call("advance_replay_animation_to", action_time)
		# The installed combat library has no named parry clips. Without a
		# deliberate fallback the mapper returns Fighting Idle for both parties
		# at contact, and an in-place jog for a successful slip.
		var clip := action_key
		if _team_ring != null:
			match action_key:
				"parry_start", "parry_failed", "dodge": clip = "guard_idle"
				"parry_success": clip = "perfect_block"
				"parry_deflected": clip = "hit_light"
		_hero_visual.call("play_action", clip, timing)
		if _hero_visual.has_method("advance_replay_animation_to"):
			_hero_visual.call("advance_replay_animation_to", action_time)


func update_visual_locomotion(_delta: float) -> void:
	if is_dead or knockdown_phase != "":
		return
	if not _active_traversal.is_empty():
		return
	if is_warden_v2() and current_control_state == "stun":
		if _current_logical_action != "stun_idle":
			play_logical_action("stun_idle")
		return
	var current_position: Vector2 = _display_position_cm
	var moved_cm: float = current_position.distance_to(_last_visual_position_cm)
	_last_visual_position_cm = current_position
	var movement_active: bool = _last_replay_time_ms < _move_end_time_ms and position_cm.distance_to(_move_start_cm) > _MOVE_EPSILON_CM
	if movement_active and moved_cm > 0.05 and not _forced_locomotion:
		_last_move_time_ms = _last_replay_time_ms
		if not _is_moving_visual and _action_lock_expired(_last_replay_time_ms):
			_start_locomotion(_locomotion_speed_cm_s, 1000.0, _last_replay_time_ms)
		return
	if _is_moving_visual and (_last_replay_time_ms >= _move_end_time_ms or _last_replay_time_ms - _last_move_time_ms > 160.0):
		_is_moving_visual = false
		_return_to_idle_if_free(_last_replay_time_ms)
	elif not movement_active and _action_lock_expired(_last_replay_time_ms) and _is_transient_action(_current_logical_action):
		play_logical_action("guard_idle" if guard_active else "idle")


func _return_to_idle_if_free(current_time_ms: float) -> void:
	if is_dead or knockdown_phase != "":
		return
	if not _action_lock_expired(current_time_ms):
		return
	if current_control_state == "stun":
		play_logical_action("stun_idle")
		return
	if _current_logical_action == "run" or _current_logical_action == "move":
		play_logical_action("idle")


func return_to_idle_if_free() -> void:
	_return_to_idle_if_free(_last_replay_time_ms)


func _action_lock_expired(current_time_ms: float) -> bool:
	return current_time_ms >= _action_lock_until_ms


func _is_transient_action(action_key: String) -> bool:
	if action_key == "dodge" and _team_ring != null:
		return true
	return action_key in [
		"parry_start", "parry_success", "parry_failed", "parry_deflected",
		"block_light", "block_heavy", "perfect_block", "guard_break",
		"basic_jab", "basic_cross", "basic_hook", "basic_heavy", "basic_tired_light", "counter_punch",
		"basic_attack",
		"warden_punch_left", "warden_punch_right", "warden_uppercut", "warden_sweep", "warden_slam",
		"skill_cast_start",
		"skill_cast_loop",
		"skill_cast_release",
		"projectile_throw",
		"hit_light",
		"hit_medium",
		"hit_heavy",
		"hit_knockback",
		"hit_arm",
		"hit_leg",
		"hit_body",
		"hit_head",
		"knockback",
	]


func _update_action_lock(action_key: String, timing: Dictionary) -> void:
	var lock_ms: float = 0.0
	for key: String in ["duration_ms", "effective_duration_ms", "cast_duration_ms", "movement_duration_ms", "projectile_travel_ms"]:
		if timing.has(key):
			lock_ms = max(lock_ms, float(timing.get(key, 0.0)))
	var tick_duration_ms: float = float(timing.get("tick_duration_ms", 0.0))
	if tick_duration_ms <= 0.0:
		tick_duration_ms = 100.0
	for key: String in ["cast_time_ticks", "effective_attack_interval_ticks", "projectile_travel_ticks"]:
		if timing.has(key):
			lock_ms = max(lock_ms, float(timing.get(key, 0)) * tick_duration_ms)
	match action_key:
		"parry_start", "parry_success", "parry_failed", "parry_deflected":
			_action_lock_until_ms = _last_replay_time_ms + max(1.0, lock_ms)
		"warden_punch_left", "warden_punch_right", "warden_uppercut", "warden_sweep", "warden_slam":
			_action_lock_until_ms = float(timing.get("event_time_ms", _last_replay_time_ms)) + max(_ACTION_LOCK_DEFAULT_MS, lock_ms)
		"basic_jab", "basic_cross", "basic_hook", "basic_heavy", "basic_tired_light", "counter_punch":
			if timing.has("arena_contact_ms"):
				_action_lock_until_ms = float(timing.event_time_ms) + lock_ms
			else:
				_action_lock_until_ms = _last_replay_time_ms + max(_ACTION_LOCK_DEFAULT_MS, lock_ms)
		"basic_attack", "skill_cast_start", "skill_cast_loop", "skill_cast_release", "projectile_throw", "block_light", "block_heavy", "perfect_block", "guard_break", "hit_light", "hit_medium", "hit_heavy", "hit_knockback", "hit_arm", "hit_leg", "hit_body", "hit_head", "knockback", "stun_idle":
			_action_lock_until_ms = max(_action_lock_until_ms, _last_replay_time_ms + max(_ACTION_LOCK_DEFAULT_MS, lock_ms))
		"death":
			_action_lock_until_ms = INF
		_:
			if action_key == "idle" or action_key == "run":
				return


func flash_damage(event_time_ms: float = -1.0) -> void:
	_play_flash(Color(1.0, 0.16, 0.12, 0.62), event_time_ms)


func flash_heal(event_time_ms: float = -1.0) -> void:
	_play_flash(Color(0.18, 1.0, 0.40, 0.52), event_time_ms)


func flash_effect(effect_category: String, event_time_ms: float = -1.0) -> void:
	match effect_category:
		"control":
			_play_flash(Color(1.0, 0.52, 0.16, 0.56), event_time_ms)
		"debuff":
			_play_flash(Color(1.0, 0.70, 0.22, 0.50), event_time_ms)
		"buff":
			_play_flash(Color(0.20, 0.88, 1.0, 0.48), event_time_ms)
		_:
			_play_flash(Color(1.0, 1.0, 1.0, 0.42), event_time_ms)


func mark_death() -> void:
	is_dead = true
	runtime_state = "dead"
	play_logical_action("death")
	_refresh_debug_ui()


func _build_visuals() -> void:
	if _model_holder != null:
		return

	_model_holder = Node3D.new()
	_model_holder.name = "ModelHolder"
	add_child(_model_holder)
	_ensure_hero_visual()

	_label = Label3D.new()
	_label.name = "DebugLabel"
	_label.billboard = BaseMaterial3D.BILLBOARD_ENABLED
	_label.position = Vector3(0.0, _presentation_height_m, 0.0)
	_label.font_size = 42
	_label.modulate = Color(0.92, 0.96, 1.0, 1.0)
	_label.visible = _presentation_label_visible
	add_child(_label)

	_hp_back = _box_mesh("HpBack", Vector3(1.0, 0.045, 0.055), Color(0.10, 0.10, 0.12, 0.86))
	_hp_back.position = Vector3(0.0, max(1.95, _presentation_height_m - 0.30), 0.0)
	add_child(_hp_back)

	_hp_fill = _box_mesh("HpFill", Vector3(1.0, 0.052, 0.065), Color(0.20, 0.90, 0.36, 0.92))
	_hp_fill.position = Vector3(0.0, max(1.955, _presentation_height_m - 0.295), 0.005)
	add_child(_hp_fill)

	_selection_marker = _cylinder_marker("SelectionMarker", 0.78, Color(0.14, 0.86, 1.0, 0.34))
	add_child(_selection_marker)

	_target_marker = _cylinder_marker("TargetMarker", 0.95, Color(1.0, 0.92, 0.16, 0.30))
	add_child(_target_marker)

	_flash_marker = _sphere_mesh("FlashMarker", 0.92, Color(1.0, 0.2, 0.2, 0.45))
	_flash_marker.position = Vector3(0.0, max(0.85, _presentation_height_m * 0.46), 0.0)
	_flash_marker.visible = false
	add_child(_flash_marker)

	_refresh_markers()


func _ensure_hero_visual() -> void:
	if _hero_visual != null and is_instance_valid(_hero_visual):
		return
	if _model_holder == null:
		return
	if not _raid_boss_visual_descriptor.is_empty():
		_install_raid_boss_visual()
		return
	var instance: Node = Hero3DScene.instantiate()
	var hero_3d: Node3D = instance as Node3D
	if hero_3d == null:
		instance.queue_free()
		_hero_visual = _build_capsule_placeholder()
		_model_holder.add_child(_hero_visual)
		_warn_missing_visual_once("Hero3D")
		print("[ReplayCombatant3D:%s] visual_model=capsule_fallback reason=Hero3D instantiate failed" % combatant_id)
		return
	hero_3d.name = "Hero3D"
	_model_holder.add_child(hero_3d)
	_hero_visual = hero_3d
	_configure_hero_visual()


func _install_raid_boss_visual() -> void:
	if _model_holder == null:
		return
	var scene_path: String = str(_raid_boss_visual_descriptor.get("scene_path", "")).strip_edges()
	var scene: PackedScene = ResourceLoader.load(scene_path) as PackedScene
	if scene == null:
		# The registry resolves unavailable resources to the dedicated Raid
		# placeholder.  Retain a final defensive fallback in case a local client
		# install is damaged after resolution.
		var fallback: PackedScene = ResourceLoader.load(RaidBossVisualRegistryScript.RAID_BOSS_PLACEHOLDER_SCENE) as PackedScene
		scene = fallback
		print("[ReplayCombatant3D:%s] raid_boss_visual diagnostic=RAID_BOSS_SCENE_LOAD_FAILED path=%s" % [combatant_id, scene_path])
	if scene == null:
		_hero_visual = _build_capsule_placeholder()
		_model_holder.add_child(_hero_visual)
		_warn_missing_visual_once("RaidBossPlaceholder")
		return
	var instance: Node = scene.instantiate()
	var visual: Node3D = instance as Node3D
	if visual == null:
		instance.free()
		_hero_visual = _build_capsule_placeholder()
		_model_holder.add_child(_hero_visual)
		_warn_missing_visual_once("RaidBossVisualNode3D")
		return
	visual.name = "RaidBossVisual"
	# Configure the exact saved local boss before _ready loads its textures.
	if visual.has_method("set_local_texture_limit"):
		visual.call("set_local_texture_limit", _local_raid_texture_limit)
	_model_holder.add_child(visual)
	_hero_visual = visual
	_hero_visual.set_meta("raid_boss_visual", _raid_boss_visual_descriptor.duplicate(true))
	print("[ReplayCombatant3D:%s] raid_boss_visual key=%s path=%s fallback=%s diagnostic=%s" % [
		combatant_id,
		str(_raid_boss_visual_descriptor.get("visual_key", "")),
		scene_path,
		str(bool(_raid_boss_visual_descriptor.get("fallback", false))).to_lower(),
		str(_raid_boss_visual_descriptor.get("diagnostic", "")),
	])


func _configure_combatant_visual() -> void:
	_ensure_hero_visual()
	if _hero_visual == null:
		return
	if _raid_boss_visual_descriptor.is_empty():
		_configure_hero_visual()
		return
	if _hero_visual.has_method("configure_from_snapshot"):
		_hero_visual.call("configure_from_snapshot", {
			"combatant_id": combatant_id,
			"hero_id": hero_id,
			"display_name": display_name,
			"team_id": team_id,
			"snapshot_diagnostics": {"actor_type": "raid_boss"},
		})
	_refresh_presentation_height()
	_log_visual_status_once()


func _configure_hero_visual() -> void:
	_ensure_hero_visual()
	if _hero_visual == null:
		return
	if _hero_visual.has_method("set_base_model_scene_path"):
		_hero_visual.call("set_base_model_scene_path", hero_model_scene_path)
	if _hero_visual.has_method("set_model_scale"):
		_hero_visual.call("set_model_scale", hero_model_scale)
	if _hero_visual.has_method("set_visual_forward_offset"):
		_hero_visual.call("set_visual_forward_offset", model_forward_yaw_offset_deg)
	if _hero_visual.has_method("configure_from_snapshot"):
		_hero_visual.call("configure_from_snapshot", {
			"combatant_id": combatant_id,
			"hero_id": hero_id,
			"display_name": display_name,
			"team_id": team_id,
		})
	_log_visual_status_once()
	_refresh_presentation_height()


func _refresh_presentation_height() -> void:
	if _hero_visual != null and is_instance_valid(_hero_visual) and _hero_visual.has_method("get_presentation_label_height_m"):
		var requested: Variant = _hero_visual.call("get_presentation_label_height_m")
		if requested is float or requested is int:
			_presentation_height_m = max(2.25, float(requested))
	elif _hero_visual != null and is_instance_valid(_hero_visual) and _hero_visual.has_method("get_presentation_bounds"):
		var bounds: Variant = _hero_visual.call("get_presentation_bounds")
		if bounds is AABB:
			_presentation_height_m = max(2.25, (bounds as AABB).end.y + 0.34)
	if _label != null:
		_label.position.y = _presentation_height_m
	if _hp_back != null:
		_hp_back.position.y = max(1.95, _presentation_height_m - 0.30)
	if _hp_fill != null:
		_hp_fill.position.y = max(1.955, _presentation_height_m - 0.295)
	if _flash_marker != null:
		_flash_marker.position.y = max(0.85, _presentation_height_m * 0.46)


func _refresh_transform(current_time_ms: float) -> void:
	_replay_clock_dirty = true
	var render_position_cm: Vector2 = get_render_position_cm(current_time_ms)
	var world_position: Vector3 = _server_vector2_cm_to_world_position(render_position_cm)
	if is_inside_tree():
		global_position = world_position
	else:
		position = world_position
	_apply_facing()


func _apply_facing() -> void:
	_replay_clock_dirty = true
	var direction: Vector3 = ReplayPresentationGeometryScript.server_facing_to_world_direction(float(facing_deg))
	if _model_holder != null:
		HeroModelOrientationScript.face_world_direction(_model_holder, direction)


func _update_team_ring() -> void:
	if team_id not in ["a", "b"] or not is_instance_valid(_arena_controller):
		return
	if not _arena_controller.has_method("is_arena_broadcast") or not _arena_controller.call("is_arena_broadcast"):
		return
	if not is_instance_valid(_team_ring):
		_team_ring = MeshInstance3D.new()
		_team_ring.name = "TeamFootprint"
		var ring := TorusMesh.new()
		ring.inner_radius = 0.39
		ring.outer_radius = 0.43
		ring.rings = 32
		ring.ring_segments = 6
		_team_ring.mesh = ring
		_team_ring.position.y = 0.052
		_team_ring.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
		var material := _material(_team_color(), false)
		material.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
		_team_ring.material_override = material
		add_child(_team_ring)
	_team_ring.visible = not is_dead


func _refresh_debug_ui() -> void:
	_replay_clock_dirty = true
	if _batch_ui_updates:
		_ui_update_pending = true
		return
	_build_visuals()
	if _team_ring == null:
		_update_team_ring()
	else:
		_team_ring.visible = not is_dead
	if _label != null:
		_label.visible = _presentation_label_visible
		var name_text: String = display_name if display_name != "" else combatant_id
		var target_text: String = " T:%s" % current_target_id if current_target_id != "" else ""
		var control_text: String = " %s" % current_control_state.to_upper() if current_control_state != "" and current_control_state != "none" else ""
		var incoming_text: String = " IN:%d" % _incoming_target_count if _incoming_target_count > 0 else ""
		if debug_labels_visible:
			_label.text = "%s\n%d/%d HP sta:%d%s%s%s" % [
				name_text, hp, max_hp, stamina, control_text, target_text, incoming_text,
			]
		elif _team_ring != null:
			_label.modulate = Color("7fe3ff") if team_id == "a" else Color("ffac98")
			_label.outline_modulate = Color("091424")
			_label.outline_size = 12
			_label.text = "%s · %s" % [team_id.to_upper(), name_text.left(16)]
		else:
			_label.text = "%s  %d/%d" % [name_text, hp, max_hp]
	if _hp_fill != null:
		var ratio: float = clamp(float(hp) / float(max(1, max_hp)), 0.0, 1.0)
		_hp_fill.scale = Vector3(max(0.02, ratio), 1.0, 1.0)
		_hp_fill.position.x = -0.5 + (0.5 * ratio)
		# Each actor builds its own material. Tick/debug refreshes can happen
		# hundreds of times in one event batch; keep the GPU resource instead
		# of allocating an identical StandardMaterial3D on every refresh.
		var color := Color(0.92, 0.18, 0.14, 0.95) if ratio < 0.28 else Color(0.20, 0.90, 0.36, 0.92)
		if _team_ring != null:
			color = Color("f6c75d") if ratio < 0.28 else _team_color()
		var material := _hp_fill.material_override as StandardMaterial3D
		if material == null:
			_hp_fill.material_override = _material(color, true)
		elif material.albedo_color != color:
			material.albedo_color = color


func _refresh_markers() -> void:
	if _selection_marker != null:
		_selection_marker.visible = _is_selected
	if _target_marker != null:
		_target_marker.visible = _is_target_marker or (_incoming_target_count > 0 and _team_ring == null)


func _play_flash(color: Color, event_time_ms: float = -1.0) -> void:
	_build_visuals()
	if _flash_marker == null:
		return
	_flash_started_ms = event_time_ms if event_time_ms >= 0.0 else _last_replay_time_ms
	_flash_color = color
	var settings := get_node_or_null("/root/ClientSettings") if is_inside_tree() else null
	_flash_reduced_motion = settings != null and settings.reduced_motion_enabled()
	_flash_color.a = minf(color.a, 0.09 if _flash_reduced_motion else 0.18)
	if _flash_material == null:
		_flash_material = _material(_flash_color, true)
		_flash_material.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
		_flash_marker.material_override = _flash_material
	_flash_marker.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	_replay_clock_dirty = true
	_update_contact_flash(_last_replay_time_ms)


func _update_contact_flash(time_ms: float) -> void:
	if _flash_marker == null or _flash_material == null:
		return
	var age := time_ms - _flash_started_ms
	_flash_marker.visible = _flash_started_ms >= 0.0 and age >= 0.0 and age < 180.0
	if not _flash_marker.visible:
		return
	var progress := clampf(age / 180.0, 0.0, 1.0)
	var color := _flash_color
	color.a *= 1.0 - progress
	_flash_material.albedo_color = color
	_flash_marker.scale = Vector3.ONE * (0.46 if _flash_reduced_motion else lerpf(0.35, 0.70, progress))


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
		var start_point: Vector2 = _move_path_points_cm[index]
		var end_point: Vector2 = _move_path_points_cm[index + 1]
		var direction: Vector2 = end_point - start_point
		if direction.length() > _MOVE_EPSILON_CM:
			facing_deg = int(round(rad_to_deg(atan2(direction.y, direction.x))))
		_display_position_cm = start_point.lerp(end_point, progress)
		return _display_position_cm

	_display_position_cm = position_cm
	return _display_position_cm


func _box_mesh(node_name: String, box_size: Vector3, color: Color) -> MeshInstance3D:
	var mesh_instance: MeshInstance3D = MeshInstance3D.new()
	mesh_instance.name = node_name
	var box: BoxMesh = BoxMesh.new()
	box.size = box_size
	mesh_instance.mesh = box
	mesh_instance.material_override = _material(color, true)
	return mesh_instance


func _sphere_mesh(node_name: String, radius: float, color: Color) -> MeshInstance3D:
	var mesh_instance: MeshInstance3D = MeshInstance3D.new()
	mesh_instance.name = node_name
	var sphere: SphereMesh = SphereMesh.new()
	sphere.radius = radius
	sphere.height = radius * 2.0
	mesh_instance.mesh = sphere
	mesh_instance.material_override = _material(color, true)
	return mesh_instance


func _cylinder_marker(node_name: String, radius: float, color: Color) -> MeshInstance3D:
	var mesh_instance: MeshInstance3D = MeshInstance3D.new()
	mesh_instance.name = node_name
	var cylinder: CylinderMesh = CylinderMesh.new()
	cylinder.top_radius = radius
	cylinder.bottom_radius = radius
	cylinder.height = 0.025
	mesh_instance.mesh = cylinder
	mesh_instance.position = Vector3(0.0, 0.025, 0.0)
	mesh_instance.material_override = _material(color, true)
	return mesh_instance


func _build_capsule_placeholder() -> Node3D:
	var root: Node3D = Node3D.new()
	root.name = "CapsuleFallback"

	var body: MeshInstance3D = MeshInstance3D.new()
	body.name = "Body"
	var capsule: CapsuleMesh = CapsuleMesh.new()
	capsule.radius = 0.35
	capsule.height = 1.6
	body.mesh = capsule
	body.position = Vector3(0.0, 0.85, 0.0)
	body.material_override = _material(_team_color(), false)
	root.add_child(body)

	return root


func _team_color() -> Color:
	match team_id.strip_edges().to_lower():
		"a", "team_a":
			return Color(0.16, 0.72, 0.95, 1.0)
		"b", "team_b":
			return Color(0.90, 0.24, 0.18, 1.0)
		_:
			return Color(0.84, 0.86, 0.72, 1.0)


func _material(color: Color, transparent: bool) -> StandardMaterial3D:
	var material: StandardMaterial3D = StandardMaterial3D.new()
	material.albedo_color = color
	material.roughness = 0.62
	if transparent:
		material.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	return material


func _warn_missing_visual_once(key: String) -> void:
	if _missing_visual_warnings.has(key):
		return
	_missing_visual_warnings[key] = true
	push_warning("[ReplayCombatant3D:%s] Could not instantiate visual '%s'; using capsule fallback." % [
		combatant_id,
		key,
	])


func _log_visual_status_once() -> void:
	if _visual_status_logged:
		return
	_visual_status_logged = true
	if _hero_visual != null and _hero_visual.has_method("get_presentation_status"):
		var presentation_status: Dictionary = _hero_visual.call("get_presentation_status") as Dictionary
		print("[ReplayCombatant3D:%s] visual_model=%s fallback=%s native_animation=%s diagnostic=%s" % [
			combatant_id,
			str(presentation_status.get("model_path", "")),
			str(bool(presentation_status.get("fallback", false))).to_lower(),
			str(presentation_status.get("native_animation", "")),
			str(presentation_status.get("diagnostic", "")),
		])
		return
	if _hero_visual != null and _hero_visual.has_method("get_visual_status"):
		var status: Dictionary = _hero_visual.call("get_visual_status") as Dictionary
		print("[ReplayCombatant3D:%s] visual_model=%s fallback=%s animation_player=%s forward_offset=%.1f" % [
			combatant_id,
			str(status.get("model_path", "")),
			str(status.get("uses_fallback", false)),
			str(status.get("has_animation_player", false)),
			model_forward_yaw_offset_deg,
		])
	else:
		print("[ReplayCombatant3D:%s] visual_model=%s fallback=%s animation_player=false forward_offset=%.1f" % [
			combatant_id,
			"capsule_fallback",
			str(true),
			model_forward_yaw_offset_deg,
		])


func _server_vector2_cm_to_world_position(pos_cm: Vector2) -> Vector3:
	if _arena_controller != null and _arena_controller.has_method("server_cm_to_world_position"):
		var result: Variant = _arena_controller.call("server_cm_to_world_position", {"x": pos_cm.x, "z": pos_cm.y})
		if result is Vector3:
			return result
	return CombatReplayArena3DScript.server_vector2_cm_to_godot_position(pos_cm)


func set_knockdown_phase(value: String) -> void:
	_replay_clock_dirty = true
	var was_downed: bool = knockdown_phase != ""
	knockdown_phase = value
	if was_downed and value == "":
		_action_lock_until_ms = _last_replay_time_ms


func set_guard_active(value: bool) -> void:
	_replay_clock_dirty = true
	guard_active = value
