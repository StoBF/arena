extends Node
## Leaving a manual room: the host keeps the room, everyone is told what happened,
## and a leave names the visit it ends. The server is replaced by queued answers.
const Text := preload("res://scripts/arena/ArenaText.gd")
var checks := 0
var failures := 0

class Probe extends "res://tests/arena_ui_scene_probe.gd":
	var sent: Array = []
	var answers: Array = []
	var server_room: Dictionary = {}
	func _post_leave(path: String, room: Dictionary) -> Dictionary:
		sent.append([path, int(room.get("seat_version", 0))])
		return answers.pop_front()
	func _get_room(_room_id: int) -> Dictionary:
		return server_room
	func _fetch_arena_options() -> void:
		pass
	func _refresh_room_data() -> void:
		if not server_room.is_empty():
			_apply_room_snapshot(server_room, "test")

func check(value: bool, label: String) -> void:
	checks += 1
	if not value:
		failures += 1
		push_error("[ManualRoomLeave] " + label)

func room(id: int, version: int, changes: Dictionary = {}) -> Dictionary:
	var value := {"id": float(id), "mode": "five_v_five", "status": "planning", "state_version": float(version), "seat_version": 4.0,
		"team_a_ids": [7.0], "team_b_ids": [8.0], "team_a_hero_ids": [41.0], "team_b_hero_ids": [51.0], "ready_a": [7.0], "ready_b": [],
		"team_a_heroes": [{"id": 41.0, "owner_id": 7.0, "name": "Mine"}], "team_b_heroes": [{"id": 51.0, "owner_id": 8.0, "name": "Rival"}]}
	value.merge(changes, true)
	return value

func told(arena: Node, key: String, id: int) -> bool:
	return arena._arena_feedback.visible and arena._arena_feedback.text == Text.text(key, {"room": id}) and str(id) in arena._arena_feedback.text

func in_list(arena: Node) -> bool:
	return arena._state_name(arena._current_state) == "ROOM_LIST" and arena._selected_room_id == 0

func _ready() -> void:
	call_deferred("_run")

func _run() -> void:
	Text.locale = "en"
	AppState.set_user({"id": 7})
	var arena: Node = load("res://scenes/arena/ArenaScene.tscn").instantiate()
	arena.set_script(Probe)
	add_child(arena)
	await get_tree().process_frame

	# The guest leaves while the host is ready: same room, same hero, nothing agreed.
	arena._enter_matched_room(room(12, 5))
	check(arena._is_ready, "the host was ready against the old opponent")
	arena._planning.dirty = true
	arena.server_room = room(12, 6, {"status": "waiting", "team_b_ids": [], "team_b_hero_ids": [], "team_b_heroes": [], "ready_a": [], "planning_ends_at": null})
	arena._handle_room_ws_event({"event": "player_left", "room_id": 12, "user_id": 8})
	check(arena._state_name(arena._current_state) == "ROOM_VIEW" and arena._selected_room_id == 12, "the host stays in the same room")
	check(arena._selected_room_hero_ids() == [41] and not arena._is_ready, "the host keeps the hero and is no longer ready")
	check(not arena._planning.dirty, "orders drafted against the old lineup are dropped")
	check(told(arena, "arena_guest_left", 12), "the host is told that the opponent left")
	arena._apply_room_snapshot(room(12, 7, {"team_b_ids": [9.0], "ready_a": []}), "poll")
	check(not told(arena, "arena_guest_left", 12), "the message goes away when someone new joins")

	# The host leaves: the host and the guest get different, exact reasons.
	arena.answers = [{"ok": true, "_status_code": 200, "room_status": "cancelled"}]
	await arena._on_leave_room_pressed()
	check(in_list(arena) and told(arena, "arena_you_closed", 12), "the host is told that the room was closed")
	var as_guest := {"team_a_ids": [8.0], "team_b_ids": [7.0], "ready_a": []}
	arena._enter_matched_room(room(13, 5, as_guest))
	arena._apply_room_snapshot(room(13, 6, {"status": "cancelled", "team_a_ids": [], "team_b_ids": [7.0], "team_a_hero_ids": [], "team_b_hero_ids": [], "ready_a": []}), "poll")
	check(in_list(arena) and told(arena, "arena_host_left", 13), "the guest is told that the host left")
	arena._enter_matched_room(room(14, 5, as_guest))
	arena._apply_room_snapshot(room(14, 6, as_guest.merged({"status": "cancelled", "team_a_hero_ids": [], "team_b_hero_ids": []})), "poll")
	check(in_list(arena) and told(arena, "arena_room_closed", 14), "a planning timeout is not blamed on the host")

	# The guest leaves; a plan change since the last poll must not trap them.
	arena._enter_matched_room(room(15, 5, as_guest))
	arena.sent.clear()
	arena.server_room = room(15, 6, as_guest.merged({"seat_version": 5.0}))
	arena.answers = [{"ok": false, "_status_code": 409, "detail": {"code": "ROOM_LEAVE_STALE"}}, {"ok": true, "_status_code": 200, "room_status": "waiting"}]
	await arena._on_leave_room_pressed()
	check(arena.sent == [["/battle/room/15/leave", 4], ["/battle/room/15/leave", 5]], "a leave names the visit and is repeated once with fresh data")
	check(in_list(arena) and told(arena, "arena_you_left", 15), "the guest is told that they left")

	# The answer to a leave was lost: the server no longer lists the player.
	arena._enter_matched_room(room(16, 5, as_guest))
	arena.server_room = room(16, 6, {"status": "waiting", "team_a_ids": [8.0], "team_b_ids": [], "team_b_hero_ids": [], "spectator": true})
	arena.answers = [{"ok": false, "_status_code": 0}]
	await arena._on_leave_room_pressed()
	check(in_list(arena) and told(arena, "arena_you_left", 16), "a lost answer does not turn the player into a spectator")

	# The battle won the race: the room stays on screen.
	arena._enter_matched_room(room(17, 5, as_guest))
	arena.server_room = room(17, 6, as_guest)
	arena.answers = [{"ok": false, "_status_code": 409, "detail": {"code": "EXECUTION_PLANNING_FROZEN"}}]
	await arena._on_leave_room_pressed()
	check(arena._selected_room_id == 17 and not arena._room_action_in_progress, "a refused leave keeps the player in the room")
	arena.queue_free()
	await get_tree().process_frame
	print("[ManualRoomLeave] assertions=%d failures=%d" % [checks, failures])
	get_tree().quit(0 if failures == 0 else 1)
