extends RefCounted

const DEFAULT_ARENA_ID := "arena_skirmish_v2"
const DEBUG_FALLBACK_SCENE_PATH := "res://scenes/combat/arenas/Arena_Prototype_01.tscn"

const _ARENA_SCENES := {
	"arena_skirmish_v2": "res://scenes/combat/arenas/Arena_Skirmish_V2.tscn",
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
