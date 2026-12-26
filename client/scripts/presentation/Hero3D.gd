extends Node3D

const HeroCombatLibrary := preload("res://scripts/presentation/HeroCombatAnimationLibrary.gd")
const CombatAnimationMapperScript := preload("res://scripts/combat_replay/CombatAnimationMapper.gd")
const HeroAnimationControllerScript := preload("res://scripts/presentation/HeroAnimationController.gd")
const HeroModelOrientationScript := preload("res://scripts/presentation/HeroModelOrientation.gd")
const ReplayPresentationGeometryScript := preload("res://scripts/presentation/ReplayPresentationGeometry.gd")

@export_file("*.glb", "*.gltf", "*.fbx", "*.tscn") var base_model_scene_path: String = "res://3d_models/Character/Fight_idle/exported-model (1).glb"
@export_file("*.glb", "*.gltf", "*.fbx", "*.tscn") var preview_idle_model_path: String = "res://3d_models/Character/Fight_idle/exported-model (1).glb"
@export var visual_forward_offset_deg: float = 180.0
@export var preview_model_rotation_offset_degrees: Vector3 = Vector3.ZERO
@export var model_scale: float = 1.0
@export var canonical_height_m: float = 1.80
@export var normalize_model_scale: bool = true
@export var allow_preview_source_without_idle: bool = false
@export var min_model_scale: float = 0.25
@export var max_model_scale: float = 4.0
@export var install_action_animation_library: bool = true

const _PREVIEW_IDLE_CANDIDATES: Array[String] = [
	"Fighting Idle",
	"Fight_idle",
	"Fight Idle",
	"idle",
	"Idle",
	"Stand",
]
const _PREVIEW_FALLBACK_IDLE_CANDIDATES: Array[String] = [
	"res://3d_models/Character/Idle_fwd_Loop/exported-model.glb",
	"res://3d_models/Character/Idle_breake/exported-model.glb",
	"res://3d_models/Character/Stand/Idle.fbx",
	"res://3d_models/Character/Stand/exported-model.glb",
]
const _PREVIEW_IDLE_EXCLUDED_TOKENS: Array[String] = [
	"attack",
	"punch",
	"hit",
	"knock",
	"death",
	"shoot",
	"throw",
	"bow",
	"skill",
	"cast",
	"dush",
	"dash",
	"run",
	"walk",
	"fwd",
]

var hero_id: int = 0
var display_name: String = ""
var team_id: String = ""

var _mapper: CombatAnimationMapperScript = CombatAnimationMapperScript.new()
var _animation_controller: HeroAnimationControllerScript = HeroAnimationControllerScript.new()
var _model_pivot: Node3D
var _model_holder: Node3D
var _model_instance: Node3D
var _scene_cache: Dictionary = {}
var _warning_keys: Dictionary = {}
var _libraries_installed: bool = false
var _loaded_model_path: String = ""
var _loaded_model_is_preview_asset: bool = false
var _preview_mode: bool = false
var _preview_idle_animation: StringName = StringName("")
var _preview_idle_player: AnimationPlayer
var _current_action: String = "idle"
var _preview_loop_check_elapsed: float = 0.0
var _normalized_model_scale: float = 1.0
var _ground_offset_m: float = 0.0
var _presentation_aabb: AABB = AABB(Vector3.ZERO, Vector3.ONE)


func _ready() -> void:
	set_process(false)
	ClientSettings.settings_changed.connect(_on_presentation_preferences_changed)
	_cache_nodes()
	_refresh_visual_forward_offset()
	_ensure_model_loaded()
	print("[Hero3D] ready path=%s script=%s" % [_node_path(self), _script_path()])


func _on_presentation_preferences_changed(_settings: Dictionary) -> void:
	if _preview_mode:
		_play_preview_idle_loop()


func _process(delta: float) -> void:
	if not _preview_mode:
		return
	_preview_loop_check_elapsed += delta
	if _preview_loop_check_elapsed < 5.0:
		return
	_preview_loop_check_elapsed = 0.0
	_verify_preview_idle_loop()


func configure_from_hero(hero: Dictionary) -> void:
	hero_id = int(hero.get("id", hero.get("hero_id", hero_id)))
	display_name = str(hero.get("name", hero.get("display_name", display_name)))
	team_id = str(hero.get("team_id", team_id))
	if _preview_mode:
		_ensure_preview_model_loaded()
	else:
		_ensure_model_loaded()


