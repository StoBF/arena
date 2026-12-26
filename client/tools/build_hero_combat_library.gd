extends SceneTree
## Rebuild: Godot --headless --path client --script res://tools/build_hero_combat_library.gd
## Verify source/data parity without writes: append -- --verify
const Mapper := preload("res://scripts/combat_replay/CombatAnimationMapper.gd")
const Library := preload("res://scripts/presentation/HeroCombatAnimationLibrary.gd")
const MANIFEST := "res://animations/hero_combat_v1.json"

func _initialize() -> void:
	call_deferred("_run")

func require(value: bool, message: String) -> bool:
	if not value:
		push_error("[HeroCombatLibrary] " + message)
		quit(1)
	return value

static func fingerprint(animation: Animation) -> String:
	# Native storage properties include the complete typed key payloads, Bézier
	# handles/audio offsets, track flags and markers, rather than a sampled pose.
	return var_to_bytes(normalize(snapshot(animation))).hex_encode().sha256_text()

static func normalize(value: Variant) -> Variant:
	# NodePath's binary encoding can retain an internal string-storage flag
	# across import/save. Its canonical path and actual track data are equal.
	if value is NodePath or value is StringName:
		return str(value)
	if value is Dictionary:
		var result: Array = []
		var keys: Array = value.keys()
		keys.sort()
		for key: Variant in keys:
			result.append([normalize(key), normalize(value[key])])
		return result
	if value is Array:
		var result: Array = []
		for item: Variant in value:
			result.append(normalize(item))
		return result
	return value

static func snapshot(animation: Animation) -> Dictionary:
	var entries: Dictionary = {}
	for property: Dictionary in animation.get_property_list():
		var name: String = property.name
		if int(property.usage) & PROPERTY_USAGE_STORAGE and name not in ["resource_path", "resource_local_to_scene", "resource_scene_unique_id", "script"]:
			entries[name] = animation.get(name)
	return entries

func _run() -> void:
	var verify := "--verify" in OS.get_cmdline_user_args()
	var mapper := Mapper.new()
	var library := AnimationLibrary.new()
	var instances: Dictionary = {}
	var actions: Dictionary = {}
	for action in Library.ACTIONS:
		var path := mapper.scene_path_for_action(action)
		if not instances.has(path):
			var scene := load(path) as PackedScene
			if not require(scene != null, "Missing source: " + path):
				return
			instances[path] = scene.instantiate()
		var player := mapper.find_animation_player(instances[path])
		if not require(player != null, "Source has no animation player: " + path):
			return
		var selected := mapper.selected_animation_name(player, action)
		if not require(player.has_animation(selected), "Missing source animation: " + action):
			return
		var animation := player.get_animation(selected).duplicate(true) as Animation
		if not require(animation != null, "Missing animation: " + action):
			return
		library.add_animation(action, animation)
		actions[action] = {"source": path, "clip": str(selected), "source_sha256": FileAccess.get_sha256(path),
			"animation_sha256": fingerprint(animation), "tracks": animation.get_track_count()}
	for instance: Node in instances.values():
		instance.free()
	var manifest := {"format": 1, "engine": Engine.get_version_info().string,
		"mapper_sha256": FileAccess.get_sha256("res://scripts/combat_replay/CombatAnimationMapper.gd"),
		"generator_sha256": FileAccess.get_sha256(get_script().resource_path), "actions": actions}
	if verify:
		var previous: Variant = JSON.parse_string(FileAccess.get_file_as_string(MANIFEST))
		# JSON numbers reload as floats; compare the same representation on both sides.
		if not require(previous is Dictionary and previous == JSON.parse_string(JSON.stringify(manifest)), "Generated animations are stale; rebuild the library."):
			return
	else:
		DirAccess.make_dir_recursive_absolute("res://animations")
		if not require(ResourceSaver.save(library, Library.PATH, ResourceSaver.FLAG_COMPRESS) == OK, "Cannot save generated library"):
			return
		var file := FileAccess.open(MANIFEST, FileAccess.WRITE)
		file.store_string(JSON.stringify(manifest, "\t"))
		file.close()
	var saved := ResourceLoader.load(Library.PATH, "AnimationLibrary", ResourceLoader.CACHE_MODE_IGNORE) as AnimationLibrary
	if not require(saved != null and saved.get_animation_list().size() == Library.ACTIONS.size(), "Saved library is incomplete"):
		return
	for action in Library.ACTIONS:
		if not require(fingerprint(saved.get_animation(action)) == actions[action].animation_sha256, "Saved clip differs: " + action):
			return
	var dependencies := ResourceLoader.get_dependencies(Library.PATH)
	if not require(dependencies.is_empty(), "Animation-only library has external dependencies: " + str(dependencies)):
		return
	print("[HeroCombatLibrary] PASS actions=%d sources=%d verify=%s bytes=%d external_dependencies=%d" % [
		Library.ACTIONS.size(), instances.size(), verify, FileAccess.get_file_as_bytes(Library.PATH).size(), dependencies.size()])
	quit(0)
