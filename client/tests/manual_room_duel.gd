extends "res://tests/local_arena_player.gd"
## One real client, driven step by step by Server/tests/manual_room_duel_acceptance.py.
## Every action is a mouse event in the window. No room, hero or queue handler is called.
var folder := OS.get_environment("ARENA_CAPTURE_DIR")
var side := OS.get_environment("ARENA_SIDE")
var serial := 1

func _process(_delta: float) -> bool:
	return false

func arena_opened() -> void:
	await super.arena_opened()
	while not failed:
		var path := folder.path_join("%s-%d.cmd.json" % [side, serial])
		if not FileAccess.file_exists(path):
			if FileAccess.file_exists(folder.path_join("abort")):
				quit(3)
				return
			await create_timer(0.05).timeout
			continue
		var command: Variant = JSON.parse_string(FileAccess.get_file_as_string(path))
		if not command is Dictionary:
			await process_frame
			continue
		var answer: Dictionary = await perform(command)
		var target := folder.path_join("%s-%d.ack.json" % [side, serial])
		var file := FileAccess.open(target + ".part", FileAccess.WRITE)
		file.store_string(JSON.stringify(answer))
		file.close()
		DirAccess.rename_absolute(target + ".part", target)
		serial += 1
		if command.do == "quit":
			root.close_requested.emit()
			return

func perform(command: Dictionary) -> Dictionary:
	match str(command.do):
		"click":
			return await click_control(find_control(str(command.name)))
		"row":
			return await click_row(find_control(str(command.name)), command)
		"drag":
			return await drag(find_control(str(command.name)), find_control(str(command.to)))
		"shot":
			await process_frame
			await RenderingServer.frame_post_draw
			return {"ok": root.get_texture().get_image().save_png(folder.path_join(str(command.file))) == OK}
	return snapshot()

func find_control(key: String) -> Control:
	return page().find_child(key, true, false) as Control if is_instance_valid(page()) else null

func click_control(control: Control) -> Dictionary:
	if control == null or not control.is_visible_in_tree():
		return {"ok": false, "why": "not visible"}
	if control is BaseButton and control.disabled:
		return {"ok": false, "why": "disabled", "text": control.get("text"), "tip": control.tooltip_text}
	return await mouse(control, control.size / 2.0)

func click_row(list: ItemList, command: Dictionary) -> Dictionary:
	if list == null or not list.is_visible_in_tree():
		return {"ok": false, "why": "not visible"}
	for index in list.item_count:
		var matches: bool = int(list.get_item_metadata(index)) == int(command.meta) if command.has("meta") and list.get_item_metadata(index) != null else command.has("text") and str(command.text) in list.get_item_text(index)
		if not matches:
			continue
		if list.is_item_disabled(index):
			return {"ok": false, "why": "disabled", "text": list.get_item_text(index)}
		list.ensure_current_is_visible()
		var rect := list.get_item_rect(index)
		rect.position.y -= list.get_v_scroll_bar().value
		return await mouse(list, rect.get_center())
	return {"ok": false, "why": "no such row"}

func mouse(control: Control, local: Vector2) -> Dictionary:
	var parent := control.get_parent()
	while parent != null:
		if parent is ScrollContainer:
			parent.ensure_control_visible(control)
		parent = parent.get_parent()
	await process_frame
	await process_frame
	if not is_instance_valid(control):
		return {"ok": false, "why": "replaced while clicking"}
	var at: Vector2 = control.get_global_transform_with_canvas() * local
	var motion := InputEventMouseMotion.new()
	motion.position = at
	motion.global_position = at
	root.push_input(motion, true)
	await process_frame
	var hit := root.gui_get_hovered_control()
	var reached := is_instance_valid(hit) and is_instance_valid(control) and (hit == control or control.is_ancestor_of(hit))
	var hit_name := str(hit.get_path()) if is_instance_valid(hit) else ""
	for pressed in [true, false]:
		var event := InputEventMouseButton.new()
		event.button_index = MOUSE_BUTTON_LEFT
		event.pressed = pressed
		event.button_mask = MOUSE_BUTTON_MASK_LEFT if pressed else 0
		event.position = at
		event.global_position = at
		root.push_input(event, true)
		await process_frame
	return {"ok": reached, "why": "" if reached else "covered by " + hit_name, "at": str(at)}

