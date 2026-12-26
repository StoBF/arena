extends SceneTree

const ContractScript := preload("res://scripts/arena_authoring/ArenaGameplayContract.gd")


func _initialize() -> void:
	call_deferred("_run")


func _run() -> void:
	var input_path: String = OS.get_environment("ARENA_PARITY_INPUT_JSON")
	var output_path: String = OS.get_environment("ARENA_PARITY_OUTPUT_JSON")
	var source: Variant = JSON.parse_string(FileAccess.get_file_as_string(input_path))
	if not (source is Dictionary):
		push_error("[ArenaChecksumParity] invalid input")
		quit(1)
		return
	var contract := ContractScript.new()
	var results: Array[Dictionary] = []
	for raw_fixture: Variant in (source as Dictionary).get("fixtures", []):
		var fixture: Dictionary = raw_fixture as Dictionary
		var definition: Dictionary = (fixture.get("definition", {}) as Dictionary).duplicate(true)
		var result: Dictionary = {
			"name": str(fixture.get("name", "")),
			"checksum": contract.compute_checksum(definition),
			"canonical_json": contract.canonical_json(definition),
		}
		results.append(result)
	var output: Dictionary = {"algorithm": "sha256", "fixtures": results}
	var file: FileAccess = FileAccess.open(output_path, FileAccess.WRITE)
	file.store_string(JSON.stringify(output, "\t", false, true))
	file.close()
	print("[ArenaChecksumParity] PASS fixtures=%d" % results.size())
	quit(0)