func configure_from_snapshot(snapshot: Dictionary) -> void:
	hero_id = int(snapshot.get("hero_id", hero_id))
	display_name = str(snapshot.get("display_name", snapshot.get("name", display_name)))
	team_id = str(snapshot.get("team_id", team_id))
	if _preview_mode:
		_ensure_preview_model_loaded()
	else:
		_ensure_model_loaded()


func set_visual_forward_offset(value: float) -> void:
	visual_forward_offset_deg = value
	_refresh_visual_forward_offset()


func set_base_model_scene_path(value: String) -> void:
	var normalized: String = value.strip_edges()
	if normalized == base_model_scene_path:
		return
	base_model_scene_path = normalized
	_libraries_installed = false
	_load_model_path(base_model_scene_path, false)
	if install_action_animation_library:
		_install_action_libraries()


func set_model_scale(value: float) -> void:
	model_scale = max(0.05, value)
	_apply_model_visual_transform()


func get_presentation_bounds() -> AABB:
	return _presentation_aabb


func get_presentation_status() -> Dictionary:
	return {
		"model_path": _loaded_model_path,
		"native_height_m": _presentation_aabb.size.y / max(0.0001, _normalized_model_scale),
		"canonical_height_m": canonical_height_m,
		"scale_multiplier": model_scale,
		"normalized_scale": _normalized_model_scale,
		"effective_scale": _effective_model_scale(),
		"ground_offset_m": _ground_offset_m,
		"aabb": _presentation_aabb,
		"forward_correction_deg": visual_forward_offset_deg,
		"animation_policy": _animation_controller.action_policy(_current_action),
	}


func get_visual_status() -> Dictionary:
	var has_player: bool = false
	if _model_instance != null and is_instance_valid(_model_instance):
		has_player = _mapper.find_animation_player(_model_instance) != null
	return {
		"hero_id": hero_id,
		"model_path": _loaded_model_path,
		"uses_fallback": _model_instance != null and _model_instance.name == "CapsuleFallback",
		"has_animation_player": has_player,
	}


func set_team_id(value: String) -> void:
	team_id = value


func set_facing_deg(value: int) -> void:
	var direction: Vector3 = ReplayPresentationGeometryScript.server_facing_to_world_direction(float(value))
	HeroModelOrientationScript.face_world_direction(self, direction)


func face_world_position(target_position: Vector3) -> void:
	HeroModelOrientationScript.face_world_position(self, target_position)


func set_preview_pose(preview_yaw_deg: float = 180.0) -> void:
	_preview_mode = true
	_preview_loop_check_elapsed = 0.0
	set_process(true)
	_current_action = "idle"
	_ensure_preview_model_loaded()
	print("[Hero3D] set_preview_pose called path=%s model_loaded=%s" % [
		_node_path(self),
		str(_model_instance != null and is_instance_valid(_model_instance)).to_lower(),
	])
	HeroModelOrientationScript.set_preview_pose(self, preview_yaw_deg)
	_reset_model_hierarchy_for_preview()
	_play_preview_idle_loop()


func play_idle_loop() -> void:
	play_preview_idle_loop()


func play_action(logical_action: String, timing: Dictionary = {}) -> void:
	_ensure_model_loaded()
	if _model_instance == null:
		return
	var action_key: String = _animation_controller.canonical_action(logical_action)
	if action_key == "":
		action_key = "idle"
	_current_action = action_key
	if _preview_mode and action_key == "idle":
		_play_preview_idle_loop()
		return
	if _preview_mode:
		print("[Hero3D] blocked non-preview animation in preview_mode action=%s" % action_key)
		return
	if action_key != "idle":
		_preview_mode = false
		set_process(false)
	_replay_animation_pose_dirty = true
	_animation_controller.play_action(_model_instance, action_key, timing)
	var window_ms: float = _animation_controller.duration_ms(timing)
	_replay_animation_deadline_ms = -1.0
	_punch_phase = -1.0
	if timing.has("arena_contact_ms") and _PUNCH_CONTACT.has(action_key) and window_ms > 0.0:
		var player := _mapper.find_animation_player(_model_instance)
		if player != null and str(player.current_animation) == "combat/" + action_key:
			_punch_start_ms = float(timing.event_time_ms)
			_punch_contact_ms = float(timing.arena_contact_ms)
			if _punch_start_ms <= _punch_contact_ms and _punch_contact_ms < _punch_start_ms + window_ms:
				_punch_phase = float(_PUNCH_CONTACT[action_key])
				if action_key == "basic_hook":
					_capture_hook_stance(player)
				_replay_animation_deadline_ms = _punch_start_ms + window_ms
				return
	if _replay_animation_time_ms >= 0.0 and window_ms > 0.0 and not _mapper.action_loops(action_key):
		_replay_animation_deadline_ms = maxf(_replay_animation_time_ms, float(timing.get("event_time_ms", _replay_animation_time_ms))) + window_ms


