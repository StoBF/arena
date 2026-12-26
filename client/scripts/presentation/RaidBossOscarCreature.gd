extends Node3D

## Reusable presentation root for Boss #1.  This node owns only imported mesh,
## materials, local orientation, grounding, animation selection and a visual
## projectile origin.  Replay state and event timing remain outside this node.

const MODEL_SCENE := preload("res://3d_models/RAID_BOSS/oscar/source/Creature Monster 3d by Oscar Creativo.fbx")
const MODEL_SOURCE_PATH := "res://3d_models/RAID_BOSS/oscar/source/Creature Monster 3d by Oscar Creativo.fbx"
const VISUAL_KEY := "raid_boss.oscar_creature_v1"
const NATIVE_ANIMATION := StringName("6447666955008_TempMotion")
const TARGET_HEIGHT_M := 3.20
const MODEL_FORWARD_OFFSET_DEG := 180.0

var _model: Node3D
var _animation_player: AnimationPlayer
var _projectile_anchor: Marker3D
var _presentation_aabb := AABB(Vector3(-1.0, 0.0, -0.8), Vector3(2.0, TARGET_HEIGHT_M, 1.6))
var _ground_offset_m := 0.0
var _effective_scale := 1.0
var _current_action := "idle"
var _material_slots := 0
var _textured_material_slots := 0
var _missing_texture_slots: Array[String] = []
var _diagnostic := "MODEL_AVAILABLE"
var _skeleton_bone_count := 0
var _native_animation_available := false
var _projectile_anchor_bone := "root_marker"
var _animation_is_looping := true
var _terminal_pose_frozen := false
var _local_texture_limit := 0
var _local_textures: Dictionary = {}
var _texture_load_failures: Array[String] = []


func set_local_texture_limit(limit: int) -> void:
	# Presentation only, chosen from the immutable local boss identity before _ready.
	if _model == null:
		_local_texture_limit = 1024 if limit == 1024 else 0


func _ready() -> void:
	_build_model()


func configure_from_snapshot(_snapshot: Dictionary) -> void:
	_build_model()


func play_action(logical_action: String, _timing: Dictionary = {}) -> void:
	_build_model()
	var action: String = _canonical_action(logical_action)
	_current_action = action
	_terminal_pose_frozen = false
	if _animation_player == null or not _animation_player.has_animation(NATIVE_ANIMATION):
		return
	var animation: Animation = _animation_player.get_animation(NATIVE_ANIMATION)
	match action:
		"idle", "move":
			_animation_is_looping = true
			animation.loop_mode = Animation.LOOP_LINEAR
			_animation_player.play(NATIVE_ANIMATION)
		"death":
			# The asset has no authored death clip.  Freeze its only native motion
			# at its terminal pose; never loop a dead combatant.
			_animation_is_looping = false
			_terminal_pose_frozen = true
			animation.loop_mode = Animation.LOOP_NONE
			_animation_player.play(NATIVE_ANIMATION)
			_animation_player.seek(animation.length, true)
			_animation_player.pause()
		_:
			# The asset contains no dedicated attack/hit/cast clips.  A short
			# native idle fallback keeps Replay timing authoritative and safe.
			_animation_is_looping = true
			animation.loop_mode = Animation.LOOP_LINEAR
			_animation_player.play(NATIVE_ANIMATION)


func get_presentation_bounds() -> AABB:
	return _presentation_aabb


