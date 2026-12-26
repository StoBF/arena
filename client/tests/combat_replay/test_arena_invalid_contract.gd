extends SceneTree

const ContractScript := preload("res://scripts/arena_authoring/ArenaGameplayContract.gd")


func _initialize() -> void:
	var path := "res://generated/arenas/arena_skirmish_v2.json"
	var parsed = JSON.parse_string(FileAccess.get_file_as_string(path))
	if not (parsed is Dictionary):
		_fail("canonical arena could not be parsed")
		return
	var contract := ContractScript.new()
	var version: Dictionary = parsed.duplicate(true)
	version["arena_version"] = 2
	version["checksum"] = contract.compute_checksum(version)
	var version_result: Dictionary = contract.validate_definition(version)
	if bool(version_result.get("ok", true)) or not str(version_result.get("error", "")).contains("Unsupported arena version"):
		_fail("unsupported schema version was accepted")
		return
	var coordinate: Dictionary = parsed.duplicate(true)
	coordinate["water_zones"][0]["movement_cost_multiplier"] = INF
	if contract.compute_checksum(coordinate) != "":
		_fail("Infinity produced a gameplay checksum")
		return
	var coordinate_result: Dictionary = contract.validate_definition(coordinate)
	if bool(coordinate_result.get("ok", true)) or not str(coordinate_result.get("error", "")).contains("NaN/Infinity"):
		_fail("invalid coordinate value was accepted")
		return
	print("[ArenaInvalidContract] PASS unsupported_version_rejected=true invalid_coordinate_rejected=true")
	quit(0)


func _fail(message: String) -> void:
	push_error("[ArenaInvalidContract] %s" % message)
	quit(1)