func set_locomotion_speed(speed_cm_s: float, _time_ms: float) -> void:
	# The existing in-place jog is the only locomotion clip. Vary its cadence
	# with authoritative segment speed; replay owns translation and the clock.
	if _current_action != "move" or _model_instance == null:
		return
	var player: AnimationPlayer = _mapper.find_animation_player(_model_instance)
	if player != null:
		player.speed_scale = clampf(speed_cm_s / 160.0, 0.4, 1.8)


func set_traversal_pose(progress: float) -> void:
	# Start from the existing airborne clip, then add distinct crouch/tuck/land
	# skeleton poses. Only bones change; replay owns the world-space root.
	if _model_instance == null:
		return
	_replay_animation_pose_dirty = true
	var player: AnimationPlayer = _mapper.find_animation_player(_model_instance)
	if player == null or not player.has_animation("combat/stun_idle"):
		return
	if _current_action != "traversal" or player.current_animation != "combat/stun_idle":
		_current_action = "traversal"
		player.play("combat/stun_idle")
		player.pause()
	var clip: Animation = player.get_animation("combat/stun_idle")
	player.seek(clampf(progress, 0.0, 1.0) * clip.length, true)
	var skeleton: Skeleton3D = _find_traversal_skeleton(_model_instance)
	if skeleton == null:
		return
	var p := clampf(progress, 0.0, 1.0)
	var airborne := sin(PI * p)
	var crouch := (1.0 - smoothstep(0.0, 0.25, p)) + smoothstep(0.70, 1.0, p)
	for pose: Array in [
		["thigh_l", -0.35 * crouch - 0.45 * airborne],
		["thigh_r", -0.35 * crouch - 0.28 * airborne],
		["calf_l", 0.65 * crouch + 0.70 * airborne],
		["calf_r", 0.65 * crouch + 0.55 * airborne],
		["spine_01", 0.16 * crouch - 0.12 * airborne],
	]:
		var index: int = skeleton.find_bone(str(pose[0]))
		if index >= 0:
			var base: Quaternion = skeleton.get_bone_pose_rotation(index)
			skeleton.set_bone_pose_rotation(index, base * Quaternion(Vector3.RIGHT, float(pose[1])))


func _find_traversal_skeleton(node: Node) -> Skeleton3D:
	if node is Skeleton3D:
		return node as Skeleton3D
	for child: Node in node.get_children():
		var found: Skeleton3D = _find_traversal_skeleton(child)
		if found != null:
			return found
	return null


func _cache_nodes() -> void:
	_model_pivot = get_node_or_null("ModelPivot") as Node3D
	if _model_pivot == null:
		_model_pivot = Node3D.new()
		_model_pivot.name = "ModelPivot"
		add_child(_model_pivot)
	_model_holder = _model_pivot.get_node_or_null("ModelHolder") as Node3D
	if _model_holder == null:
		_model_holder = Node3D.new()
		_model_holder.name = "ModelHolder"
		_model_pivot.add_child(_model_holder)


func _refresh_visual_forward_offset() -> void:
	_cache_nodes()
	HeroModelOrientationScript.apply_model_forward_correction(_model_pivot, visual_forward_offset_deg)


func _reset_model_hierarchy_for_preview() -> void:
	_cache_nodes()
	HeroModelOrientationScript.apply_model_forward_correction(_model_pivot, visual_forward_offset_deg)
	if _model_holder != null:
		_model_holder.transform = Transform3D.IDENTITY
	if _model_instance != null and is_instance_valid(_model_instance):
		_model_instance.position = Vector3.ZERO
		_model_instance.rotation_degrees = preview_model_rotation_offset_degrees
		_apply_model_visual_transform()
	_log_model_runtime_inspection("preview_reset")


