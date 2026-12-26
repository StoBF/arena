extends SceneTree

const ExporterScript := preload("res://scripts/arena_authoring/ArenaJsonExporter.gd")
const ContractScript := preload("res://scripts/arena_authoring/ArenaGameplayContract.gd")


func _initialize() -> void:
	call_deferred("_run")


func _run() -> void:
	var output_path: String = OS.get_environment("ARENA_EXPORT_OUTPUT_JSON")
	if output_path == "":
		push_error("[ArenaExportContract] ARENA_EXPORT_OUTPUT_JSON is required")
		quit(1)
		return
	var packed: PackedScene = load("res://scenes/combat/arenas/Arena_Skirmish_V2.tscn") as PackedScene
	var arena: Node = packed.instantiate()
	get_root().add_child(arena)
	var authoring_root: Node = arena.get_node("AuthoringRoot")
	authoring_root.set("export_server_json_path", output_path)
	var exporter := ExporterScript.new()
	var first: Dictionary = exporter.export_arena(authoring_root)
	if not bool(first.get("ok", false)):
		push_error("[ArenaExportContract] first export failed: %s" % str(first.get("error", "")))
		quit(1)
		return
	var first_text: String = FileAccess.get_file_as_string(output_path)
	var first_definition: Variant = JSON.parse_string(first_text)
	var validation: Dictionary = ContractScript.new().validate_definition(first_definition as Dictionary)
	if not bool(validation.get("ok", false)):
		push_error("[ArenaExportContract] exported definition invalid: %s" % str(validation.get("error", "")))
		quit(1)
		return
	var second: Dictionary = exporter.export_arena(authoring_root)
	var second_text: String = FileAccess.get_file_as_string(output_path)
	if not bool(second.get("ok", false)) or first_text != second_text:
		push_error("[ArenaExportContract] repeated export is not byte-stable")
		quit(1)
		return
	print("[ArenaExportContract] PASS arena_id=%s checksum=%s bytes=%d warnings=%d" % [
		str(first.get("arena_id", "")), str(first.get("checksum", "")),
		first_text.to_utf8_buffer().size(), (first.get("warnings", []) as Array).size(),
	])
	arena.queue_free()
	await process_frame
	quit(0)
