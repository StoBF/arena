extends SceneTree

const ReplayScene := preload("res://scenes/debug/CombatReplayScene.tscn")
const LoaderScript := preload("res://scripts/combat_replay/CombatReplayLoader.gd")

var _scene: Node
var _controller: Node


func _initialize() -> void:
	call_deferred("_run")


func _run() -> void:
	var package_path: String = OS.get_environment("ARENA_REPLAY_PACKAGE_JSON")
	if package_path == "" or not FileAccess.file_exists(package_path):
		push_error("ARENA_REPLAY_PACKAGE_JSON is required")
		quit(1)
		return
	var source: Variant = JSON.parse_string(FileAccess.get_file_as_string(package_path))
	if not (source is Dictionary):
		push_error("replay package is not a dictionary")
		quit(1)
	var source_dict: Dictionary = source as Dictionary
	var package: Dictionary = LoaderScript.new().load_replay_package(
		source_dict.get("manifest", {}),
		source_dict.get("events", []),
		source_dict.get("checkpoints", []),
	)
	if not bool(package.get("ok", false)):
		push_error("replay package rejected: %s" % str(package.get("error", "unknown")))
		quit(1)
		return
	_scene = ReplayScene.instantiate()
	get_root().add_child(_scene)
	for _index: int in range(6):
		await process_frame
	_scene.call("inject_replay_package", package)
	for _index: int in range(8):
		await process_frame
	_controller = _scene.get_node("ReplayController")
	var output_path: String = OS.get_environment("INTERACTIVE_CAPTURE_PATH")
	if output_path != "":
		get_root().get_viewport().get_texture().get_image().save_png(output_path + "-initial.png")
	var events: Array = package.get("events", [])
	var checkpoints: Array = package.get("checkpoints", [])
	var sample_indices: Array[int] = [0, mini(80, events.size() - 1), mini(240, events.size() - 1), mini(600, events.size() - 1)]
	for index: int in sample_indices:
		if index < 0:
			continue
		_controller.call("seek_to_event_index", index)
		await process_frame
		await process_frame
		if output_path != "":
			get_root().get_viewport().get_texture().get_image().save_png(output_path + "-event-%04d.png" % index)
	_controller.call("set_replay_speed", 4.0)
	_controller.call("play")
	await create_timer(0.8).timeout
	_controller.call("pause")
	if output_path != "":
		get_root().get_viewport().get_texture().get_image().save_png(output_path + "-speed4.png")
	_controller.call("reset_replay")
	await process_frame
	print("[InteractiveReplayCapture] package=%s participants=%d events=%d checkpoints=%d" % [package_path, int(package.get("initial_state", {}).get("participants", []).size()), events.size(), checkpoints.size()])
	_scene.queue_free()
	await process_frame
	quit(0)