func _play_preview_idle_loop() -> void:
	if _model_instance == null or not is_instance_valid(_model_instance):
		return
	var player: AnimationPlayer = _mapper.find_animation_player(_model_instance)
	if player == null:
		_warn_once("preview_idle_player_missing", "[Hero3D] Preview idle unavailable: no AnimationPlayer.")
		return

	var idle_name: StringName = _select_preview_idle_animation(player)
	if idle_name == StringName(""):
		_warn_once("preview_idle_missing", "[Hero3D] Preview idle unavailable: no animations found.")
		return

	var source_label: String = "native"
	if str(idle_name).begins_with("combat/"):
		source_label = "combat_library"
	var loop_applied: bool = _force_animation_loop(player, idle_name)
	player.speed_scale = 1.0
	if player.is_playing():
		player.stop()
	_preview_idle_player = player
	_preview_idle_animation = idle_name
	_connect_preview_idle_finished(player)
	player.play(idle_name)
	if _preview_mode and ClientSettings.reduced_motion_enabled():
		player.advance(0.0)
		player.pause()
		set_process(false)
	else:
		set_process(_preview_mode)
	print("[Hero3D] preview idle selected source=%s animation=%s" % [
		source_label,
		str(idle_name),
	])
	print("[Hero3D] Preview pose applied model=%s animation=%s loop=%s forward_offset=%.1f" % [
		_loaded_model_path,
		str(idle_name),
		str(loop_applied).to_lower(),
		visual_forward_offset_deg,
	])
	_log_animation_runtime_state(player, idle_name)


func play_preview_idle_loop() -> void:
	_preview_mode = true
	_current_action = "idle"
	set_process(true)
	_ensure_preview_model_loaded()
	_play_preview_idle_loop()


func _select_preview_idle_animation(player: AnimationPlayer) -> StringName:
	var native_animations: Array[String] = _native_animation_names(player)
	print("[Hero3D] preview native animations=%s" % [str(native_animations)])
	var native_idle: StringName = _select_native_preview_idle_animation(player)
	if native_idle != StringName(""):
		return native_idle

	if player.has_animation(StringName("combat/idle")):
		return StringName("combat/idle")

	return StringName("")


func _select_native_preview_idle_animation(player: AnimationPlayer) -> StringName:
	if player == null:
		return StringName("")
	for candidate: String in _PREVIEW_IDLE_CANDIDATES:
		if _is_combat_library_animation(candidate):
			continue
		var candidate_name: StringName = StringName(candidate)
		if player.has_animation(candidate_name):
			return candidate_name

	for animation_name: String in _native_animation_names(player):
		var normalized_name: String = _normalize_animation_name(animation_name)
		if normalized_name.contains("idle") and not _looks_like_one_shot_animation(animation_name):
			return StringName(animation_name)

	# Some imported Mixamo GLBs use generic names even when the folder/asset is
	# the idle source. Accept that only for explicitly loaded preview assets.
	if _loaded_model_is_preview_asset:
		for animation_name: String in _native_animation_names(player):
			if not _looks_like_one_shot_animation(animation_name):
				return StringName(animation_name)
	return StringName("")


func _has_valid_native_preview_idle(player: AnimationPlayer) -> bool:
	return _select_native_preview_idle_animation(player) != StringName("")


func _preview_source_is_invalid(player: AnimationPlayer) -> bool:
	if player == null:
		return false
	var native_animations: Array[String] = _native_animation_names(player)
	if native_animations.size() != 1:
		return false
	return _normalize_animation_name(native_animations[0]) == "bow"


func _native_animation_names(player: AnimationPlayer) -> Array[String]:
	var result: Array[String] = []
	if player == null:
		return result
	for animation_name: String in player.get_animation_list():
		if _is_combat_library_animation(animation_name):
			continue
		result.append(animation_name)
	return result


func _is_combat_library_animation(animation_name: String) -> bool:
	return animation_name.begins_with("combat/")


func _force_animation_loop(player: AnimationPlayer, animation_name: StringName) -> bool:
	if not player.has_animation(animation_name):
		return false
	var animation: Animation = player.get_animation(animation_name)
	if animation == null:
		return false
	animation.loop_mode = Animation.LOOP_LINEAR
	return animation.loop_mode == Animation.LOOP_LINEAR


func _connect_preview_idle_finished(player: AnimationPlayer) -> void:
	if player.animation_finished.is_connected(_on_preview_animation_finished):
		return
	player.animation_finished.connect(_on_preview_animation_finished)


func _on_preview_animation_finished(animation_name: StringName) -> void:
	if not _preview_mode:
		return
	if animation_name != _preview_idle_animation:
		return
	if _preview_idle_player == null or not is_instance_valid(_preview_idle_player):
		return
	_preview_idle_player.speed_scale = 1.0
	_preview_idle_player.play(_preview_idle_animation)


func _verify_preview_idle_loop() -> void:
	if _preview_idle_player == null or not is_instance_valid(_preview_idle_player):
		_play_preview_idle_loop()
		return
	if _preview_idle_animation == StringName(""):
		_play_preview_idle_loop()
		return
	if not _preview_idle_player.is_playing():
		print("[Hero3D] Preview idle watchdog restarted animation=%s path=%s" % [
			str(_preview_idle_animation),
			_node_path(self),
		])
		_preview_idle_player.speed_scale = 1.0
		_preview_idle_player.play(_preview_idle_animation)