func get_presentation_status() -> Dictionary:
	return {
		"visual_key": VISUAL_KEY,
		"local_texture_limit": _local_texture_limit,
		"local_texture_count": _local_textures.size(),
		"texture_load_failures": _texture_load_failures.duplicate(),
		"model_path": MODEL_SOURCE_PATH,
		"fallback": false,
		"native_animation": str(NATIVE_ANIMATION),
		"native_animation_available": _native_animation_available,
		"skeleton_bone_count": _skeleton_bone_count,
		"animation_mapping": {
			"idle": str(NATIVE_ANIMATION),
			"move": str(NATIVE_ANIMATION),
			"attack": "idle_fallback",
			"hit": "idle_fallback",
			"cast": "attack_fallback",
			"skill": "attack_fallback",
			"stun": "idle_fallback",
			"block": "idle_fallback",
			"special": "attack_fallback",
			"death": "frozen_terminal_native_pose",
		},
		"looping_actions": ["idle", "move"],
		"terminal_actions": ["death"],
		"forward_offset_deg": MODEL_FORWARD_OFFSET_DEG,
		"effective_scale": _effective_scale,
		"ground_offset_m": _ground_offset_m,
		"aabb": _presentation_aabb,
		"projectile_anchor": "ProjectileAnchor",
		"projectile_anchor_bone": _projectile_anchor_bone,
		"material_slots": _material_slots,
		"textured_material_slots": _textured_material_slots,
		"missing_texture_slots": _missing_texture_slots.duplicate(),
		"current_action": _current_action,
		"animation_is_looping": _animation_is_looping,
		"terminal_pose_frozen": _terminal_pose_frozen,
		"diagnostic": _diagnostic,
	}


func get_projectile_origin_world() -> Vector3:
	_build_model()
	if _projectile_anchor != null:
		var candidate: Vector3 = _projectile_anchor.global_position
		# Some importers leave a BoneAttachment3D at its root in a headless
		# renderer until skin evaluation. Keep a deterministic, presentation-only
		# marker rather than emitting a floor-level projectile in that case.
		if candidate.y > global_position.y + 0.05:
			return candidate
	return global_position + Vector3(0.0, TARGET_HEIGHT_M * 0.62, 0.0)


func get_presentation_label_height_m() -> float:
	return _presentation_aabb.end.y + 0.34


func _build_model() -> void:
	if _model != null and is_instance_valid(_model):
		return
	var instance: Node = MODEL_SCENE.instantiate()
	_model = instance as Node3D
	if _model == null:
		instance.free()
		_diagnostic = "MODEL_INSTANTIATION_FAILED"
		return
	_model.name = "OscarCreatureModel"
	add_child(_model)
	# Godot's FBX importer has already converted the source basis. Apply only the
	# replay convention's local forward-axis correction here.
	_model.rotation_degrees.y = MODEL_FORWARD_OFFSET_DEG
	_animation_player = _find_animation_player(_model)
	_native_animation_available = _animation_player != null and _animation_player.has_animation(NATIVE_ANIMATION)
	_apply_pbr_textures(_model)
	_normalize_grounding()
	_install_projectile_anchor(_model)
	play_action("idle")


func _normalize_grounding() -> void:
	# MeshInstance3D AABBs for this skinned FBX are bind-space fragments (their
	# Y extent is only 0.672 m).  The imported Skeleton3D pose is the stable
	# geometry reference: it yields the actual upright 1.802 m creature height.
	# Scale and floor placement must use that pose, not unskinned vertex storage.
	var raw_bounds: AABB = _measure_skeleton_pose_bounds(_find_skeleton(_model))
	if raw_bounds.size.y <= 0.0001:
		raw_bounds = _measure_bounds(_model)
	if raw_bounds.size.y <= 0.0001:
		_diagnostic = "MODEL_BOUNDS_UNAVAILABLE"
		return
	_effective_scale = TARGET_HEIGHT_M / raw_bounds.size.y
	_ground_offset_m = -raw_bounds.position.y * _effective_scale
	_model.scale = Vector3.ONE * _effective_scale
	_model.position.y = _ground_offset_m
	_presentation_aabb = AABB(
		Vector3(raw_bounds.position.x * _effective_scale, 0.0, raw_bounds.position.z * _effective_scale),
		Vector3(raw_bounds.size.x * _effective_scale, raw_bounds.size.y * _effective_scale, raw_bounds.size.z * _effective_scale),
	)


