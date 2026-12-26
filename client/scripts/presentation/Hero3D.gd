extends Node3D

const CombatAnimationMapperScript := preload("res://scripts/combat_replay/CombatAnimationMapper.gd")
const HeroAnimationControllerScript := preload("res://scripts/presentation/HeroAnimationController.gd")

@export_file("*.glb", "*.gltf", "*.fbx", "*.tscn") var base_model_scene_path: String = "res://3d_models/Character/Stand/exported-model.glb"
@export var visual_forward_offset_deg: float = 180.0
@export var model_scale: float = 1.0
@export var install_action_animation_library: bool = true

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


func _ready() -> void:
	_cache_nodes()
	_refresh_visual_forward_offset()
	_ensure_model_loaded()
	play_action("idle")


func configure_from_hero(hero: Dictionary) -> void:
	hero_id = int(hero.get("id", hero.get("hero_id", hero_id)))
	display_name = str(hero.get("name", hero.get("display_name", display_name)))
	team_id = str(hero.get("team_id", team_id))
	_ensure_model_loaded()
	play_action("idle")


func configure_from_snapshot(snapshot: Dictionary) -> void:
	hero_id = int(snapshot.get("hero_id", hero_id))
	display_name = str(snapshot.get("display_name", snapshot.get("name", display_name)))
	team_id = str(snapshot.get("team_id", team_id))
	_ensure_model_loaded()
	play_action("idle")


func set_visual_forward_offset(value: float) -> void:
	visual_forward_offset_deg = value
	_refresh_visual_forward_offset()


func set_base_model_scene_path(value: String) -> void:
	var normalized: String = value.strip_edges()
	if normalized == base_model_scene_path:
		return
	base_model_scene_path = normalized
	_libraries_installed = false
	_load_base_model()
	if install_action_animation_library:
		_install_action_libraries()


func set_model_scale(value: float) -> void:
	model_scale = max(0.05, value)
	if _model_instance != null and is_instance_valid(_model_instance):
		_model_instance.scale = Vector3.ONE * model_scale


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
	var radians: float = deg_to_rad(float(value))
	var direction: Vector2 = Vector2(cos(radians), sin(radians))
	rotation.y = atan2(-direction.x, -direction.y)


func face_world_position(target_position: Vector3) -> void:
	var direction: Vector3 = target_position - global_position
	direction.y = 0.0
	if direction.length_squared() <= 0.0001:
		return
	rotation.y = atan2(-direction.x, -direction.z)


func play_action(logical_action: String, timing: Dictionary = {}) -> void:
	_ensure_model_loaded()
	if _model_instance == null:
		return
	var action_key: String = _animation_controller.canonical_action(logical_action)
	if action_key == "":
		action_key = "idle"
	_animation_controller.play_action(_model_instance, action_key, timing)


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
	_model_pivot.rotation_degrees = Vector3(0.0, visual_forward_offset_deg, 0.0)


func _ensure_model_loaded() -> void:
	_cache_nodes()
	if _model_instance != null and is_instance_valid(_model_instance):
		return
	_load_base_model()
	if install_action_animation_library:
		_install_action_libraries()


func _load_base_model() -> void:
	_clear_model_holder()
	var scene: PackedScene = _load_scene(base_model_scene_path)
	if scene == null:
		_model_instance = _build_capsule_placeholder()
		_model_holder.add_child(_model_instance)
		_loaded_model_path = "capsule_fallback"
		_warn_once("base_missing", "[Hero3D] Base hero model missing; using capsule fallback.")
		return

	var instance: Node = scene.instantiate()
	var instance_3d: Node3D = instance as Node3D
	if instance_3d == null:
		instance.queue_free()
		_model_instance = _build_capsule_placeholder()
		_model_holder.add_child(_model_instance)
		_loaded_model_path = "capsule_fallback"
		_warn_once("base_not_3d", "[Hero3D] Base hero model is not Node3D; using capsule fallback.")
		return

	instance_3d.name = "Model"
	instance_3d.scale = Vector3.ONE * max(0.05, model_scale)
	_model_holder.add_child(instance_3d)
	_model_instance = instance_3d
	_loaded_model_path = base_model_scene_path
	_libraries_installed = false
	print("[Hero3D] Loaded hero model path=%s hero_id=%d" % [base_model_scene_path, hero_id])


func _install_action_libraries() -> void:
	if _libraries_installed or _model_instance == null:
		return
	var target_player: AnimationPlayer = _mapper.find_animation_player(_model_instance)
	if target_player == null:
		_warn_once("target_player_missing", "[Hero3D] Base model has no AnimationPlayer; action libraries cannot be installed.")
		_libraries_installed = true
		return

	var library: AnimationLibrary = AnimationLibrary.new()
	var installed_count: int = 0
	for action: String in _canonical_actions():
		var action_path: String = _mapper.scene_path_for_action(action)
		if action_path == "":
			continue
		var source_scene: PackedScene = _load_scene(action_path)
		if source_scene == null:
			continue
		var source_instance: Node = source_scene.instantiate()
		var source_player: AnimationPlayer = _mapper.find_animation_player(source_instance)
		if source_player != null:
			var animation_name: StringName = _mapper.selected_animation_name(source_player, action)
			if animation_name != StringName("") and source_player.has_animation(animation_name):
				var source_animation: Animation = source_player.get_animation(animation_name)
				if source_animation != null:
					var cloned_animation: Animation = source_animation.duplicate(true) as Animation
					if cloned_animation != null:
						library.add_animation(StringName(action), cloned_animation)
						installed_count += 1
		source_instance.free()

	if installed_count > 0:
		var library_name: StringName = StringName("combat")
		if target_player.has_animation_library(library_name):
			target_player.remove_animation_library(library_name)
		target_player.add_animation_library(library_name, library)
		print("[Hero3D] Installed combat animation library count=%d hero_id=%d" % [installed_count, hero_id])
	else:
		_warn_once("action_libraries_empty", "[Hero3D] No compatible action animations were installed for hero model.")
	_libraries_installed = true


func _canonical_actions() -> Array[String]:
	return [
		"idle",
		"move",
		"basic_attack",
		"skill_cast_start",
		"skill_cast_loop",
		"skill_cast_release",
		"projectile_throw",
		"hit_body",
		"hit_head",
		"knockback",
		"stun_idle",
		"death",
		"stand_up",
	]


func _load_scene(scene_path: String) -> PackedScene:
	if scene_path.strip_edges() == "":
		return null
	if _scene_cache.has(scene_path):
		return _scene_cache[scene_path] as PackedScene
	var resource: Resource = ResourceLoader.load(scene_path)
	var scene: PackedScene = resource as PackedScene
	_scene_cache[scene_path] = scene
	return scene


func _clear_model_holder() -> void:
	_cache_nodes()
	for child: Node in _model_holder.get_children():
		child.queue_free()
	_model_instance = null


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