func _looks_like_one_shot_animation(animation_name: String) -> bool:
	var normalized_name: String = _normalize_animation_name(animation_name)
	for token: String in _PREVIEW_IDLE_EXCLUDED_TOKENS:
		if normalized_name.contains(_normalize_animation_name(token)):
			return true
	return false


func _normalize_animation_name(value: String) -> String:
	return value.to_lower().replace(" ", "").replace("_", "").replace("-", "").replace("/", "")


func _ensure_model_loaded() -> void:
	_cache_nodes()
	if _model_instance != null and is_instance_valid(_model_instance):
		return
	_load_model_path(base_model_scene_path, false)
	if install_action_animation_library:
		_install_action_libraries()


func _ensure_preview_model_loaded() -> void:
	_cache_nodes()
	if _model_instance != null and is_instance_valid(_model_instance):
		var player: AnimationPlayer = _mapper.find_animation_player(_model_instance)
		if _loaded_model_is_preview_asset and player != null and (allow_preview_source_without_idle or _has_valid_native_preview_idle(player)):
			return
		if _preview_source_is_invalid(player):
			print("[Hero3D] invalid preview source: only Bow animation found. Switching to Fight_idle preview asset.")

	var candidates: Array[String] = [preview_idle_model_path]
	if allow_preview_source_without_idle and preview_idle_model_path.strip_edges() != "":
		_load_model_path(preview_idle_model_path, true)
		print("[Hero3D] preview source forced for validation model=%s" % [_loaded_model_path])
		return
	candidates.append_array(_PREVIEW_FALLBACK_IDLE_CANDIDATES)
	for candidate: String in candidates:
		if candidate.strip_edges() == "":
			continue
		if not ResourceLoader.exists(_resolve_resource_path(candidate)):
			continue
		_load_model_path(candidate, true)
		var preview_player: AnimationPlayer = _mapper.find_animation_player(_model_instance)
		if preview_player != null and _has_valid_native_preview_idle(preview_player):
			print("[Hero3D] preview asset path=%s" % [_loaded_model_path])
			return

	# Last resort: keep whatever loaded and allow combat/idle fallback if available.
	if _model_instance == null or not is_instance_valid(_model_instance):
		_load_model_path(base_model_scene_path, true)
	print("[Hero3D] preview asset path=%s" % [_loaded_model_path])


func _load_model_path(model_path: String, is_preview_asset: bool) -> void:
	_clear_model_holder()
	var resolved_model_path: String = _resolve_resource_path(model_path)
	print("[Hero3D] model_scene_path %s resolved_to=%s" % [
		model_path,
		resolved_model_path,
	])
	var scene: PackedScene = _load_scene(model_path)
	if scene == null:
		_model_instance = _build_capsule_placeholder()
		_model_holder.add_child(_model_instance)
		_loaded_model_path = "capsule_fallback"
		_loaded_model_is_preview_asset = is_preview_asset
		_warn_once("base_missing", "[Hero3D] Base hero model missing; using capsule fallback.")
		_log_model_runtime_inspection("fallback_loaded")
		return

	var instance: Node = scene.instantiate()
	var instance_3d: Node3D = instance as Node3D
	if instance_3d == null:
		instance.queue_free()
		_model_instance = _build_capsule_placeholder()
		_model_holder.add_child(_model_instance)
		_loaded_model_path = "capsule_fallback"
		_loaded_model_is_preview_asset = is_preview_asset
		_warn_once("base_not_3d", "[Hero3D] Base hero model is not Node3D; using capsule fallback.")
		_log_model_runtime_inspection("fallback_loaded")
		return

	instance_3d.name = "Model"
	instance_3d.scale = Vector3.ONE
	_model_holder.add_child(instance_3d)
	_model_instance = instance_3d
	_loaded_model_path = resolved_model_path
	_loaded_model_is_preview_asset = is_preview_asset
	_libraries_installed = false
	_normalize_model_visual()
	print("[Hero3D] Loaded hero model path=%s hero_id=%d" % [_loaded_model_path, hero_id])
	_log_model_runtime_inspection("model_loaded")


