extends SceneTree

const ArenaSceneScript := preload("res://scenes/arena/ArenaScene.gd")


func _initialize() -> void:
	call_deferred("_run_tests")


func _run_tests() -> void:
	var exit_code: int = 0
	var arena: Control = ArenaSceneScript.new()
	arena.set("_heroes", [{"id": 20.0, "name": "Float Id Hero"}])

	var from_int: Dictionary = arena.call("_find_available_hero_by_id", 20)
	var from_float: Dictionary = arena.call("_find_available_hero_by_id", 20.0)
	var from_string: Dictionary = arena.call("_find_available_hero_by_id", "20")

	if not _expect(not from_int.is_empty(), "Expected int id lookup to find hero with float id."):
		exit_code = 1
	elif not _expect(not from_float.is_empty(), "Expected float id lookup to find hero with float id."):
		exit_code = 1
	elif not _expect(not from_string.is_empty(), "Expected string id lookup to find hero with float id."):
		exit_code = 1
	elif not _expect(int(arena.call("_safe_int", from_int.get("id", 0), 0)) == 20, "Expected normalized hero id 20."):
		exit_code = 1

	arena.queue_free()
	if exit_code == 0:
		print("[ArenaHeroSelectionLookupTest] All tests passed.")
	quit(exit_code)


func _expect(condition: bool, message: String) -> bool:
	if condition:
		return true
	push_error("[ArenaHeroSelectionLookupTest] %s" % message)
	return false