func _install_projectile_anchor(model_root: Node3D) -> void:
	var skeleton: Skeleton3D = _find_skeleton(model_root)
	_skeleton_bone_count = skeleton.get_bone_count() if skeleton != null else 0
	if skeleton != null and skeleton.find_bone("hand_r") >= 0:
		var attachment := BoneAttachment3D.new()
		attachment.name = "RightHandAttachment"
		attachment.bone_name = "hand_r"
		skeleton.add_child(attachment)
		_projectile_anchor = Marker3D.new()
		_projectile_anchor.name = "ProjectileAnchor"
		_projectile_anchor.position = Vector3(0.08, 0.0, -0.10)
		attachment.add_child(_projectile_anchor)
		_projectile_anchor_bone = "hand_r"
		return
	_projectile_anchor = Marker3D.new()
	_projectile_anchor.name = "ProjectileAnchor"
	_projectile_anchor.position = Vector3(0.0, TARGET_HEIGHT_M * 0.62, 0.0)
	add_child(_projectile_anchor)
	_projectile_anchor_bone = "root_marker"
	if _diagnostic == "MODEL_AVAILABLE":
		_diagnostic = "MODEL_AVAILABLE_WITH_ROOT_PROJECTILE_ANCHOR"


func _apply_pbr_textures(root: Node) -> void:
	for mesh_instance: MeshInstance3D in _mesh_instances(root):
		var mesh: Mesh = mesh_instance.mesh
		if mesh == null:
			continue
		for surface_index: int in mesh.get_surface_count():
			var source: Material = mesh_instance.get_active_material(surface_index)
			if source == null:
				source = mesh.surface_get_material(surface_index)
			if not (source is BaseMaterial3D):
				continue
			_material_slots += 1
			var material: StandardMaterial3D = (source as BaseMaterial3D).duplicate() as StandardMaterial3D
			if material == null:
				material = StandardMaterial3D.new()
			var slot_name: String = str(source.resource_name)
			var suffix: String = _texture_suffix(slot_name)
			var base_texture: Texture2D = _load_texture(_base_color_path(suffix, slot_name))
			if base_texture == null:
				_missing_texture_slots.append(slot_name)
				material.albedo_color = Color(0.25, 0.30, 0.24, 1.0)
			else:
				material.albedo_texture = base_texture
				_textured_material_slots += 1
			var normal_texture: Texture2D = _load_texture(_texture_path("Normal_OpenGL", suffix, slot_name))
			if normal_texture != null:
				material.normal_enabled = true
				material.normal_texture = normal_texture
			var roughness_texture: Texture2D = _load_texture(_texture_path("Roughness", suffix, slot_name))
			if roughness_texture != null:
				material.roughness_texture = roughness_texture
			var metallic_texture: Texture2D = _load_texture(_texture_path("Metallic", suffix, slot_name))
			if metallic_texture != null:
				material.metallic_texture = metallic_texture
			mesh_instance.set_surface_override_material(surface_index, material)


func _base_color_path(suffix: String, slot_name: String) -> String:
	if suffix == "" and slot_name in ["EYE", "VIDRIO"]:
		return "res://3d_models/RAID_BOSS/oscar/textures/1001_Base_color.jpg"
	return _texture_path("Base_color", suffix, slot_name)


func _texture_path(kind: String, suffix: String, slot_name: String) -> String:
	if suffix == "" and slot_name in ["EYE", "VIDRIO"]:
		return "res://3d_models/RAID_BOSS/oscar/textures/1001_%s.jpg" % kind
	if suffix == "":
		return ""
	return "res://3d_models/RAID_BOSS/oscar/textures/CREATURE_BAJA_2_%s_%s.jpg" % [kind, suffix]


func _texture_suffix(slot_name: String) -> String:
	var normalized: String = slot_name.strip_edges()
	if normalized.length() < 4:
		return ""
	var candidate: String = normalized.right(4)
	return candidate if candidate.is_valid_int() else ""