func _install_action_libraries() -> void:
	if _libraries_installed or _model_instance == null:
		return
	var target_player: AnimationPlayer = _mapper.find_animation_player(_model_instance)
	if target_player == null:
		_warn_once("target_player_missing", "[Hero3D] Base model has no AnimationPlayer; action libraries cannot be installed.")
		_libraries_installed = true
		return

	var library := HeroCombatLibrary.create_for_actor()
	if library != null:
		var library_name := StringName("combat")
		if target_player.has_animation_library(library_name):
			target_player.remove_animation_library(library_name)
		target_player.add_animation_library(library_name, library)
		print("[Hero3D] Installed animation-only combat library count=%d hero_id=%d" % [library.get_animation_list().size(), hero_id])
	else:
		_warn_once("action_libraries_empty", "[Hero3D] Generated action animations are unavailable.")
	_libraries_installed = true


func _load_scene(scene_path: String) -> PackedScene:
	if scene_path.strip_edges() == "":
		return null
	var resolved_path: String = _resolve_resource_path(scene_path)
	if _scene_cache.has(resolved_path):
		return _scene_cache[resolved_path] as PackedScene
	var resource: Resource = ResourceLoader.load(resolved_path)
	var scene: PackedScene = resource as PackedScene
	_scene_cache[resolved_path] = scene
	return scene


func _resolve_resource_path(resource_path: String) -> String:
	var normalized: String = resource_path.strip_edges()
	if normalized.begins_with("uid://"):
		var uid: int = ResourceUID.text_to_id(normalized)
		if uid >= 0 and ResourceUID.has_id(uid):
			var resolved: String = ResourceUID.get_id_path(uid)
			if resolved.strip_edges() != "":
				return resolved
	return normalized


func _log_model_runtime_inspection(context: String) -> void:
	_cache_nodes()
	print("[Hero3D] runtime_inspect context=%s path=%s" % [context, _node_path(self)])
	print("[Hero3D] model_root=%s" % [_node_path(_model_instance)])
	if _model_instance != null and is_instance_valid(_model_instance):
		print("[Hero3D] model_root_transform basis=%s origin=%s scale=%s rotation=%s" % [
			str(_model_instance.transform.basis),
			str(_model_instance.transform.origin),
			str(_model_instance.scale),
			str(_model_instance.rotation_degrees),
		])
	var pivot_rotation: Vector3 = Vector3.ZERO
	if _model_pivot != null:
		pivot_rotation = _model_pivot.rotation_degrees
	var holder_rotation: Vector3 = Vector3.ZERO
	if _model_holder != null:
		holder_rotation = _model_holder.rotation_degrees
	print("[Hero3D] model_pivot_rotation=%s" % [str(pivot_rotation)])
	print("[Hero3D] model_holder_rotation=%s" % [str(holder_rotation)])
	print("[Hero3D] preview_model_rotation_offset=%s" % [str(preview_model_rotation_offset_degrees)])
	var player: AnimationPlayer = null
	if _model_instance != null and is_instance_valid(_model_instance):
		player = _mapper.find_animation_player(_model_instance)
	if player == null:
		print("[Hero3D] animation_player=none")
		print("[Hero3D] available_animations=[]")
		return
	var animation_names: Array[String] = []
	for animation_name: String in player.get_animation_list():
		animation_names.append(animation_name)
	print("[Hero3D] animation_player=%s" % [_node_path(player)])
	print("[Hero3D] available_animations=%s" % [str(animation_names)])
	print("[Hero3D] current_animation=%s" % [str(player.current_animation)])


func _log_animation_runtime_state(player: AnimationPlayer, idle_name: StringName) -> void:
	var loop_mode: String = "unknown"
	var current_animation: String = ""
	if player != null and player.has_animation(idle_name):
		var animation: Animation = player.get_animation(idle_name)
		if animation != null:
			loop_mode = str(animation.loop_mode)
	if player != null:
		current_animation = str(player.current_animation)
	print("[Hero3D] selected_preview_idle=%s" % [str(idle_name)])
	print("[Hero3D] current_animation=%s" % [current_animation])
	print("[Hero3D] loop_mode=%s" % [loop_mode])


func _effective_model_scale() -> float:
	return max(0.05, model_scale) * max(0.05, _normalized_model_scale)


func _normalize_model_visual() -> void:
	_normalized_model_scale = 1.0
	_ground_offset_m = 0.0
	_presentation_aabb = AABB(Vector3.ZERO, Vector3.ONE)
	if _model_instance == null or not is_instance_valid(_model_instance):
		return
	_model_instance.scale = Vector3.ONE
	var raw_bounds := _measure_model_aabb()
	if raw_bounds.size.y <= 0.0001 or not is_finite(raw_bounds.size.y):
		_warn_once("malformed_model_bounds:%s" % _loaded_model_path, "[Hero3D] Malformed model bounds; visual scale fallback is active path=%s" % _loaded_model_path)
		_apply_model_visual_transform()
		return
	if normalize_model_scale:
		var policy: Dictionary = ReplayPresentationGeometryScript.normalize_scale_for_height(raw_bounds.size.y, canonical_height_m, min_model_scale, max_model_scale)
		_normalized_model_scale = float(policy.get("scale", 1.0))
	_ground_offset_m = ReplayPresentationGeometryScript.ground_alignment_offset(raw_bounds.position.y * _effective_model_scale())
	_apply_model_visual_transform()
	_update_presentation_aabb(raw_bounds)


