extends Node

const ArenaScene := preload("res://scenes/arena/ArenaScene.tscn")


func _ready() -> void:
	call_deferred("_run")


func _run() -> void:
	var arena: Control = ArenaScene.instantiate()
	add_child(arena)
	for _index: int in range(4):
		await get_tree().process_frame
	var catalog := {
		"ok": true,
		"bosses": [{"id": "phase2f-boss", "display_name": "Phase 2F Boss", "category": "SOLO", "current_level": 1, "max_heroes": 1}],
		"calendar": [{"boss_identity_id": "phase2f-boss", "availability": "OPEN", "current_level": 1}],
	}
	arena.call("_on_raid_state_changed", "CATALOG", catalog)
	await get_tree().process_frame
	arena.call("_on_raid_state_changed", "ROOM_LOBBY", {"id": "phase2f-room", "state": "PREPARING", "participants": []})
	await get_tree().process_frame
	arena.call("_on_raid_state_changed", "RESULT", {
		"room_id": "phase2f-room",
		"outcome": "RAIDERS_VICTORY",
		"summary": {"winner_team": "a", "total_ticks": 1},
	})
	await get_tree().process_frame
	var surface: VBoxContainer = arena.get("_raid_surface")
	var rendered_text := ""
	if surface != null:
		for child in surface.get_children():
			if child is Label:
				rendered_text += " " + str((child as Label).text)
			elif child is Button:
				rendered_text += " " + str((child as Button).text)
	var required: Array[String] = ["Raid result", "Watch Replay", "Open Warehouse"]
	for item: String in required:
		if rendered_text.find(item) < 0:
			push_error("[RaidUIProjection] missing rendered contract: %s" % item)
			arena.queue_free()
			get_tree().quit(1)
			return
	print("[RaidUIProjection] PASS catalog/lobby/result/replay/warehouse projection")
	arena.queue_free()
	get_tree().quit(0)