## Press on one control, move with the button held, release over the other.
func drag(source: Control, target: Control) -> Dictionary:
	for control in [source, target]:
		if control == null or not control.is_visible_in_tree():
			return {"ok": false, "why": "not visible"}
		if control is BaseButton and control.disabled:
			return {"ok": false, "why": "disabled", "text": control.get("text"), "tip": control.tooltip_text}
	var parent := source.get_parent()
	while parent != null:
		if parent is ScrollContainer:
			parent.ensure_control_visible(source)
		parent = parent.get_parent()
	await process_frame
	await process_frame
	if not is_instance_valid(source) or not is_instance_valid(target):
		return {"ok": false, "why": "replaced while dragging"}
	var from: Vector2 = source.get_global_transform_with_canvas() * (source.size / 2.0)
	var to: Vector2 = target.get_global_transform_with_canvas() * (target.size / 2.0)
	await pointer(from, false)
	await button(from, true)
	for step in range(1, 9):
		await pointer(from.lerp(to, step / 8.0), true)
	var dragging := root.gui_is_dragging()
	await button(to, false)
	return {"ok": dragging and root.gui_is_drag_successful(), "why": "" if dragging else "the drag never started"}

func pointer(at: Vector2, held: bool) -> void:
	var motion := InputEventMouseMotion.new()
	motion.position = at
	motion.global_position = at
	motion.relative = Vector2(8, 8)
	motion.button_mask = MOUSE_BUTTON_MASK_LEFT if held else 0
	root.push_input(motion, true)
	await process_frame

func button(at: Vector2, pressed: bool) -> void:
	var event := InputEventMouseButton.new()
	event.button_index = MOUSE_BUTTON_LEFT
	event.pressed = pressed
	event.button_mask = MOUSE_BUTTON_MASK_LEFT if pressed else 0
	event.position = at
	event.global_position = at
	root.push_input(event, true)
	await process_frame

func snapshot() -> Dictionary:
	var out := {"ok": true, "scene": str(ui.get("_current_scene_name")), "user": app.user_id()}
	if not scene_is("Arena"):
		return out
	var arena := page()
	out["state"] = arena.call("_state_name", arena.get("_current_state"))
	out["room"] = int(arena.get("_selected_room_id"))
	var room: Dictionary = arena.get("_current_room")
	for key in ["status", "team_a_ids", "team_b_ids", "team_a_hero_ids", "team_b_hero_ids", "ready_a", "ready_b"]:
		out[key] = room.get(key)
	out["selected"] = arena.call("_selected_room_hero_ids")
	var feedback: Label = arena.get("_arena_feedback")
	out["feedback"] = feedback.text if feedback.is_visible_in_tree() else ""
	for key in ["RoomStatusLabel", "ReadyBtn", "JoinRoomBtn", "CreateRoomBtn", "LeaveRoomBtn", "BackToArenaBtn", "ResultTitle", "BattleResultSummary", "ArenaSkipReplay"]:
		var control := find_control(key)
		if control != null and control.is_visible_in_tree():
			out[key] = {"text": control.get("text"), "tip": control.tooltip_text, "disabled": control is BaseButton and control.disabled}
	var chips := {}
	var board: Node = arena.get("_preparation_board")
	for chip in board.find_children("*", "Button", true, false):
		var chip_name := str(chip.name)
		if (chip_name.begins_with("Roster_") or chip_name.begins_with("Slot_")) and chip.is_visible_in_tree():
			chips[chip_name] = {"text": chip.text, "tip": chip.tooltip_text, "disabled": chip.disabled}
	out["chips"] = chips
	var lists := {}
	for key in ["QueueHeroList", "RoomList"]:
		var list := find_control(key) as ItemList
		if list != null and list.is_visible_in_tree():
			var rows: Array = []
			for index in list.item_count:
				rows.append([list.get_item_metadata(index), list.get_item_text(index), list.is_item_disabled(index)])
			lists[key] = rows
	out["lists"] = lists
	out["result"] = arena.get("_last_result_payload").get("winner_team") if arena.get("_result_loaded") else null
	return out
