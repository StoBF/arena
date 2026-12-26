extends Node3D

const CombatReplayArena3DScript := preload("res://scripts/combat_replay/CombatReplayArena3D.gd")
const HeroAnimationControllerScript := preload("res://scripts/presentation/HeroAnimationController.gd")
const Hero3DScene := preload("res://scenes/presentation/Hero3D.tscn")

const _DEFAULT_MOVE_DURATION_MS := 180.0
const _MOVE_EPSILON_CM := 2.0
const _ACTION_LOCK_DEFAULT_MS := 420.0

@export_file("*.glb", "*.gltf", "*.fbx", "*.tscn") var hero_model_scene_path: String = "res://3d_models/Character/Fight_idle/exported-model (1).glb"
@export var model_forward_yaw_offset_deg: float = 180.0
@export var hero_model_scale: float = 1.0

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
var is_dead: bool = false

var _animation_controller: HeroAnimationControllerScript = HeroAnimationControllerScript.new()
var _model_holder: Node3D
var _hero_visual: Node3D
var _label: Label3D
var _hp_back: MeshInstance3D
var _hp_fill: MeshInstance3D
var _selection_marker: MeshInstance3D
var _target_marker: MeshInstance3D
var _flash_marker: MeshInstance3D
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
var _last_replay_time_ms: float = 0.0
var _arena_controller: Node
var _is_moving_visual: bool = false
var _last_visual_position_cm: Vector2 = Vector2.ZERO
var _last_move_time_ms: float = 0.0
var _action_lock_until_ms: float = 0.0


func _ready() -> void:
	_build_visuals()
	_snap_render_position()
	_refresh_transform(0.0)
	_refresh_debug_ui()
	play_logical_action("idle")


func configure_from_snapshot(snapshot: Dictionary) -> void:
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
	_configure_hero_visual()
	play_logical_action("death" if is_dead else "idle")


func apply_runtime_state(state: Dictionary) -> void:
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


func set_replay_time(current_time_ms: float) -> void:
	_last_replay_time_ms = max(0.0, current_time_ms)
	_refresh_transform(current_time_ms)
	update_visual_locomotion(0.0)


func set_arena_controller(arena_controller: Node) -> void:
	_arena_controller = arena_controller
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
	_debug_current_tick = max(0, value)
	_refresh_debug_ui()


func snap_to_world_position(world_position_cm: Vector2) -> void:
	position_cm = world_position_cm
	_snap_render_position()
	_is_moving_visual = false
	_last_visual_position_cm = position_cm
	_refresh_transform(0.0)


func move_to_world_position(
	world_position_cm: Vector2,
	start_time_ms: float,
	duration_ms: float = _DEFAULT_MOVE_DURATION_MS,
) -> void:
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
		_is_moving_visual = true
		_last_move_time_ms = start_time_ms
		play_logical_action("move")
	else:
		_is_moving_visual = false
		_return_to_idle_if_free(start_time_ms)
	_refresh_transform(start_time_ms)


func get_render_position_cm(current_time_ms: float) -> Vector2:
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


func play_timed_action(logical_action: String, timing: Dictionary = {}) -> void:
	var action_key: String = _animation_controller.canonical_action(logical_action)
	if action_key == "":
		action_key = "idle"
	if is_dead and action_key not in ["death", "knockback"]:
		return

	_current_logical_action = action_key
	_update_action_lock(action_key, timing)
	if action_key != "run":
		_is_moving_visual = false
	_ensure_hero_visual()
	if _hero_visual != null and _hero_visual.has_method("play_action"):
		_hero_visual.call("play_action", action_key, timing)


func update_visual_locomotion(_delta: float) -> void:
	if is_dead:
		return
	var current_position: Vector2 = _display_position_cm
	var moved_cm: float = current_position.distance_to(_last_visual_position_cm)
	_last_visual_position_cm = current_position
	var movement_active: bool = _last_replay_time_ms < _move_end_time_ms and position_cm.distance_to(_move_start_cm) > _MOVE_EPSILON_CM
	if movement_active and moved_cm > 0.05:
		_last_move_time_ms = _last_replay_time_ms
		if not _is_moving_visual and _action_lock_expired(_last_replay_time_ms):
			_is_moving_visual = true
			play_logical_action("move")
		return
	if _is_moving_visual and (_last_replay_time_ms >= _move_end_time_ms or _last_replay_time_ms - _last_move_time_ms > 160.0):
		_is_moving_visual = false
		_return_to_idle_if_free(_last_replay_time_ms)
	elif not movement_active and _action_lock_expired(_last_replay_time_ms) and _is_transient_action(_current_logical_action):
		play_logical_action("idle")


func _return_to_idle_if_free(current_time_ms: float) -> void:
	if is_dead:
		return
	if not _action_lock_expired(current_time_ms):
		return
	if current_control_state == "stun":
		play_logical_action("stun_idle")
		return
	if _current_logical_action == "run" or _current_logical_action == "move":
		play_logical_action("idle")


func _action_lock_expired(current_time_ms: float) -> bool:
	return current_time_ms >= _action_lock_until_ms


func _is_transient_action(action_key: String) -> bool:
	return action_key in [
		"basic_attack",
		"skill_cast_start",
		"skill_cast_loop",
		"skill_cast_release",
		"projectile_throw",
		"hit_body",
		"hit_head",
		"knockback",
	]


