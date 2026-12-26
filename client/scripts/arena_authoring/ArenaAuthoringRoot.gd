@tool
extends Node3D

const ArenaJsonExporterScript := preload("res://scripts/arena_authoring/ArenaJsonExporter.gd")

@export_group("Arena Metadata")
@export var arena_id: String = "arena_skirmish_v2"
@export var arena_version: int = 1
@export var units: String = "cm"
@export_file("*.json") var export_server_json_path: String = "../Server/data/combat_v2/arenas/arena_skirmish_v2.json"
@export var bounds_min_x_cm: int = -1200
@export var bounds_max_x_cm: int = 1200
@export var bounds_min_z_cm: int = -900
@export var bounds_max_z_cm: int = 900
@export var godot_units_to_cm: float = 100.0

@export_group("Manual Export")
@export_tool_button("Export Arena JSON") var export_arena_json_button: Callable = export_arena_now
var _export_now: bool = false
@export var export_now: bool:
	get:
		return _export_now
	set(value):
		_export_now = false
		if value:
			print("[ArenaAuthoring] export_now is a momentary trigger; it resets after requesting export.")
			export_arena_now()

@export_group("Last Export Status")
@export_multiline var last_export_status: String = "Not exported in this editor session."
@export_multiline var last_export_summary: String = ""
@export var last_export_path: String = ""
@export var last_export_debug_path: String = ""
@export var last_export_time: String = ""
@export_multiline var last_export_error: String = ""
@export var last_export_needs_checksum_update: bool = false
@export var last_export_obstacle_count: int = 0
@export var last_export_zone_count: int = 0


func export_arena_now() -> void:
	export_server_json()


func export_server_json() -> void:
	last_export_error = ""
	last_export_summary = ""
	last_export_status = "Export requested."
	last_export_time = Time.get_datetime_string_from_system(false, true)
	last_export_path = ""
	last_export_debug_path = ""
	last_export_needs_checksum_update = false
	last_export_obstacle_count = 0
	last_export_zone_count = 0
	print("[ArenaAuthoring] Export requested")
	print("[ArenaAuthoring] Export target: %s" % export_server_json_path)
	if not Engine.is_editor_hint():
		var runtime_error: String = "Export is editor/dev-only and is ignored at runtime."
		last_export_error = runtime_error
		last_export_status = "Export blocked: runtime client cannot write server files."
		push_warning("[ArenaAuthoring] %s" % runtime_error)
		return
	var exporter: ArenaJsonExporterScript = ArenaJsonExporterScript.new()
	var result: Dictionary = exporter.export_arena(self)
	if bool(result.get("ok", false)):
		last_export_path = str(result.get("path", ""))
		last_export_debug_path = str(result.get("generated_path", ""))
		last_export_obstacle_count = int(result.get("obstacles", 0))
		last_export_zone_count = int(result.get("zone_count", 0))
		last_export_needs_checksum_update = true
		last_export_status = "Export success. Checksum is pending; run server checksum update next."
		last_export_summary = _build_export_summary(result)
		print("[ArenaAuthoring] Export success.")
		print("[ArenaAuthoring] Server JSON: %s" % last_export_path)
		print("[ArenaAuthoring] Debug JSON: %s" % last_export_debug_path)
		print("[ArenaAuthoring] Checksum is pending.")
		for warning: String in _as_string_array(result.get("warnings", [])):
			var warning_text: String = "[ArenaAuthoring][WARN] %s" % warning
			push_warning(warning_text)
			print(warning_text)
		print(last_export_summary)
		print(_build_next_commands_text(last_export_path))
	else:
		last_export_error = str(result.get("error", "unknown"))
		last_export_status = "Export failed."
		push_error("[ArenaAuthoring] Export failed: %s" % last_export_error)


func world_to_server_cm(world_position: Vector3) -> Dictionary:
	var local_position: Vector3 = to_local(world_position)
	return {
		"x": int(round(local_position.x * godot_units_to_cm)),
		"z": int(round(local_position.z * godot_units_to_cm)),
	}


func world_to_server_vector2i(world_position: Vector3) -> Vector2i:
	var point: Dictionary = world_to_server_cm(world_position)
	return Vector2i(int(point.get("x", 0)), int(point.get("z", 0)))


func _build_export_summary(result: Dictionary) -> String:
	var bounds: Dictionary = result.get("bounds", {}) as Dictionary
	var lines: Array[String] = [
		"[ArenaAuthoring] Export summary:",
		"arena_id=%s" % str(result.get("arena_id", arena_id)),
		"arena_version=%d" % int(result.get("arena_version", arena_version)),
		"bounds=%s" % JSON.stringify(bounds),
		"spawn_zones=%d" % int(result.get("spawn_zones", 0)),
		"obstacles=%d" % int(result.get("obstacles", 0)),
		"blocking_obstacles=%d" % int(result.get("blocking_obstacles", 0)),
		"vision_blocking_obstacles=%d" % int(result.get("vision_blocking_obstacles", 0)),
		"terrain_zones=%d" % int(result.get("terrain_zones", 0)),
		"water_zones=%d" % int(result.get("water_zones", 0)),
		"hazard_zones=%d" % int(result.get("hazard_zones", 0)),
		"cover_zones=%d" % int(result.get("cover_zones", 0)),
		"elevation_zones=%d" % int(result.get("elevation_zones", 0)),
		"jumpable_barriers=%d" % int(result.get("jumpable_barriers", 0)),
		"checksum_status=%s" % str(result.get("checksum_status", "pending")),
		"warnings=%d" % _as_string_array(result.get("warnings", [])).size(),
	]
	return "\n".join(lines)


func _build_next_commands_text(server_json_path: String) -> String:
	var server_dir: String = _server_dir_from_json_path(server_json_path)
	var repo_root: String = server_dir.get_base_dir() if server_dir != "" else ProjectSettings.globalize_path("res://..")
	var lines: Array[String] = [
		"[ArenaAuthoring] Next commands:",
		"cd %s" % server_dir,
		".\\.venv\\Scripts\\python.exe scripts\\update_arena_checksum.py %s" % arena_id,
		".\\.venv\\Scripts\\python.exe scripts\\validate_arena.py %s" % arena_id,
		"[ArenaAuthoring] If Server\\.venv is absent, run from repo root:",
		"cd %s" % repo_root,
		".\\.venv\\Scripts\\python.exe Server\\scripts\\update_arena_checksum.py %s" % arena_id,
		".\\.venv\\Scripts\\python.exe Server\\scripts\\validate_arena.py %s" % arena_id,
	]
	return "\n".join(lines)


func _server_dir_from_json_path(server_json_path: String) -> String:
	var path: String = server_json_path
	if path.strip_edges() == "":
		path = ProjectSettings.globalize_path("res://" + export_server_json_path)
	var dir_path: String = path.get_base_dir()
	for _i: int in range(3):
		dir_path = dir_path.get_base_dir()
	return dir_path


func _as_string_array(value: Variant) -> Array[String]:
	var output: Array[String] = []
	if value is Array:
		var raw_array: Array = value as Array
		for raw_value: Variant in raw_array:
			output.append(str(raw_value))
	return output