func _apply_model_visual_transform() -> void:
	if _model_instance == null or not is_instance_valid(_model_instance):
		return
	_model_instance.scale = Vector3.ONE * _effective_model_scale()
	_model_instance.position.y = _ground_offset_m
	_update_presentation_aabb(_measure_model_aabb())


func _update_presentation_aabb(raw_bounds: AABB) -> void:
	var scale_value := _effective_model_scale()
	var scaled_size := raw_bounds.size * scale_value
	var scaled_position := Vector3(0.0, _ground_offset_m, 0.0) + raw_bounds.position * scale_value
	_presentation_aabb = AABB(scaled_position, scaled_size)


func _measure_model_aabb() -> AABB:
	if _model_instance == null or not is_instance_valid(_model_instance):
		return AABB()
	var result := AABB()
	var has_bounds := false
	var model_inverse := _model_instance.global_transform.affine_inverse()
	var pending: Array[Node] = [_model_instance]
	while not pending.is_empty():
		var node: Node = pending.pop_back()
		if node is MeshInstance3D:
			var mesh_node := node as MeshInstance3D
			if mesh_node.mesh != null:
				var local := mesh_node.get_aabb()
				var corners := [local.position, local.position + Vector3(local.size.x, 0, 0), local.position + Vector3(0, local.size.y, 0), local.position + Vector3(0, 0, local.size.z), local.end, local.position + Vector3(local.size.x, local.size.y, 0), local.position + Vector3(local.size.x, 0, local.size.z), local.position + Vector3(0, local.size.y, local.size.z)]
				for corner: Vector3 in corners:
					var point := model_inverse * (mesh_node.global_transform * Transform3D(Basis.IDENTITY, corner)).origin
					if not has_bounds:
						result = AABB(point, Vector3.ZERO)
						has_bounds = true
					else:
						result = result.expand(point)
		for child: Node in node.get_children():
			pending.append(child)
	return result


func _node_path(node: Variant) -> String:
	if node == null or not (node is Node):
		return "none"
	var node_ref: Node = node as Node
	if node_ref.is_inside_tree():
		return str(node_ref.get_path())
	return "%s (not-in-tree)" % node_ref.name


func _script_path() -> String:
	var script_resource: Resource = get_script() as Resource
	if script_resource == null:
		return "none"
	return script_resource.resource_path


func _clear_model_holder() -> void:
	_cache_nodes()
	for child: Node in _model_holder.get_children():
		_model_holder.remove_child(child)
		child.queue_free()
	_model_instance = null
	_preview_idle_player = null
	_preview_idle_animation = StringName("")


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


func _warn_once(key: String, message: String) -> void:
	if _warning_keys.has(key):
		return
	_warning_keys[key] = true
	push_warning(message)


# Measured maximum forward wrist extension, sampled at 60 equal intervals
# of each shipped hero_combat_v1 clip (test_arena_playback.gd). Absolute
# server times keep the contact pose identical after pause and checkpoint seek.
const _PUNCH_CONTACT := {
	"basic_jab": 15.0 / 60.0, "basic_cross": 17.0 / 60.0, "basic_hook": 38.0 / 60.0,
	"basic_heavy": 17.0 / 60.0, "basic_tired_light": 15.0 / 60.0, "counter_punch": 17.0 / 60.0,
}
const _WINDOW := preload("res://scripts/combat_replay/AnimationTimingPolicy.gd")
var _punch_phase := -1.0
var _punch_contact_ms := 0.0
var _punch_start_ms := 0.0

# Melee_Hook includes its own forward step and drops its pelvis by 28 cm.
# A replay already owns that translation. Retain the authored starting
# stance and transfer part of the hip turn into the upper body, leaving the
# arm/hand tracks intact. This is local to one actor, never the shared clip.
var _hook_rig: Skeleton3D
var _hook_stance: Dictionary = {}
var _hook_hip := -1
var _hook_spine := -1


