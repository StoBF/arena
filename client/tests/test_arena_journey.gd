extends Node

const Resolver := preload("res://scripts/combat_replay/CombatReplayLaunchResolver.gd")
const Words := preload("res://scripts/arena/ArenaText.gd")
const Moments := preload("res://scripts/arena/ArenaTacticMoments.gd")
var failures := 0
var checks := 0
var events_requested := 0

class RosterRead extends "res://autoload/HeroManager.gd":
	var calls := 0
	var response_status := 0

	func _request_page(_offset: int) -> Dictionary:
		calls += 1
		if calls == 1:
			return {"ok":false, "_status_code":response_status}
		return {"ok":true, "items":[{"id":93,"owner_id":7}], "total":1}

func check(ok: bool, label: String) -> void:
	checks += 1
	if not ok:
		failures += 1
		print("FAIL ", label)

func _manifest(_id: int) -> Dictionary:
	return {"ok":true, "battle_uuid":"other", "manifest":{"battle_uuid":"other","summary":{}}}

func _events(_id: String) -> Dictionary:
	events_requested += 1
	return {"ok":true, "events":[{"tick":1}]}

func _checkpoints(_id: String) -> Dictionary:
	return {"ok":false, "_status_code":404}

func _ready() -> void:
	call_deferred("_run")

func _run() -> void:
	AppState.set_user({"id":7})
	var roster_read := RosterRead.new()
	add_child(roster_read)
	await roster_read.load_heroes()
	check(roster_read.calls == 2 and roster_read.find_hero(93).get("id") == 93, "one timeout recovers roster")
	roster_read.calls = 0
	roster_read.response_status = 403
	await roster_read.load_heroes()
	check(roster_read.calls == 1, "do not retry rejected access")
	roster_read.queue_free()
	var resolver := Resolver.new(_manifest, _events, _checkpoints)
	var payload := await resolver.resolve_launch_payload(7, {"room_id":7,"battle_uuid":"first"}, {})
	check(events_requested == 0 and not payload.has("replay_inputs"), "wrong battle cannot launch or fetch events")
	var arena = load("res://scenes/arena/ArenaScene.tscn").instantiate()
	arena.set_script(load("res://tests/arena_ui_scene_probe.gd"))
	add_child(arena)
	arena._selected_room_id = 7
	arena._apply_room_snapshot({"room":{"id":8,"state_version":450,"status":"planning"}}, "late")
	check(arena._room_versions.is_empty(), "foreign room cannot advance a local revision")
	check(not arena._roster_confirmed([1],[1,2]), "server roster superset cannot be marked successful")
	check(not arena._roster_confirmed([2,1],[1,2]), "order mismatches are rejected")
	check(arena._roster_confirmed([1,2],[1.0,2.0]), "canonical numeric JSON identities accepted")
	var lobby = arena._lobby
	lobby.configure_approach({"ok":true, "enabled":true, "approaches":["pressure","protect"], "default":"pressure"})
	var choice := {}
	lobby.attach_approach(choice)
	check(choice=={"arena_approach":"pressure"},"legal default sent only when advertised")
	lobby.approach.item_selected.emit(1)
	lobby.attach_approach(choice)
	check(choice=={"arena_approach":"protect"},"owner can choose protection")
	lobby.set_mode("five_v_five")
	var roster := []
	for i in 6:
		roster.append({"id":10+i, "owner_id":7,"primary_role":"SUPPORT","available_for_gameplay":true})
	lobby.show_heroes(roster)
	for i in 6:
		lobby.hero_list.multi_selected.emit(i, true)
	check(lobby.selected_roster()==[10,11,12,13,14], "five valid selections capped at five")
	lobby.hero_list.multi_selected.emit(3, false)
	check(lobby.selected_roster()==[10,11,12,14],"withdraw one selection")
	lobby.configure_approach({"ok":true,"enabled":false})
	choice.clear()
	lobby.attach_approach(choice)
	check(choice.is_empty(),"old service receives no new fields")
	lobby.waiting = true
	lobby._queue_id = 0
	lobby._update_buttons()
	check(lobby.cancel_button.disabled, "unidentified queue is never cancelled")
	var first := {"event_type":"ATTACK_START","tick":8,"actor_combatant_id":"a-1","payload":{"arena_tactic":{"version":"arena_tactics_v1","reason":"press"}}}
	var stale := first.duplicate(true)
	stale.payload.arena_tactic.version="unknown"
	check(Moments.collect({"events":[stale]}).is_empty(),"old and unrecognized records hide explanations")
	var notes := Moments.collect({"events":{"events":[first,first]}})
	check(notes.size()==1 and int(notes[0].tick)==8,"committed action summary uses exact tick once")
	for lang in ["uk","pl","en"]:
		Words.locale=lang
		check(not Moments.describe(notes).contains("arena_moment_"),"localized battle notes "+lang)
	Words.begin_view(7,"first",notes)
	Words.request_result(7,"foreign")
	check(Words.take_result().is_empty(),"foreign battle cannot trigger result restoration")
	Words.begin_view(7,"first",notes)
	Words.request_result(7,"first")
	check(Words.take_result().get("room_id")==7 and Words.take_result().is_empty(),"viewer return is one use only")
	Words.begin_view(7,"first",notes)
	Words.request_result(7,"first")
	AppState.clear_tokens()
	check(Words.take_result().is_empty(),"a new session cannot consume an old result")
	arena.queue_free()
	await get_tree().process_frame
	print("[ArenaJourney] checks=%d failures=%d" % [checks,failures])
	get_tree().quit(1 if failures else 0)
