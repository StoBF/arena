extends RefCounted

const ArenaGameplayContractScript := preload("res://scripts/arena_authoring/ArenaGameplayContract.gd")

const DEFAULT_ARENA_ID := "arena_skirmish_v2"
const DEBUG_FALLBACK_SCENE_PATH := "res://scenes/combat/arenas/Arena_Prototype_01.tscn"

const _ARENA_SCENES := {
	"arena_skirmish_v2": "res://scenes/combat/arenas/Arena_Skirmish_V2.tscn",
	"signal_ring_v1": "res://scenes/combat/arenas/signal_ring_v1.tscn",
	"relay_station_v1": "res://scenes/combat/arenas/relay_station_v1.tscn",
	"vault_warden_lair_v1": "res://scenes/combat/arenas/vault_warden_lair_v1.tscn",
}


func get_scene_path(arena_id: String) -> String:
	var normalized_id: String = arena_id.strip_edges()
	if normalized_id == "":
		normalized_id = DEFAULT_ARENA_ID
	return str(_ARENA_SCENES.get(normalized_id, ""))


func get_default_scene_path() -> String:
	return str(_ARENA_SCENES.get(DEFAULT_ARENA_ID, DEBUG_FALLBACK_SCENE_PATH))


func load_arena_scene(arena_id: String) -> PackedScene:
	var scene_path: String = get_scene_path(arena_id)
	if scene_path == "":
		return null
	return load(scene_path) as PackedScene


func load_debug_fallback_scene() -> PackedScene:
	return load(DEBUG_FALLBACK_SCENE_PATH) as PackedScene


func load_local_arena_definition(arena_id: String) -> Dictionary:
	var normalized_id: String = arena_id.strip_edges()
	if normalized_id == "":
		return {"ok": false, "error": "Arena ID is missing."}
	var path: String = "res://generated/arenas/%s.json" % normalized_id
	if not FileAccess.file_exists(path):
		return {"ok": false, "error": "Unknown local arena ID '%s'." % normalized_id}
	var parsed: Variant = JSON.parse_string(FileAccess.get_file_as_string(path))
	if not (parsed is Dictionary):
		return {"ok": false, "error": "Local arena definition is malformed JSON."}
	var definition: Dictionary = (parsed as Dictionary).duplicate(true)
	var validation: Dictionary = ArenaGameplayContractScript.new().validate_definition(definition)
	if not bool(validation.get("ok", false)):
		return validation
	validation["definition"] = definition
	validation["path"] = path
	return validation


func validate_replay_arena(arena_id: String, arena_version: int, expected_checksum: String) -> Dictionary:
	var expected_id: String = arena_id.strip_edges()
	var checksum: String = expected_checksum.strip_edges()
	if expected_id == "debug_arena" and checksum == "":
		return {"ok": true, "legacy_debug_policy": true, "arena_id": expected_id, "arena_version": arena_version}
	if checksum == "":
		return _replay_error("Replay manifest is missing required arena checksum.", expected_id, "", checksum, "")
	var local: Dictionary = load_local_arena_definition(expected_id)
	if not bool(local.get("ok", false)):
		return _replay_error(str(local.get("error", "Local arena is unavailable.")), expected_id, "", checksum, str(local.get("checksum", local.get("computed_checksum", ""))))
	var actual_id: String = str(local.get("arena_id", ""))
	var actual_version: int = int(local.get("arena_version", 0))
	var actual_checksum: String = str(local.get("checksum", ""))
	if actual_id != expected_id or actual_version != arena_version or actual_checksum != checksum:
		return _replay_error("Replay arena contract mismatch.", expected_id, actual_id, checksum, actual_checksum)
	var scene_path := get_scene_path(expected_id)
	if scene_path == "" or not ResourceLoader.exists(scene_path, "PackedScene"):
		return _replay_error("Replay arena scene is unavailable.", expected_id, actual_id, checksum, actual_checksum)
	return {"ok": true, "arena_id": actual_id, "arena_version": actual_version, "checksum": actual_checksum, "definition": local.get("definition", {})}


func validate_manifest_initial_identity(manifest: Dictionary, initial: Dictionary) -> Dictionary:
	# A checksum may validate locally while the embedded simulation snapshot
	# names a different map. Never let scene selection and playback disagree.
	var manifest_id := str(manifest.get("arena_id", manifest.get("arenaId", ""))).strip_edges()
	var initial_id := str(initial.get("arena_id", initial.get("arenaId", ""))).strip_edges()
	var manifest_checksum := str(manifest.get("arena_checksum", manifest.get("arenaChecksum", ""))).strip_edges()
	var initial_checksum := str(initial.get("arena_checksum", initial.get("arenaChecksum", ""))).strip_edges()
	# Historical debug-only fixtures have no gameplay checksum or map revision.
	if manifest_id == "debug_arena" and manifest_checksum == "" and initial_id in ["", "debug_arena"] and initial_checksum == "":
		return {"ok": true, "legacy_debug_policy": true}
	var fields := [
		["arena_id", "arenaId"],
		["arena_version", "arenaVersion"],
		["arena_checksum", "arenaChecksum"],
	]
	for pair: Array in fields:
		var key: String = pair[0]
		var alias: String = pair[1]
		if (not manifest.has(key) and not manifest.has(alias)) or (not initial.has(key) and not initial.has(alias)):
			return {"ok": false, "error": "Replay arena identity field is missing from manifest or initial state: %s." % key}
		var left: Variant = manifest.get(key, manifest.get(alias))
		var right: Variant = initial.get(key, initial.get(alias))
		var same := int(left) == int(right) if key == "arena_version" else str(left).strip_edges() == str(right).strip_edges()
		if not same:
			return {"ok": false, "error": "Replay arena identity mismatch between manifest and initial state: %s." % key}
	return {"ok": true}


func _replay_error(reason: String, expected_id: String, actual_id: String, expected_checksum: String, actual_checksum: String) -> Dictionary:
	return {
		"ok": false,
		"error": "%s expected_arena_id=%s actual_arena_id=%s expected_checksum=%s actual_checksum=%s supported_arena_version=%d" % [reason, expected_id, actual_id, expected_checksum, actual_checksum, ArenaGameplayContractScript.SUPPORTED_ARENA_VERSION],
	}
