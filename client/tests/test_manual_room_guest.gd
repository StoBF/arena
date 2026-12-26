extends Node
## A guest in a manually created 1v1 room: the click must be visible, a busy hero
## must explain itself, and only the server may mark a hero as committed.
const Text := preload("res://scripts/arena/ArenaText.gd")
var checks := 0
var failures := 0

func check(value: bool, label: String) -> void:
	checks += 1
	if not value:
		failures += 1
		push_error("[ManualRoomGuest] " + label)

func hero(id: int, title: String, activity: Variant = null, room: Variant = null) -> Dictionary:
	return {"id": id, "owner_id": 7, "owner_epoch": 1, "name": title, "available_for_gameplay": activity == null, "activity": activity, "activity_room_id": room}

func chip(arena: Node, chip_name: String) -> Button:
	return arena._preparation_board.find_child(chip_name, true, false)

func shown(button: Button) -> String:
	var parts := PackedStringArray([button.text])
	for child in button.get_children():
		if child is Label:
			parts.append(child.text)
	return " ".join(parts)

func _ready() -> void:
	call_deferred("_run")

func _run() -> void:
	Text.locale = "en"
	AppState.set_user({"id": 7})
	check(AppState.user_id() == 7, "test account is active")
	var arena: Node = load("res://scenes/arena/ArenaScene.tscn").instantiate()
	arena.set_script(load("res://tests/arena_ui_scene_probe.gd"))
	add_child(arena)
	await get_tree().process_frame
	arena._apply_arena_roster({"ok": true, "roster": [hero(41, "Free"), hero(42, "Spare"), hero(43, "Busy", "room", 5)]})
	# IDs arrive from JSON as floats and never coincide with player IDs here.
	var room := {"id": 12.0, "mode": "one_v_one", "status": "waiting", "state_version": 2.0, "team_a_ids": [8.0], "team_b_ids": [7.0],
		"team_a_hero_ids": [51.0], "team_b_hero_ids": [], "team_a_heroes": [{"id": 51.0, "owner_id": 8.0, "name": "Rival"}], "team_b_heroes": []}
	arena._enter_matched_room(room)
	check(chip(arena, "Roster_b_41") != null and chip(arena, "Roster_b_51") == null, "guest side lists only the guest's heroes")
	check("Free" not in shown(chip(arena, "Slot_b_0")), "seat starts empty")
	check(arena._ready_btn.disabled, "nothing to confirm yet")

	chip(arena, "Roster_b_41").pressed.emit()
	check("Free" in shown(chip(arena, "Slot_b_0")), "clicked hero appears in the guest seat")
	check(Text.text("arena_select_first") not in chip(arena, "Roster_b_41").text, "chosen hero no longer asks to be chosen")
	check(Text.text("arena_plan_accepted") not in chip(arena, "Roster_b_41").text, "a preview is not presented as confirmed")
	check(arena._selected_roster_is_valid_for_room() and arena._selected_room_hero_ids() == [41], "the same hero is ready to be confirmed")
	var button: Button = null
	for request in [31, 37]:
		var poll := room.duplicate(true)
		poll.merge({"ok": true, "_request_id": request, "_url": "/battle/room/12"}, true)
		arena._apply_room_snapshot(poll, "poll")
		if button == null: button = chip(arena, "Roster_b_42")
	check(is_instance_valid(button) and button == chip(arena, "Roster_b_42"), "a poll without changes keeps the hero buttons under the mouse")
	check("Free" in shown(chip(arena, "Slot_b_0")), "choice survives a server refresh")
	chip(arena, "Roster_b_42").pressed.emit()
	check("Spare" in shown(chip(arena, "Slot_b_0")), "choice can be changed before confirmation")

	chip(arena, "Roster_b_43").pressed.emit()
	check(arena._selected_room_hero_ids() == [42], "busy hero is not selected")
	check(arena._arena_feedback.visible and "#5" in arena._arena_feedback.text, "busy hero explains which room holds it")
	check("#5" in chip(arena, "Roster_b_43").text, "busy hero is marked in the roster")

	arena._selected_room_id = 0
	arena._on_join_room_pressed()
	check(arena._arena_feedback.text == Text.text("arena_pick_room"), "Join without a chosen room explains itself")

	# The draft creator sees the guest's confirmed hero and can still choose.
	arena._reset_room_flow_state(false)
	arena._enter_matched_room({"id": 13.0, "mode": "one_v_one", "status": "waiting", "state_version": 3.0, "team_a_ids": [7.0], "team_b_ids": [8.0],
		"team_a_hero_ids": [], "team_b_hero_ids": [51.0], "team_a_heroes": [], "team_b_heroes": [{"id": 51.0, "owner_id": 8.0, "name": "Rival"}]})
	chip(arena, "Roster_a_41").pressed.emit()
	check("Free" in shown(chip(arena, "Slot_a_0")) and "Rival" in shown(chip(arena, "Slot_b_0")), "creator chooses after the guest confirmed")
	arena.queue_free()
	await get_tree().process_frame
	print("[ManualRoomGuest] assertions=%d failures=%d" % [checks, failures])
	get_tree().quit(0 if failures == 0 else 1)
