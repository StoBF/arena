extends SceneTree

## Runs without game autoloads from a deliberately small PCK. The real imported
## JPEG remains available through ResourceLoader, while its source image is
## absent, matching a normal release export. Build using -- --build-pack PATH.
const VISUAL_PATH := "res://scripts/presentation/RaidBossOscarCreature.gd"
const MODEL_PATH := "res://3d_models/RAID_BOSS/oscar/source/Creature Monster 3d by Oscar Creativo.fbx"
const TEXTURE_PATH := "res://3d_models/RAID_BOSS/oscar/textures/1001_Base_color.jpg"
const SELF_PATH := "res://tests/presentation/test_raid_packed_texture.gd"
const WIDE_PATH := "res://tests/presentation/packed_texture_wide.res"
const SMALL_PATH := "res://tests/presentation/packed_texture_small.res"
const COMPRESSED_PATH := "res://tests/presentation/packed_texture_compressed.res"
var _failures: Array[String] = []
var _assertions := 0


func _initialize() -> void:
	call_deferred("_run")


func _run() -> void:
	var arguments := OS.get_cmdline_user_args()
	if arguments.size() == 2 and arguments[0] == "--build-pack":
		_build_pack(arguments[1])
		return
	_expect(ProjectSettings.get_setting("application/config/name") == "Owned Packed Raid Texture Probe", "probe runs from the isolated packed project")
	_expect(not FileAccess.file_exists(TEXTURE_PATH), "release pack omits original raw JPEG")
	_expect(ResourceLoader.exists(TEXTURE_PATH), "real imported JPEG resolves inside release pack")
	var visual_script: GDScript = load(VISUAL_PATH) as GDScript
	_expect(visual_script != null and visual_script.can_instantiate(), "real presentation script loads with its imported FBX dependency")
	if visual_script == null or not visual_script.can_instantiate():
		_finish()
		return
	var visual: Node3D = visual_script.new()
	visual.call("set_local_texture_limit", 1024)
	var texture: Texture2D = visual.call("_load_texture", TEXTURE_PATH) as Texture2D
	_expect(texture != null, "canonical 1024 mode loads the packed imported boss texture")
	if texture == null:
		visual.free()
		_finish()
		return
	var source_texture: Texture2D = ResourceLoader.load(TEXTURE_PATH) as Texture2D
	_expect(maxi(texture.get_width(), texture.get_height()) <= 1024, "actual imported boss texture obeys the memory cap")
	_expect(absf(float(texture.get_width()) / texture.get_height() - float(source_texture.get_width()) / source_texture.get_height()) < 0.002, "actual imported boss texture retains its aspect ratio")
	_expect(visual.call("_load_texture", TEXTURE_PATH) == texture, "repeated material binding reuses the capped texture")
	var wide: Texture2D = visual.call("_load_texture", WIDE_PATH) as Texture2D
	_expect(wide != null and wide.get_width() == 1024 and wide.get_height() == 512, "wide imported resource scales 3200x1600 to 1024x512")
	var small: Texture2D = visual.call("_load_texture", SMALL_PATH) as Texture2D
	_expect(small != null and small.get_width() == 32 and small.get_height() == 16, "small imported resource is never enlarged")
	var compressed_source: Texture2D = ResourceLoader.load(COMPRESSED_PATH) as Texture2D
	_expect(compressed_source != null and compressed_source.get_image().is_compressed(), "packed compressed fixture exercises the decompression branch")
	var decompressed: Texture2D = visual.call("_load_texture", COMPRESSED_PATH) as Texture2D
	_expect(decompressed != null and decompressed.get_width() == 1024 and decompressed.get_height() == 512, "compressed image is decoded before aspect-preserving resize")
	_expect(decompressed != null and not decompressed.get_image().is_compressed() and decompressed.get_image().get_pixel(0, 0).g > 0.7, "decoded capped texture retains image content")
	_expect(visual.call("_load_texture", "res://tests/presentation/optional_absent_map.jpg") == null, "optional absent maps remain absent")
	_expect(visual.call("_load_texture", "") == null, "empty material mapping remains absent")
	var status: Dictionary = visual.call("get_presentation_status")
	_expect((status.get("texture_load_failures", []) as Array).is_empty(), "optional absent maps do not add load failures")
	_expect(int(status.get("local_texture_count", 0)) == 4, "only successfully loaded capped textures are cached")
	visual.free()
	var original: Node3D = visual_script.new()
	_expect(original.call("_load_texture", TEXTURE_PATH) == source_texture, "nonlocal boss texture path preserves the imported resource")
	original.free()
	_finish()


func _build_pack(output: String) -> void:
	var directory := output.get_base_dir()
	_expect(DirAccess.make_dir_recursive_absolute(directory) == OK, "owned evidence directory is available")
	var project_path := directory.path_join("packed-probe-project.godot")
	var project_file := FileAccess.open(project_path, FileAccess.WRITE)
	if project_file == null:
		_expect(false, "owned minimal project file opens")
		_finish()
		return
	project_file.store_string("config_version=5\n[application]\nconfig/name=\"Owned Packed Raid Texture Probe\"\n[rendering]\nrenderer/rendering_method=\"gl_compatibility\"\n")
	project_file.close()
	var packer := PCKPacker.new()
	_expect(packer.pck_start(output) == OK, "owned small PCK starts")
	_expect(packer.add_file("res://project.godot", project_path) == OK, "minimal project has no game autoloads or network")
	for path: String in [SELF_PATH, VISUAL_PATH]:
		_expect(packer.add_file(path, ProjectSettings.globalize_path(path)) == OK, "pack includes " + path)
	for path: String in [MODEL_PATH, TEXTURE_PATH]:
		var remap := ConfigFile.new()
		_expect(remap.load(path + ".import") == OK, "existing import remap opens " + path)
		_expect(packer.add_file(path + ".import", ProjectSettings.globalize_path(path + ".import")) == OK, "pack includes import remap " + path)
		for destination: String in remap.get_value("deps", "dest_files", []):
			_expect(packer.add_file(destination, ProjectSettings.globalize_path(destination)) == OK, "pack includes imported destination " + destination)
	for dimensions: Vector2i in [Vector2i(3200, 1600), Vector2i(32, 16), Vector2i(2048, 1024)]:
		var image := Image.create(dimensions.x, dimensions.y, false, Image.FORMAT_RGBA8)
		image.fill(Color(0.1, 0.8, 0.9, 1.0))
		if dimensions.x == 2048:
			_expect(image.compress(Image.COMPRESS_S3TC) == OK and image.is_compressed(), "owned compressed-image fixture encodes")
		var resource := ImageTexture.create_from_image(image)
		var name := COMPRESSED_PATH if dimensions.x == 2048 else (WIDE_PATH if dimensions.x == 3200 else SMALL_PATH)
		var fixture_path := directory.path_join(name.get_file())
		_expect(ResourceSaver.save(resource, fixture_path, ResourceSaver.FLAG_COMPRESS) == OK, "owned aspect-ratio fixture saves")
		_expect(packer.add_file(name, fixture_path) == OK, "pack includes owned aspect-ratio fixture")
	_expect(packer.flush() == OK, "owned small PCK flushes")
	_finish()


func _expect(condition: bool, label: String) -> void:
	_assertions += 1
	if not condition:
		_failures.append(label)
	print("[RaidPackedTexture] %s %s" % ["PASS" if condition else "FAIL", label])


func _finish() -> void:
	print("[RaidPackedTexture] RESULT " + JSON.stringify({"assertions": _assertions, "failures": _failures, "ok": _failures.is_empty()}))
	quit(0 if _failures.is_empty() else 1)