func _load_texture(path: String) -> Texture2D:
	if path.is_empty():
		return null
	if _local_texture_limit == 1024:
		if _local_textures.has(path):
			return _local_textures[path] as Texture2D
		if not ResourceLoader.exists(path):
			return null # Optional maps absent from the existing asset remain absent.
		# Release exports contain imported textures, not the original JPEG files.
		# Ignore the resource cache so full-size maps are released after copying
		# their image; only the capped texture is retained across material slots.
		var imported := ResourceLoader.load(path, "", ResourceLoader.CACHE_MODE_IGNORE) as Texture2D
		var image: Image = imported.get_image() if imported != null else null
		imported = null
		if image == null or image.is_empty() or (image.is_compressed() and image.decompress() != OK):
			_diagnostic = "LOCAL_TEXTURE_LOAD_FAILED"
			if not _texture_load_failures.has(path):
				_texture_load_failures.append(path)
			return null
		var largest := maxi(image.get_width(), image.get_height())
		if largest > _local_texture_limit:
			var factor := float(_local_texture_limit) / float(largest)
			image.resize(maxi(1, roundi(image.get_width() * factor)), maxi(1, roundi(image.get_height() * factor)), Image.INTERPOLATE_BILINEAR)
		var texture := ImageTexture.create_from_image(image)
		if texture == null:
			_diagnostic = "LOCAL_TEXTURE_LOAD_FAILED"
			_texture_load_failures.append(path)
			return null
		_local_textures[path] = texture
		return texture
	if not ResourceLoader.exists(path):
		return null
	return ResourceLoader.load(path) as Texture2D


func _canonical_action(value: String) -> String:
	var action: String = value.strip_edges().to_lower()
	if action in ["idle", "ready", "stun_idle"]:
		return "idle"
	if action in ["move", "run", "walk"]:
		return "move"
	if action in ["death", "dead"]:
		return "death"
	if action.contains("hit") or action == "knockback":
		return "hit"
	if action.contains("cast"):
		return "cast"
	if action.contains("skill") or action.contains("special"):
		return "skill"
	if action.contains("block"):
		return "block"
	return "attack"


func _find_animation_player(node: Node) -> AnimationPlayer:
	if node is AnimationPlayer:
		return node as AnimationPlayer
	for child: Node in node.get_children():
		var found: AnimationPlayer = _find_animation_player(child)
		if found != null:
			return found
	return null


func _find_skeleton(node: Node) -> Skeleton3D:
	if node is Skeleton3D:
		return node as Skeleton3D
	for child: Node in node.get_children():
		var found: Skeleton3D = _find_skeleton(child)
		if found != null:
			return found
	return null


func _mesh_instances(node: Node) -> Array[MeshInstance3D]:
	var result: Array[MeshInstance3D] = []
	if node is MeshInstance3D:
		result.append(node as MeshInstance3D)
	for child: Node in node.get_children():
		result.append_array(_mesh_instances(child))
	return result


func _measure_bounds(node: Node) -> AABB:
	var initialized := false
	var result := AABB()
	for mesh_instance: MeshInstance3D in _mesh_instances(node):
		if mesh_instance.mesh == null:
			continue
		var local: AABB = mesh_instance.mesh.get_aabb()
		var points: Array[Vector3] = [
			local.position,
			local.position + Vector3(local.size.x, 0.0, 0.0),
			local.position + Vector3(0.0, local.size.y, 0.0),
			local.position + Vector3(0.0, 0.0, local.size.z),
			local.end,
			local.position + Vector3(local.size.x, local.size.y, 0.0),
			local.position + Vector3(local.size.x, 0.0, local.size.z),
			local.position + Vector3(0.0, local.size.y, local.size.z),
		]
		var node_3d: Node3D = node as Node3D
		var relative_transform: Transform3D = (
			node_3d.global_transform.affine_inverse() * mesh_instance.global_transform
			if node_3d != null and node_3d.is_inside_tree()
			else mesh_instance.transform
		)
		for point: Vector3 in points:
			var transformed: Vector3 = relative_transform * point
			if not initialized:
				result = AABB(transformed, Vector3.ZERO)
				initialized = true
			else:
				result = result.expand(transformed)
	return result


func _measure_skeleton_pose_bounds(skeleton: Skeleton3D) -> AABB:
	if skeleton == null or skeleton.get_bone_count() <= 0:
		return AABB()
	var initialized := false
	var result := AABB()
	for bone_index in range(skeleton.get_bone_count()):
		var point: Vector3 = skeleton.get_bone_global_pose(bone_index).origin
		if not initialized:
			result = AABB(point, Vector3.ZERO)
			initialized = true
		else:
			result = result.expand(point)
	return result
