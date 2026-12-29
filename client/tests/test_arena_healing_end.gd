extends Node
## The Arena stays open while a treatment or a lesson ends on the server: the hero must
## become selectable without a click, and until then the list says what he is doing. The server is replaced by queued roster answers.
const Text := preload("res://scripts/arena/ArenaText.gd")
var checks := 0
var failures := 0

class Probe extends "res://tests/arena_ui_scene_probe.gd":
	var asked := 0
	var answers: Array = []
	func _fetch_arena_options() -> void:
		asked += 1
		if not answers.is_empty():
			var answer: Variant = answers.pop_front()
			if answer != null:  # null: the server did not answer.
				_apply_arena_roster({"ok": true, "roster": answer})

func check(value: bool, label: String) -> void:
	checks += 1
	if not value:
		failures += 1
		push_error("[ArenaHealingEnd] " + label)

func hero(id: int, title: String, activity: Variant = null, left: Variant = null) -> Dictionary:
	return {"id": float(id), "owner_id": 7.0, "owner_epoch": 1.0, "name": title, "available_for_gameplay": activity == null,
		"activity": activity, "activity_room_id": null, "healing_remaining_sec": left}

func locked(arena: Node, id: int) -> bool:
	var list: ItemList = arena._lobby.hero_list
	for index in list.item_count:
		if int(list.get_item_metadata(index)) == id:
			return list.is_item_disabled(index)
	return true

func shown(arena: Node, id: int) -> String:
	var list: ItemList = arena._lobby.hero_list
	for index in list.item_count:
		if int(list.get_item_metadata(index)) == id:
			return list.get_item_text(index)
	return ""

func asks_within(arena: Node, seconds: float) -> bool:
	# Game time, not the clock: a busy computer must not change the result.
	var before: int = arena.asked
	while arena.asked == before and seconds > 0.0:
		await get_tree().process_frame
		seconds -= get_process_delta_time()
	return arena.asked > before

func _ready() -> void:
	call_deferred("_run")

func _run() -> void:
	Text.locale = "en"
	AppState.set_user({"id": 7})
	var arena: Node = load("res://scenes/arena/ArenaScene.tscn").instantiate()
	arena.set_script(Probe)
	add_child(arena)
	await get_tree().process_frame
	# Signed in for the timer only: the chat and the queue must not call a real server.
	ChatManager.set_process(false)
	arena._lobby._polling = true
	AppState.set("_access_token", "test-only")
	Engine.time_scale = 10.0

	# The room list is open. The hero is treated for 20 more seconds.
	arena._apply_arena_roster({"ok": true, "roster": [hero(41, "Free"), hero(42, "Treated", "healing", 20.0)]})
	arena._set_state(arena.ArenaState.ROOM_LIST)
	arena._lobby._select_hero(0)
	check(arena._lobby.selected_hero_id == 41 and locked(arena, 42), "the treated hero cannot be chosen yet")
	check(not await asks_within(arena, 18.0), "nothing is asked before the treatment ends")
	arena.answers = [null, [hero(41, "Free"), hero(42, "Treated", "healing", 0.0)], [hero(41, "Free"), hero(42, "Treated")]]
	check(await asks_within(arena, 6.0), "the open Arena asks the server when the treatment ends")
	check(locked(arena, 42), "without an answer the hero stays busy")
	check(await asks_within(arena, 12.0) and locked(arena, 42), "an unanswered question is repeated; the server had not closed it yet")
	check(await asks_within(arena, 7.0) and not locked(arena, 42), "the hero is free without a click")
	check(arena._lobby.selected_hero_id == 41, "the player's own choice is kept")
	arena._lobby._select_hero(1)
	check(arena._lobby.selected_hero_id == 42 and not arena._lobby.find_button.disabled, "the healed hero can look for a battle")
	check(not await asks_within(arena, 70.0), "nobody is treated: nothing more is asked")

	# A lesson has no known end, so it is checked every ten seconds.
	arena._apply_arena_roster({"ok": true, "roster": [hero(41, "Free"), hero(42, "Pupil", "practice")]})
	check(locked(arena, 42), "a hero in a lesson cannot be chosen")
	arena.answers = [[hero(41, "Free"), hero(42, "Pupil", "practice")], [hero(41, "Free"), hero(42, "Pupil")]]
	check(await asks_within(arena, 12.0) and locked(arena, 42), "the open Arena asks whether the lesson has ended")
	check(await asks_within(arena, 12.0) and not locked(arena, 42), "the hero is free after the lesson without a click")
	check(not await asks_within(arena, 30.0), "the lesson is over: nothing more is asked")

	# The list names the reason in every language, also for a server value it does not know.
	for row: Array in [["en", "Busy: in a lesson", "Busy: healing", "Unavailable"], ["uk", "Зайнятий: на уроці", "Зайнятий: лікується", "Недоступний"],
			["pl", "Zajęty: na lekcji", "Zajęty: leczenie", "Niedostępny"]]:
		Text.locale = row[0]
		arena._apply_arena_roster({"ok": true, "roster": [hero(41, "Free"), hero(42, "Pupil", "practice"), hero(43, "Treated", "healing", 3600.0), hero(44, "Other", "unknown")]})
		check(shown(arena, 41) == "Free", row[0] + ": a free hero has no reason")
		for index in 3:
			check(shown(arena, 42 + index).ends_with(" · " + row[1 + index]), row[0] + ": the list says why the hero is busy: " + shown(arena, 42 + index))
	Text.locale = "en"

	# The same inside a room, where the hero is a button on the board.
	arena._enter_matched_room({"id": 12.0, "mode": "one_v_one", "status": "waiting", "state_version": 2.0, "team_a_ids": [7.0], "team_b_ids": [8.0],
		"team_a_hero_ids": [], "team_b_hero_ids": [], "team_a_heroes": [], "team_b_heroes": []})
	arena._apply_arena_roster({"ok": true, "roster": [hero(42, "Treated", "healing", 5.0)]})
	var busy: String = Text.text("arena_busy_healing")
	var chip := func() -> Button: return arena._preparation_board.find_child("Roster_a_42", true, false)
	check(busy in chip.call().text, "the board says why the hero is busy")
	arena.answers = [[hero(42, "Treated")]]
	check(await asks_within(arena, 9.0) and busy not in chip.call().text, "the board shows the healed hero as free")

	arena._apply_arena_roster({"ok": true, "roster": [hero(42, "Pupil", "practice")]})
	check(Text.text("arena_busy_practice") in chip.call().text, "the board says that the hero is in a lesson")

	# A treatment of an hour is checked once a minute, in case it was sped up or the computer slept.
	arena._apply_arena_roster({"ok": true, "roster": [hero(42, "Treated", "healing", 3600.0)]})
	check(not await asks_within(arena, 50.0), "a long treatment is not asked about all the time")
	check(await asks_within(arena, 15.0), "a long treatment is still checked once a minute")

	Engine.time_scale = 1.0
	check(NetworkManager._next_request_id == 1, "the test itself sent nothing over the network")
	AppState.set("_access_token", "")
	arena.queue_free()
	await get_tree().process_frame
	print("[ArenaHealingEnd] assertions=%d failures=%d" % [checks, failures])
	get_tree().quit(1 if failures else 0)
