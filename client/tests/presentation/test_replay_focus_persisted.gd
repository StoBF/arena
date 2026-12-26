extends SceneTree

const FocusScript := preload("res://scripts/combat_replay/ReplayPresentationFocus.gd")

func _init() -> void:
	var path := OS.get_environment("ARENA_REPLAY_PACKAGE_JSON")
	var source: Variant = JSON.parse_string(FileAccess.get_file_as_string(path))
	var root: Dictionary = source as Dictionary
	var focus := FocusScript.new()
	var snapshots: Array = []
	var manifest: Dictionary = root.get("manifest", {}) as Dictionary
	var initial_state: Dictionary = manifest.get("initial_state", {}) as Dictionary
	for participant: Dictionary in (initial_state.get("participants", []) as Array):
		snapshots.append({"combatant_id": str(participant.get("combatant_id", "")), "state": "ready", "is_dead": false, "current_action": "ready"})
	var events: Array = root.get("events", []) as Array
	var max_tick := 0
	for index: int in range(0, mini(240, events.size() - 1) + 1):
		var event: Dictionary = events[index]
		focus.record_event(event)
		max_tick = max(max_tick, int(event.get("tick", 0)))
	var result: Dictionary = focus.select_focus(snapshots, max_tick)
	print(JSON.stringify(result))
	quit()