func _update_action_lock(action_key: String, timing: Dictionary) -> void:
	var lock_ms: float = 0.0
	if timing.has("duration_ms"):
		lock_ms = float(timing.get("duration_ms", 0.0))
	elif timing.has("cast_time_ticks"):
		lock_ms = float(timing.get("cast_time_ticks", 0)) * 100.0
	match action_key:
		"basic_attack", "skill_cast_start", "skill_cast_loop", "skill_cast_release", "projectile_throw", "hit_body", "hit_head", "knockback", "stun_idle":
			_action_lock_until_ms = max(_action_lock_until_ms, _last_replay_time_ms + max(_ACTION_LOCK_DEFAULT_MS, lock_ms))
		"death":
			_action_lock_until_ms = INF
		_:
			if action_key == "idle" or action_key == "run":
				return


func flash_damage() -> void:
	_play_flash(Color(1.0, 0.16, 0.12, 0.62))
	play_logical_action("hit_body")


func flash_heal() -> void:
	_play_flash(Color(0.18, 1.0, 0.40, 0.52))


func flash_effect(effect_category: String) -> void:
	match effect_category:
		"control":
			_play_flash(Color(1.0, 0.52, 0.16, 0.56))
		"debuff":
			_play_flash(Color(1.0, 0.70, 0.22, 0.50))
		"buff":
			_play_flash(Color(0.20, 0.88, 1.0, 0.48))
		_:
			_play_flash(Color(1.0, 1.0, 1.0, 0.42))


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
	_label.position = Vector3(0.0, 2.25, 0.0)
	_label.font_size = 42
	_label.modulate = Color(0.92, 0.96, 1.0, 1.0)
	add_child(_label)

	_hp_back = _box_mesh("HpBack", Vector3(1.0, 0.045, 0.055), Color(0.10, 0.10, 0.12, 0.86))
	_hp_back.position = Vector3(0.0, 1.95, 0.0)
	add_child(_hp_back)

	_hp_fill = _box_mesh("HpFill", Vector3(1.0, 0.052, 0.065), Color(0.20, 0.90, 0.36, 0.92))
	_hp_fill.position = Vector3(0.0, 1.955, 0.005)
	add_child(_hp_fill)

	_selection_marker = _cylinder_marker("SelectionMarker", 0.78, Color(0.14, 0.86, 1.0, 0.34))
	add_child(_selection_marker)

	_target_marker = _cylinder_marker("TargetMarker", 0.95, Color(1.0, 0.92, 0.16, 0.30))
	add_child(_target_marker)

	_flash_marker = _sphere_mesh("FlashMarker", 0.92, Color(1.0, 0.2, 0.2, 0.45))
	_flash_marker.position = Vector3(0.0, 0.85, 0.0)
	_flash_marker.visible = false
	add_child(_flash_marker)

	_refresh_markers()


func _ensure_hero_visual() -> void:
	if _hero_visual != null and is_instance_valid(_hero_visual):
		return
	if _model_holder == null:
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


func _refresh_transform(current_time_ms: float) -> void:
	var render_position_cm: Vector2 = get_render_position_cm(current_time_ms)
	var world_position: Vector3 = _server_vector2_cm_to_world_position(render_position_cm)
	if is_inside_tree():
		global_position = world_position
	else:
		position = world_position
	_apply_facing()


func _apply_facing() -> void:
	var radians: float = deg_to_rad(float(facing_deg))
	var direction: Vector2 = Vector2(cos(radians), sin(radians))
	if _model_holder != null:
		_model_holder.rotation.y = atan2(-direction.x, -direction.y)


func _refresh_debug_ui() -> void:
	_build_visuals()
	if _label != null:
		var name_text: String = display_name if display_name != "" else combatant_id
		var target_text: String = " T:%s" % current_target_id if current_target_id != "" else ""
		var control_text: String = " %s" % current_control_state.to_upper() if current_control_state != "" and current_control_state != "none" else ""
		var incoming_text: String = " IN:%d" % _incoming_target_count if _incoming_target_count > 0 else ""
		_label.text = "%s\n%d/%d HP sta:%d%s%s%s" % [
			name_text,
			hp,
			max_hp,
			stamina,
			control_text,
			target_text,
			incoming_text,
		]
	if _hp_fill != null:
		var ratio: float = clamp(float(hp) / float(max(1, max_hp)), 0.0, 1.0)
		_hp_fill.scale = Vector3(max(0.02, ratio), 1.0, 1.0)
		_hp_fill.position.x = -0.5 + (0.5 * ratio)
		_hp_fill.material_override = _material(Color(0.92, 0.18, 0.14, 0.95) if ratio < 0.28 else Color(0.20, 0.90, 0.36, 0.92), true)


func _refresh_markers() -> void:
	if _selection_marker != null:
		_selection_marker.visible = _is_selected
	if _target_marker != null:
		_target_marker.visible = _is_target_marker or _incoming_target_count > 0


func _play_flash(color: Color) -> void:
	_build_visuals()
	if _flash_marker == null:
		return
	_flash_marker.visible = true
	_flash_marker.scale = Vector3.ONE * 0.55
	_flash_marker.material_override = _material(color, true)
	if not is_inside_tree():
		return
	var tween: Tween = create_tween()
	tween.tween_property(_flash_marker, "scale", Vector3.ONE * 1.35, 0.18)
	tween.tween_callback(func() -> void:
		if _flash_marker != null:
			_flash_marker.visible = false
	)


func _snap_render_position() -> void:
	_display_position_cm = position_cm
	_move_start_cm = position_cm
	_move_end_cm = position_cm
	_move_start_time_ms = 0.0
	_move_end_time_ms = 0.0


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
