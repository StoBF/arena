extends Node

const ReplayScene := preload("res://scenes/debug/CombatReplayScene.tscn")
const LoaderScript := preload("res://scripts/combat_replay/CombatReplayLoader.gd")

var _scene: Node
var _controller: Node
var _readability_records: Array[Dictionary] = []

func _ready() -> void:
	call_deferred("_run")

func _run() -> void:
	var package_path: String = OS.get_environment("ARENA_REPLAY_PACKAGE_JSON")
	if package_path == "" or not FileAccess.file_exists(package_path):
		push_error("ARENA_REPLAY_PACKAGE_JSON is required")
		get_tree().quit(1)
		return
	var source: Variant = JSON.parse_string(FileAccess.get_file_as_string(package_path))
	if not (source is Dictionary):
		push_error("replay package is not a dictionary")
		get_tree().quit(1)
		return
	var source_dict: Dictionary = source as Dictionary
	var package: Dictionary = LoaderScript.new().load_replay_package(source_dict.get("manifest", {}), source_dict.get("events", []), source_dict.get("checkpoints", []))
	if not bool(package.get("ok", false)):
		push_error("replay package rejected: %s" % str(package.get("error", "unknown")))
		get_tree().quit(1)
		return
	_scene = ReplayScene.instantiate()
	# The displayed driver supplies an explicit package immediately; disable the
	# scene's optional debug-fixture bootstrap so evidence contains no unrelated
	# legacy-fixture rejection before injection.
	_scene.set("manifest_fixture_path", "")
	_scene.set("event_fixture_path", "")
	_scene.set("checkpoint_fixture_path", "")
	add_child(_scene)
	for _index: int in range(8):
		await get_tree().process_frame
	_scene.call("inject_replay_package", package)
	for _index: int in range(12):
		await get_tree().process_frame
	_controller = _scene.get_node("ReplayController")
	var arena_controller: Node = _scene.get_node("MainMargin/MainRow/ArenaPanel/ArenaMargin/ArenaSurface/ArenaViewportContainer/ArenaViewport/Arena3D")
	print("[InteractiveReplayDriver] camera_frame=%s camera_distance=%s camera_focus=%s" % [str(arena_controller.call("get_presentation_camera_frame")), str(arena_controller.get("camera_distance")), str(arena_controller.get("_camera_focus_position"))])
	_capture_readability("initial")
	var output_path: String = OS.get_environment("INTERACTIVE_CAPTURE_PATH")
	if output_path != "":
		_save_capture(output_path + "-initial.png")
	var events: Array = package.get("events", [])
	var final_index: int = maxi(0, events.size() - 1)
	var partial_index: int = maxi(0, int(round(float(final_index) * 0.75)))
	var sample_indices: Array[int] = [0, mini(80, final_index), mini(240, final_index), mini(600, final_index), partial_index, final_index]
	var seen_indices: Dictionary = {}
	for index: int in sample_indices:
		if index < 0:
			continue
		if seen_indices.has(index):
			continue
		seen_indices[index] = true
		_controller.call("seek_to_event_index", index)
		await get_tree().process_frame
		var stage := "event-%04d" % index
		if index == partial_index and index != final_index:
			stage = "partial-elimination-%04d" % index
		elif index == final_index:
			stage = "final-survivor-%04d" % index
		_capture_readability(stage)
		await get_tree().process_frame
		if output_path != "":
			_save_capture(output_path + "-%s.png" % stage)
	# Exercise every supported playback rate plus pause/resume, then restart.
	# These are presentation controls only; the persisted package is unchanged.
	for speed: float in [0.5, 1.0, 2.0, 4.0]:
		_controller.call("seek_to_event_index", mini(80, events.size() - 1))
		_controller.call("set_replay_speed", speed)
		_controller.call("play")
		await get_tree().create_timer(0.55).timeout
		_controller.call("pause")
		_capture_readability("speed%s-paused" % str(speed).replace(".", "_"))
		if output_path != "":
			_save_capture(output_path + "-speed%s-paused.png" % str(speed).replace(".", "_"))
		_controller.call("play")
		await get_tree().create_timer(0.25).timeout
		_controller.call("pause")
		_capture_readability("speed%s-resumed" % str(speed).replace(".", "_"))
		if output_path != "":
			_save_capture(output_path + "-speed%s-resumed.png" % str(speed).replace(".", "_"))
	_controller.call("reset_replay")
	await get_tree().process_frame
	_capture_readability("restart")
	if output_path != "":
		_save_capture(output_path + "-restart.png")
	print("[InteractiveReplayDriver] package=%s participants=%d events=%d" % [package_path, int(package.get("initial_state", {}).get("participants", []).size()), events.size()])
	_scene.queue_free()
	await get_tree().process_frame
	get_tree().quit(0)


func _capture_readability(stage: String) -> void:
	if _controller == null or not is_instance_valid(_controller) or not _controller.has_method("get_presentation_readability_snapshot"):
		return
	var record: Dictionary = {"stage": stage, "snapshot": _controller.call("get_presentation_readability_snapshot")}
	_readability_records.append(record)
	print("[InteractiveReplayReadability] %s %s" % [stage, JSON.stringify(record["snapshot"])])
	var output_dir := OS.get_environment("READABILITY_OUTPUT_DIR")
	if output_dir == "":
		return
	DirAccess.make_dir_recursive_absolute(output_dir)
	var file := FileAccess.open(output_dir.path_join("readability-diagnostics.json"), FileAccess.WRITE)
	if file != null:
		file.store_string(JSON.stringify({"records": _readability_records}, "  "))
		file.close()


func _save_capture(path: String) -> void:
	if DisplayServer.get_name() == "headless":
		print("[InteractiveReplayDriver] capture_skipped=headless path=%s" % path)
		return
	var texture: ViewportTexture = get_viewport().get_texture()
	if texture == null:
		print("[InteractiveReplayDriver] capture_skipped=headless path=%s" % path)
		return
	var image: Image = texture.get_image()
	if image != null:
		image.save_png(path)
