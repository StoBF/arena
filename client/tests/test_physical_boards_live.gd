extends Node
const Delivery = preload("res://scripts/combat_replay/PhysicalBoardDelivery.gd")
var output_dir := OS.get_environment("ARENA_BOARD_TEST_OUTPUT")
func _ready() -> void:
	call_deferred("run")
func write_json(name: String, value: Dictionary) -> void:
	var file := FileAccess.open(output_dir.path_join(name), FileAccess.WRITE)
	file.store_string(JSON.stringify(value))
func run() -> void:
	AppState.store_tokens(OS.get_environment("ARENA_BOARD_TEST_TOKEN"), "", true)
	var arena: Node = load("res://scenes/combat/arenas/signal_ring_v1.tscn").instantiate()
	get_tree().root.add_child(arena)
	var boards := Delivery.new()
	get_tree().root.add_child(boards)
	boards.configure(arena, "signal_ring_v1", {"context":"match", "room_id":int(OS.get_environment("ARENA_BOARD_TEST_ROOM"))})
	for i in range(600):
		await get_tree().create_timer(0.05).timeout
		if boards.diagnostics.metadata_requests > 0 and not boards._busy:
			break
	var slots: Dictionary = boards._slots
	var active := []
	for id: String in slots:
		if not str(slots[id].digest).is_empty():
			active.append(id)
	if active.size() != 2 or boards.diagnostics.asset_requests != 1:
		write_json("godot-failure.json", {"stage":"initial", "active":active, "diagnostics":boards.diagnostics})
		get_tree().quit(1)
		return
	var before := {}
	for id: String in active:
		before[id] = slots[id].material.albedo_texture.get_instance_id()
	await boards.refresh()
	for id: String in active:
		if slots[id].material.albedo_texture.get_instance_id() != before[id]:
			write_json("godot-failure.json", {"stage":"unchanged_refresh"})
			get_tree().quit(1)
			return
	write_json("godot-ready.json", {"active_slots":active, "metadata_requests":boards.diagnostics.metadata_requests, "asset_requests":boards.diagnostics.asset_requests})
	for i in range(600):
		if FileAccess.file_exists(output_dir.path_join("withdrawn.signal")):
			break
		await get_tree().create_timer(0.05).timeout
	if not FileAccess.file_exists(output_dir.path_join("withdrawn.signal")):
		write_json("godot-failure.json", {"stage":"withdrawal_timeout"})
		get_tree().quit(1)
		return
	await boards.refresh()
	var remaining := []
	for id: String in slots:
		if not str(slots[id].digest).is_empty():
			remaining.append(id)
	if remaining.size() != 1 or slots[remaining[0]].material.albedo_texture.get_instance_id() != before[remaining[0]]:
		write_json("godot-failure.json", {"stage":"withdrawal", "remaining":remaining})
		get_tree().quit(1)
		return
	AppState.clear_tokens()
	var neutral := true
	for id: String in slots:
		neutral = neutral and slots[id].material.albedo_texture == slots[id].texture
	write_json("godot-result.json", {"passed":neutral, "initial_active_slots":active, "remaining_after_withdrawal":remaining, "deduplicated_downloads":boards.diagnostics.asset_requests, "logout_neutral":neutral})
	get_tree().quit(0 if neutral else 1)