func _capture_hook_stance(player: AnimationPlayer) -> void:
	if is_instance_valid(_hook_rig) and _model_instance.is_ancestor_of(_hook_rig):
		return
	_hook_rig = _find_traversal_skeleton(_model_instance)
	_hook_stance.clear()
	if _hook_rig == null:
		return
	_hook_hip = _hook_rig.find_bone("pelvis")
	_hook_spine = _hook_rig.find_bone("spine_01")
	if _hook_hip < 0 or _hook_spine < 0:
		return
	player.seek(0.0, true)
	for index in _hook_rig.get_bone_count():
		var bone := str(_hook_rig.get_bone_name(index))
		if bone in ["root", "pelvis"] or bone.begins_with("thigh_") or bone.begins_with("calf_") or bone.begins_with("foot_") or bone.begins_with("ball_"):
			_hook_stance[index] = _hook_rig.get_bone_pose(index)


func _apply_hook_stance() -> void:
	if _hook_stance.is_empty() or not is_instance_valid(_hook_rig):
		return
	var stance: Transform3D = _hook_stance[_hook_hip]
	var resting := stance.basis.orthonormalized().get_rotation_quaternion()
	var twist := resting.inverse() * _hook_rig.get_bone_pose_rotation(_hook_hip)
	for index: int in _hook_stance:
		_hook_rig.set_bone_pose(index, _hook_stance[index])
	var upper_body := _hook_rig.get_bone_pose_rotation(_hook_spine)
	_hook_rig.set_bone_pose_rotation(_hook_spine, Quaternion.IDENTITY.slerp(twist, 0.55) * upper_body)


func _punch_time(time_ms: float, clip_seconds: float) -> float:
	var contact := clip_seconds * _punch_phase
	var lead := time_ms < _punch_contact_ms
	var window := (_punch_contact_ms - _punch_start_ms) if lead else (_replay_animation_deadline_ms - _punch_contact_ms)
	var segment := contact if lead else clip_seconds - contact
	var speed := clampf(segment * 1000.0 / maxf(window, 1.0), _WINDOW.MIN_SPEED, _WINDOW.MAX_SPEED)
	# Trim an over-long windup at the beginning, or hold the opening pose;
	# never move an impact or stretch the server recovery.
	return clampf(contact + (time_ms - _punch_contact_ms) * speed / 1000.0, 0.0, clip_seconds)


var _replay_animation_time_ms: float = -1.0
var _replay_animation_deadline_ms: float = -1.0
var _replay_animation_pose_dirty := true
var _replay_animation_player_id := 0
var _replay_animation_player_ref: WeakRef
var _replay_animation_model_id := 0

func advance_replay_animation_to(time_ms: float) -> void:
	# Replay owns this clock: pause, speed changes and event stepping also apply
	# to the skeleton, rather than leaving AnimationPlayer on wall-clock time.
	if _model_instance == null or _preview_mode:
		return
	var player: AnimationPlayer = _replay_animation_player_ref.get_ref() if _replay_animation_player_ref != null else null
	var model_id := _model_instance.get_instance_id()
	if player == null or model_id != _replay_animation_model_id or not _model_instance.is_ancestor_of(player):
		player = _mapper.find_animation_player(_model_instance)
		_replay_animation_player_ref = weakref(player) if player != null else null
		_replay_animation_model_id = model_id
	if player == null:
		return
	player.callback_mode_process = AnimationMixer.ANIMATION_CALLBACK_MODE_PROCESS_MANUAL
	# A tick can contain many events, each synchronizing every actor's clock.
	# AnimationPlayer.advance(0) still evaluates the full skeleton. Keep event
	# clocks immediate while applying an unchanged pose only once; a new action
	# or model must still apply its first pose at that very same clock value.
	var player_id := player.get_instance_id()
	if time_ms == _replay_animation_time_ms and not _replay_animation_pose_dirty and player_id == _replay_animation_player_id:
		return
	var elapsed: float = maxf(0.0, time_ms - _replay_animation_time_ms) if _replay_animation_time_ms >= 0.0 else 0.0
	_replay_animation_time_ms = time_ms
	_replay_animation_player_id = player_id
	_replay_animation_pose_dirty = false
	if _punch_phase >= 0.0 and time_ms < _replay_animation_deadline_ms:
		player.seek(_punch_time(time_ms, player.current_animation_length), true)
		if _current_action == "basic_hook":
			_apply_hook_stance()
		return
	player.advance(elapsed / 1000.0)
	# Slow clips are trimmed at the server deadline, never sped up without bound.
	# Fast clips naturally stop at their end pose and hold until the next event.
	if _replay_animation_deadline_ms >= 0.0 and time_ms >= _replay_animation_deadline_ms and player.is_playing():
		player.seek(player.current_animation_length, true)
		player.pause()
