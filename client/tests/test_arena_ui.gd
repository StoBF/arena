extends Node
const Text := preload("res://scripts/arena/ArenaText.gd")
const ResultWords := preload("res://scripts/ui/experience/ExperienceText.gd")
var checks := 0
var failures := 0

class PlanningProbe extends "res://scripts/arena/ArenaPlanningPanel.gd":
	var response: Dictionary = {}
	var requests: Array = []
	var submitted: Dictionary = {}
	var delay := false
	var post_response: Dictionary = {}
	var delay_planning := false
	var planning_reads := 0
	signal reply(value: Dictionary)
	signal planning_reply(value: Dictionary)
	func _get_json(path: String) -> Dictionary:
		requests.append(path)
		if path.ends_with("order-options"):
			return {"ok": true, "hero_id": hero_id, "stance_options": ["attack", "defense"], "primary_actions": [{"id": "basic_attack"}, {"id": "guard"}], "target_presets": {"rules": [{"id": "nearest_enemy"}], "enemy_hero_ids": [99], "ally_hero_ids": [10, 11]}, "reactive_presets": [{"id": "hp_below:30=rest"}], "order_version": "none"}
		planning_reads += 1
		if delay_planning:
			delay_planning = false
			return await planning_reply
		return response.duplicate(true)
	func _post_json(_path: String, body: Dictionary) -> Dictionary:
		submitted = body.duplicate(true)
		if delay:
			return await reply
		if not post_response.is_empty():
			return post_response.duplicate(true)
		var result := body.duplicate(true)
		result.erase("expected_order_version")
		result.erase("expected_plan_version")
		result["ok"] = true
		result["order_version"] = "server-ack"
		response.orders = [result]
		return result

class LobbyProbe extends "res://scripts/arena/ArenaLobbyPanel.gd":
	var submits := 0
	var reads := 0
	var last_submit: Dictionary = {}
	var last_cancel: Dictionary = {}
	var delay := false
	var queued := true
	signal reply(value: Dictionary)
	func _get_json(path: String) -> Dictionary:
		reads += 1
		if path.ends_with("pending-for-me"):
			return {"ok": false, "_status_code": 404}
		return {"ok": true, "items": [{"id": 58, "hero_id": 10, "player_id": 7}] if queued else []}
	func _post_json(path: String, _body: Dictionary) -> Dictionary:
		submits += 1
		last_submit = _body.duplicate()
		if delay:
			return await reply
		if path.ends_with("cancel"):
			last_cancel = _body.duplicate()
			queued = false
		return {"ok": true}

class ReceiptProbe extends LobbyProbe:
	var receipt := {"ok":true,"state":"PENDING","hero_id":null,"queue_id":null}
	var assigned := {"ok":true,"id":82,"mode":"one_v_one","team_a_ids":[7.0],"team_b_ids":[8.0],"team_a_hero_ids":[],"status":"completed"}
	var observed_keys: Array[String] = []
	var entered := 0
	var offered := 0
	func _get_json(path: String) -> Dictionary:
		if path.begins_with("/battle/queue/operation/"):
			observed_keys.append(path.get_file())
			return receipt.duplicate()
		if path == "/battle/room/82":
			return assigned
		return {"ok":false,"_status_code":404}
	func _post_json(_path: String, data: Dictionary) -> Dictionary:
		submits += 1
		last_submit = data.duplicate()
		return {"ok":false,"_status_code":0}
	func track() -> void:
		room_found.connect(func(room: Dictionary) -> void: entered = int(room.id))
		resume_available.connect(func(room: Dictionary) -> void: offered = int(room.id))

class RecoveryArena extends "res://tests/arena_ui_scene_probe.gd":
	var snapshots := []
	var read_count := 0
	var resumed_room := 0
	var defer_response := false
	signal answer
	func _read_participations() -> Dictionary:
		read_count += 1
		if defer_response:
			await answer
		return {"ok":true,"items":snapshots}
	func _enter_matched_room(room: Dictionary) -> void:
		resumed_room = int(room.id)

class StartupArenaProbe extends "res://scenes/arena/ArenaScene.gd":
	## Keep production _ready and controls; delay only the profile transport.
	signal profile_reply
	var profile_waiting := false
	var restore_calls := 0
	var switched_channels: Array[String] = []
	func _refresh_user_and_money() -> void:
		profile_waiting = true
		await profile_reply
		profile_waiting = false
	func _setup_player_flow() -> void:
		super()
		_room_list_panel.remove_child(_lobby)
		_lobby.free()
		_lobby = LobbyProbe.new()
		_lobby.queued = false
		_room_list_panel.add_child(_lobby)
		_room_list_panel.move_child(_lobby, 1)
		_lobby.room_found.connect(_enter_matched_room)
		_lobby.feedback.connect(_show_arena_feedback)
	func _setup_chat(_manager: Node) -> void:
		pass
	func _switch_chat_channel(channel: String) -> void:
		_current_chat_channel = channel
		switched_channels.append(channel)
	func _restore_arena_room() -> void:
		restore_calls += 1
	func _load_room_list() -> void:
		pass
	func _refresh_room_data() -> void:
		pass
	func _connect_room_ws(_room_id: int) -> void:
		pass

func check(value: bool, label: String) -> void:
	checks += 1
	if not value:
		failures += 1
		push_error(label)

func _ready() -> void:
	call_deferred("run")

func _startup_arena() -> StartupArenaProbe:
	var arena: Node = load("res://scenes/arena/ArenaScene.tscn").instantiate()
	arena.set_script(StartupArenaProbe)
	add_child(arena)
	return arena as StartupArenaProbe

func _test_deferred_startup(own: Dictionary) -> void:
	HeroManager._heroes = [own]
	# An existing hero fetch remains in flight; the test does not contact a server.
	HeroManager._loading = true
	var arena := _startup_arena()
	check(arena.profile_waiting and arena.get_node("%OneVsOneBtn").is_visible_in_tree(), "real packed Arena exposes mode selection while profile response is pending")
	arena.get_node("%OneVsOneBtn").pressed.emit()
	var selector: ItemList = arena.find_child("QueueHeroList", true, false)
	check(selector.is_visible_in_tree() and selector.item_count == 1, "real OneVsOne control opens populated hero selector during profile wait")
	arena.profile_reply.emit()
	await get_tree().process_frame
	check(arena._room_list_panel.is_visible_in_tree() and selector.is_visible_in_tree(), "late startup profile preserves player's visible room list and hero selector")
	check(arena.restore_calls == 1, "startup still attempts remembered room restoration when no room has been selected")
	arena.queue_free()
	await get_tree().process_frame

	arena = _startup_arena()
	arena.get_node("%OneVsOneBtn").pressed.emit()
	arena._lobby.room_found.emit({"room": {"id": 31, "status": "waiting", "mode": "one_v_one", "team_a": [7], "team_b": [8]}})
	check(arena._selected_room_id == 31 and arena._room_view_panel.is_visible_in_tree(), "actual matchmaking room response enters room while profile is pending")
	# The persistent global chat keeps the player's channel across navigation;
	# explicitly choose Room before testing that a late profile preserves it.
	arena._switch_chat_channel("room")
	arena.profile_reply.emit()
	await get_tree().process_frame
	check(arena._selected_room_id == 31 and arena._room_view_panel.is_visible_in_tree() and arena._current_chat_channel == "room", "late startup profile preserves newly selected room and its chat")
	check(arena.restore_calls == 0 and not arena.switched_channels.has("general"), "late startup does not restore old room or switch general chat over selected room")
	arena.queue_free()
	await get_tree().process_frame
	Text.remember_room(7, 0)

	arena = _startup_arena()
	AppState.set_user({"id": 8})
	HeroManager._loading = true
	arena.profile_reply.emit()
	await get_tree().process_frame
	check(arena.restore_calls == 0 and arena.switched_channels.is_empty(), "old startup profile cannot run room or chat initialization for a different session")
	arena.queue_free()
	await get_tree().process_frame
	AppState.set_user({"id": 7})
	HeroManager._heroes = [own]
	HeroManager._loading = true
	arena = _startup_arena()
	remove_child(arena)
	arena.profile_reply.emit()
	check(arena.restore_calls == 0 and arena.switched_channels.is_empty(), "startup profile resolving after scene removal cannot initialize room or chat")
	arena.free()
	HeroManager._loading = false

func _test_save_read_race(own: Dictionary, other: Dictionary) -> void:
	var panel := PlanningProbe.new()
	add_child(panel)
	panel.response = {"ok": true, "room": {"id": 3, "status": "planning"}, "flags": {"orders_editable": true}, "timer": {}, "readiness": {"viewer_ready": false}, "governance": {"plan_version_active": 4}, "allied_heroes": [own], "enemy_heroes": [other], "orders": [{"hero_id": 10, "stance": "attack", "order_version": "before-save"}], "ally_directive": {}}
	await panel.refresh(3)
	panel.stance.select(1)
	panel.stance.item_selected.emit(1)
	var older_snapshot := panel.response.duplicate(true)
	var reads_before := panel.planning_reads
	panel.delay_planning = true
	panel.refresh(3)
	panel.post_response = {"ok": true, "hero_id": 10, "stance": "defense", "primary_action": "basic_attack", "primary_target": null, "fallback_rule": null, "reactive_trigger": null, "order_version": "race-save-ack", "plan_version": 5}
	panel.save_button.pressed.emit()
	check(not panel.dirty and not panel.saving and panel.last_saved_order.order_version == "race-save-ack", "save acknowledgement completes while an older planning GET is pending")
	check(panel._authoritative_order().get("order_version") == "race-save-ack" and panel._order_version == "race-save-ack" and panel._plan_version == 5, "POST acknowledgement immediately updates canonical order and edit preconditions")
	panel.response.orders = [panel.post_response.duplicate(true)]
	panel.response.governance.plan_version_active = 5
	panel.planning_reply.emit(older_snapshot)
	await get_tree().process_frame
	check(panel.planning_reads == reads_before + 2, "planning GET older than successful save is discarded and followed by a fresh GET")
	check(panel._authoritative_order().get("order_version") == "race-save-ack" and panel.last_saved_order.order_version == "race-save-ack" and panel.stance.get_item_metadata(panel.stance.selected) == "defense", "late pre-save GET cannot replace acknowledged order or visible fields")
	panel.stance.select(0)
	panel.stance.item_selected.emit(0)
	panel.post_response = {"ok": false, "_status_code": 409, "detail": {"code": "TACTICAL_ORDER_STALE"}}
	panel.save_button.pressed.emit()
	await get_tree().process_frame
	check(panel.submitted.expected_order_version == "race-save-ack" and panel.submitted.expected_plan_version == 5, "next save uses versions acknowledged after the read/save race")
	check(panel.dirty and panel.last_saved_order.order_version == "race-save-ack", "stale next save preserves draft and prior successful acknowledgement")
	panel.delay_planning = true
	panel.refresh(3)
	panel.reset()
	AppState.set_user({"id": 8})
	panel.planning_reply.emit(older_snapshot)
	await get_tree().process_frame
	check(panel.room_id == 0 and panel.last_saved_order.is_empty() and panel.planning.is_empty(), "late planning GET cannot cross session/reset boundary")
	AppState.set_user({"id": 7})
	panel.queue_free()
	await get_tree().process_frame

func _test_final_checkpoint_values() -> void:
	var formatter: Control = preload("res://scenes/arena/ArenaScene.gd").new()
	# Exact relevant fields recorded in Room4's final persisted checkpoint.
	# Its initial participants separately have max HP267/153; these final rows
	# do not provide max HP, so neither current HP nor health_base is a maximum.
	var checkpoint := {"metadata": {"checkpoint_kind": "final"}, "combatant_states": [{"combatant_id": "a-0-hero-18", "team_id": "a", "hero_id": 18, "hp": 222, "state": "active"}, {"combatant_id": "b-0-hero-19", "team_id": "b", "hero_id": 19, "hp": 0, "state": "dead"}]}
	var original := JSON.stringify(checkpoint)
	for code: String in Text.LOCALES:
		Text.locale = code
		var lines: Array[String] = formatter._final_state_lines_from_checkpoints([checkpoint])
		check(lines.size() == 2 and lines[0].contains("222/—") and lines[1].contains("0/—"), "actual Room4 rows never fabricate missing maximum HP in " + code)
		check(lines[0].ends_with(ResultWords.text("result_alive")) and lines[1].ends_with(ResultWords.text("result_defeated")), "final checkpoint status captions follow " + code)
		var supplied: Dictionary = checkpoint.duplicate(true)
		supplied.combatant_states[0]["max_hp"] = 267
		supplied.combatant_states[1]["max_hp"] = 153
		lines = formatter._final_state_lines_from_checkpoints([supplied])
		check(lines[0].contains("222/267") and lines[1].contains("0/153"), "explicit positive canonical maxima are displayed in " + code)
		for invalid: Variant in [null, 0, -1]:
			supplied.combatant_states[0]["max_hp"] = invalid
			supplied.combatant_states[1]["max_hp"] = invalid
			lines = formatter._final_state_lines_from_checkpoints([supplied])
			check(lines[0].contains("222/—") and lines[1].contains("0/—"), "invalid or absent maximum stays unknown %s %s" % [code, str(invalid)])
		var primary_health: Dictionary = checkpoint.duplicate(true)
		primary_health.combatant_states[0]["health_base"] = 173
		lines = formatter._final_state_lines_from_checkpoints([primary_health])
		check(lines[0].contains("222/—"), "primary health is not substituted for canonical max HP in " + code)
		check(JSON.stringify(checkpoint) == original, "result formatting preserves authoritative checkpoint input in " + code)
	formatter.free()
	Text.locale = "en"

func _test_uncertain_queue(own: Dictionary) -> void:
	var lobby := ReceiptProbe.new()
	add_child(lobby)
	lobby.track()
	lobby.configure_approach({"ok":true,"queue_operation_supported":true})
	lobby.show_heroes([own])
	lobby.hero_list.item_selected.emit(0)
	await lobby._find_battle()
	var key := str(lobby.last_submit.operation_key)
	check(lobby.waiting and not key.is_empty() and Text.pending_search().get("key") == key, "POST timeout retains exact search without inferring rejection")
	await lobby._find_battle()
	check(lobby.submits==1 and lobby.observed_keys==[key],"no POST duplicate after uncertain delivery")
	lobby.receipt = {"ok":true,"state":"WAITING","hero_id":10,"queue_id":35}
	await lobby.reconcile()
	check(lobby.waiting and lobby._queue_id==35 and not lobby.cancel_button.disabled, "real ticket makes cancellation available")
	lobby.receipt = {"ok":true,"state":"ASSIGNED","hero_id":11,"queue_id":35,"room_id":82}
	await lobby.reconcile()
	check(lobby.entered==0 and lobby.waiting,"foreign hero cannot hijack ticket")
	lobby.receipt.hero_id = 10
	await lobby.reconcile()
	check(lobby.entered==82 and lobby.submits==1 and lobby.observed_keys==[key,key,key,key],"exact operation recovers completed room with released hero IDs without a new POST")
	check(Text.pending_search().is_empty() and Text.remembered_room(7)==82,"room replaces request identity")
	lobby.queue_free()
	Text.remember_search(key,10)
	var fresh := ReceiptProbe.new()
	add_child(fresh)
	fresh.hide()
	fresh.track()
	fresh.receipt = {"ok":true,"state":"ASSIGNED","hero_id":10,"queue_id":35,"room_id":82}
	await fresh.recover_navigation()
	check(fresh.offered==82 and fresh.entered==0 and fresh.submits==0,"navigation away offers resume instead of automatic replay")
	Text.remember_search(key,10)
	AppState.set_user({"id":8})
	check(Text.pending_search().is_empty(),"operation key is account scoped")
	AppState.set_user({"id":7})
	fresh.receipt = {"ok":true,"state":"CANCELLED","hero_id":10,"queue_id":35}
	await fresh.recover_navigation()
	check(not fresh.waiting and Text.pending_search().is_empty(),"durable cancellation clears only this ticket")
	fresh.queue_free()
	Text.remember_room(7,0)

func _test_uncertain_admission() -> void:
	var arena = load("res://scenes/arena/ArenaScene.tscn").instantiate()
	arena.set_script(RecoveryArena)
	add_child(arena)
	arena._mode = "five_v_five"
	arena._current_state = arena.ArenaState.ROOM_LIST
	arena._lobby.set_mode("five_v_five")
	var rows: Array = []
	for i in range(19,24):
		rows.append({"id":i,"owner_id":7,"available_for_gameplay":true})
	arena._lobby.show_heroes(rows)
	for idx in 5:
		arena._lobby.hero_list.multi_selected.emit(idx,true)
	var intent := {"room_id":0,"user_id":7,"mode":"five_v_five","hero_ids":[19,20,21,22,23]}
	var room := {"id":6.0,"status":"planning","mode":"five_v_five","team_a_ids":[7.0],"team_b_ids":[8.0],
			"team_a_hero_ids":[19.0,20.0,21.0,22.0,23.0],"team_a_heroes":rows}
	check(arena._delivery_uncertain({"ok":false,"_status_code":0}),"POST timeout is uncertain, not rejected")
	check(not arena._delivery_uncertain({"ok":false,"_status_code":409}),"explicit denial cannot trigger reconciliation navigation")
	arena.snapshots = [room]
	await arena._uncertain_room(0,intent)
	check(arena.resumed_room == 6 and arena.read_count == 1, "late create receipt returns exact committed roster via one GET")
	var ambiguous := room.duplicate(true)
	ambiguous.id = 7
	var invalid := room.duplicate(true)
	invalid.team_a_heroes[0].owner_id = 8
	check(arena._admission_candidates(intent,[invalid]).match.is_empty(),"foreign ownership cannot establish admission")
	check(arena._admission_candidates(intent,[room,ambiguous]).match.is_empty(),"two candidates cannot be guessed")
	arena.resumed_room = 0
	arena.snapshots = [room,ambiguous]
	await arena._uncertain_room(0,intent)
	check(arena.resumed_room==0 and arena._resume_button.visible,"ambiguous assignment only offers explicit resume")
	var empty := room.duplicate(true)
	empty.team_a_heroes = []
	empty.team_a_hero_ids = []
	var draft := intent.duplicate(true)
	draft.hero_ids = []
	check(arena._admission_candidates(draft,[empty]).match.is_empty(),"empty draft never opens automatically")
	var join := {"room_id":6,"user_id":7,"mode":"five_v_five","hero_ids":intent.hero_ids}
	var other := {"id":6,"status":"planning","mode":"five_v_five","team_a_ids":[8],"team_b_ids":[7],
			"team_b_hero_ids":intent.hero_ids,"team_b_heroes":rows}
	check(arena._admission_candidates(join,[room]).match.is_empty(),"join needs the right side")
	check(arena._admission_candidates(join,[other]).match.id==6,"join matches exact room and team B")
	other.id = 9
	check(arena._admission_candidates(join,[other]).match.is_empty(),"join ignores another room with same roster")
	arena.snapshots = [room]
	arena.defer_response = true
	arena._uncertain_room(0,intent)
	arena._reset_room_flow_state(false)
	arena.answer.emit()
	check(arena.resumed_room==0,"late participation cannot hijack a different view")
	arena.queue_free()
	await get_tree().process_frame

class LayoutShell extends Control:
	func attach_page_context(context: Control) -> void:
		add_child(context)
	func detach_page_context(context: Control) -> void:
		context.queue_free()

func _test_preparation_fit() -> void:
	var previous_shell := UIManager.application_shell
	var shell := LayoutShell.new()
	add_child(shell)
	UIManager.application_shell = shell
	var page := Control.new()
	page.position = Vector2(0,120)
	page.size = Vector2(982,648)
	shell.add_child(page)
	var arena = load("res://scenes/arena/ArenaScene.tscn").instantiate()
	arena.set_script(load("res://tests/arena_ui_scene_probe.gd"))
	page.add_child(arena)
	arena._setup_broadcast_identity()
	arena.get_node("MainLayout/TopBar").hide()
	arena._locale_picker.hide()
	var room := {"id":62,"status":"planning","mode":"five_v_five","state_version":2,
			"team_a_ids":[7.0],"team_b_ids":[8.0],"team_a_hero_ids":[],"team_b_hero_ids":[],
			"team_a_heroes":[],"team_b_heroes":[],"arena_approaches":{"21":"pressure"}}
	for side in ["a","b"]:
		for i in 5:
			var hero_id := i + (21 if side == "a" else 31)
			room["team_"+side+"_hero_ids"].append(hero_id)
			room["team_"+side+"_heroes"].append({"id":hero_id, "name":"Long player name "+str(hero_id),
					"owner_id":7 if side=="a" else 8,"owner_epoch":1,
					"available_for_gameplay":true,"primary_role":"SUPPORT","stats":{"health":90,"defense":14}})
	arena._apply_arena_roster({"ok":true,"roster":room.team_a_heroes})
	arena._mode = "five_v_five"
	arena._apply_room_snapshot(room,"geometry")
	arena._set_state(arena.ArenaState.ROOM_VIEW)
	arena._show_arena_feedback("arena_opponent_found")
	for size in [Vector2(982,648),Vector2(1536,960)]:
		page.size = size
		for expanded in [false,true]:
			arena._tactics_toggle.button_pressed = expanded
			for i in 6:
				await get_tree().process_frame
			var page_rect := page.get_global_rect()
			var feedback: Rect2 = arena._arena_feedback.get_global_rect()
			var heading: Rect2 = arena._room_status_label.get_global_rect()
			var ready: Rect2 = arena._ready_btn.get_global_rect()
			var close: Rect2 = arena.find_child("CloseRoomView", true, false).get_global_rect()
			var tactics: ScrollContainer = arena._planning.get_parent()
			print("GEOMETRY page=",page_rect," expanded=",expanded," feedback=",feedback," heading=",heading," ready=",ready," close=",close," orders=",tactics.get_global_rect())
			check(page_rect.encloses(feedback) and page_rect.encloses(heading), "prep feedback and heading stay below command deck")
			check(page_rect.encloses(ready) and page_rect.encloses(close), "prep Ready and close fit without scrolling")
			if expanded:
				check(tactics.visible and tactics.size.y >= 180 and tactics.get_global_rect().end.y <= ready.position.y, "orders get own usable scroll area")
			else:
				check(arena._preparation_board.is_visible_in_tree(),"prep board returns on collapse")
	var limited := {"room":{"id":62,"status":"planning","state_version":2},"viewer_team":"a",
			"allied_heroes":room.team_a_heroes,"enemy_heroes":[]}
	for hero in room.team_b_heroes:
		limited.enemy_heroes.append({"id":hero.id,"name":hero.name,"current_hp":79})
	var merged: Dictionary = arena._canonical_room_snapshot(limited)
	check(merged.team_b_heroes[0].get("owner_id")==8 and merged.team_b_heroes[0].get("stats",{}).get("health")==90 and merged.team_b_heroes[0].get("current_hp")==79,"limited planning preview preserves authorized details for same roster")
	limited.enemy_heroes = [{"id":83,"name":"Other"}]
	merged = arena._canonical_room_snapshot(limited)
	check(merged.team_b_hero_ids == [83] and not merged.team_b_heroes[0].has("stats"),"new roster cannot inherit old details")
	merged = arena._canonical_room_snapshot({"id":62,"team_b_hero_ids":[]})
	check(merged.team_b_heroes.is_empty() and merged.team_b_hero_ids.is_empty(),"explicit empty roster clears previews")
	merged = arena._canonical_room_snapshot({"id":63,"team_b_hero_ids":[31]})
	check(merged.get("team_b_heroes",[]).is_empty(),"other room cannot inherit previews")
	arena._current_room.status = "completed"
	arena._playback_requested = true
	arena._set_state(arena.ArenaState.MATCH_IN_PROGRESS)
	check(not arena._arena_feedback.visible and arena._progress_bar.indeterminate and not arena._progress_bar.show_percentage and arena._match_status.text == Text.text("arena_fetch_playback"),"completed room restores without stale banner, guessed percentage or hardcoded English")
	arena._current_room.status = "simulating"
	arena._execution_status.accept({"contract":"execution_status_v1","state":"RUNNING","room_id":62,
			"job_id":"test","battle_uuid":"test","status_version":2,"terminal":false,"result_available":false,
			"replay_available":false,"winner_team":null,"error_code":null},62)
	arena._lobby.set_mode("five_v_five")
	for i in 5:
		arena._lobby.hero_list.multi_selected.emit(i,true)
	check(arena._lobby.chosen_team.size()==5,"five heroes selected before leaving the simulation")
	arena._close_room_view()
	check(arena._lobby.chosen_team.is_empty() and arena._create_room_btn.disabled and arena._join_room_btn.disabled,"server-locked heroes cannot be reused on return to the room list")
	arena._apply_arena_roster({"ok":true,"roster":room.team_a_heroes})
	check(not arena._create_room_btn.disabled and not arena._join_room_btn.disabled,"fresh server availability unlocks admission after the fight")
	arena.queue_free()
	await get_tree().process_frame
	UIManager.application_shell = previous_shell
	shell.queue_free()
	await get_tree().process_frame

func run() -> void:
	AppState.set_user({"id": 7})
	_test_final_checkpoint_values()
	var own := {"id": 10, "owner_id": 7, "name": "Long hero name / Дуже довге ім’я героя / Bardzo długie imię bohatera", "available_for_gameplay": true}
	var other := {"id": 99, "owner_id": 8, "name": "Enemy", "available_for_gameplay": true}
	HeroManager._heroes = [own, other]
	await _test_uncertain_queue(own)
	await _test_uncertain_admission()
	await _test_preparation_fit()
	var lobby := LobbyProbe.new()
	add_child(lobby)
	lobby.show_heroes([own, other, {"id": 11, "owner_id": 7, "name": "Unavailable", "available_for_gameplay": false}])
	lobby._poll_ticket()
	check(lobby.reads == 0, "idle lobby does not poll pending and queue every two seconds")
	check(lobby.hero_list.item_count == 2, "foreign hero excluded")
	check(lobby.hero_list.is_item_disabled(1), "unavailable hero disabled")
	lobby.hero_list.select(0)
	lobby.hero_list.item_selected.emit(0)
	check(lobby.selected_hero_id == 10, "actual item-selected sets own ID")
	lobby.delay = true
	lobby.find_button.pressed.emit()
	lobby.find_button.pressed.emit()
	check(lobby.submits == 1 and lobby.find_button.disabled, "duplicate submission guarded during await")
	lobby.reply.emit({"ok": true})
	await get_tree().process_frame
	check(lobby.waiting and lobby.find_button.disabled, "accepted queue waits without resubmit")
	# A real roster HTTP reply may arrive while the queue controls are locked.
	lobby.show_heroes([own, other, {"id": 11, "owner_id": 7, "name": "Unavailable", "available_for_gameplay": false}])
	check(lobby.selected_hero_id == 10, "roster refresh while queued preserves eligible selected hero identity")
	check(lobby.hero_list.is_item_disabled(0) and lobby.find_button.disabled, "queued roster stays locked during refresh")
	lobby.delay = false
	lobby.cancel_button.pressed.emit()
	await get_tree().process_frame
	check(not lobby.waiting and lobby.cancel_button.disabled and lobby.submits == 2, "actual Cancel control reconciles authoritative queue response")
	check(lobby.last_cancel == {"queue_id":58}, "cancellation is bound to the exact server search, not just the hero")
	check(lobby.selected_hero_id == 10 and not lobby.find_button.disabled and not lobby.hero_list.is_item_disabled(0), "cancel restores eligible selection and enabled matchmaking controls after queued roster refresh")
	var unavailable_own: Dictionary = own.duplicate(true)
	unavailable_own["available_for_gameplay"] = false
	lobby.show_heroes([unavailable_own, other])
	check(lobby.selected_hero_id == 0 and lobby.hero_list.is_item_disabled(0) and lobby.find_button.disabled, "authoritative loss of hero eligibility clears retained selection")
	lobby.show_heroes([own, other])
	lobby.hero_list.select(0)
	lobby.hero_list.item_selected.emit(0)
	lobby.queued = true
	await lobby.reconcile()
	check(lobby.waiting, "reconnect discovers own existing queue without local waiting state")
	lobby.set_mode("five_v_five")
	check(lobby.find_button.disabled, "no invented five hero matchmaking")
	lobby.queue_free()
	var panel := PlanningProbe.new()
	add_child(panel)
	panel.response = {"ok": true, "room": {"id": 3, "status": "planning"}, "flags": {"orders_editable": true}, "timer": {"planning_ends_at": "2030-01-01T00:00:00", "planning_seconds_remaining": 60}, "readiness": {"viewer_ready": false}, "governance": {"plan_version_active": 4}, "allied_heroes": [own, {"id": 11, "owner_id": 7, "name": "Second hero"}, other], "enemy_heroes": [other], "orders": [], "ally_directive": {}}
	await panel.refresh(3)
	check(panel.hero_list.item_count == 2, "planning only owned heroes editable")
	check(panel.hero_id == 10 and not panel.options.is_empty(), "server options loaded for actual hero")
	check(panel.timer_label.text.contains("01:00"), "server relative timer interpolated")
	panel.stance.select(1)
	panel.stance.item_selected.emit(1)
	check(panel.dirty and not panel.save_button.disabled, "real stance change enables save")
	panel.apply_planning(panel.response)
	check(panel.stance.get_item_metadata(panel.stance.selected) == "defense" and panel.dirty, "background GET preserves draft")
	panel.hero_list.item_selected.emit(1)
	check(panel.hero_id == 10, "unsaved hero switch cannot discard draft")
	panel.save_button.pressed.emit()
	await get_tree().process_frame
	check(panel.submitted.stance == "defense" and panel.submitted.hero_id == 10, "actual Save control sends selected values")
	check(panel.submitted.expected_order_version == "none" and panel.submitted.expected_plan_version == 4, "optimistic preconditions bind acknowledged snapshot")
	check(panel.last_saved_order.order_version == "server-ack" and not panel.dirty, "save confirmed by authoritative response")
	panel.stance.select(0)
	panel.stance.item_selected.emit(0)
	panel.post_response = {"ok": false, "_status_code": 409, "detail": {"code": "TACTICAL_ORDER_STALE"}}
	panel.save_button.pressed.emit()
	await get_tree().process_frame
	check(panel.dirty and not panel.saving and panel.stance.get_item_metadata(panel.stance.selected) == "attack", "stale response preserves unsaved draft")
	check(panel.last_saved_order.stance == "defense", "stale rejection cannot overwrite last successful acknowledgement")
	panel.apply_planning(panel.response)
	check(panel.dirty and panel.stance.get_item_metadata(panel.stance.selected) == "attack", "background refresh after stale rejection still preserves draft")
	panel.reload_button.pressed.emit()
	await get_tree().process_frame
	check(not panel.dirty and panel.stance.get_item_metadata(panel.stance.selected) == "defense", "explicit Reload adopts acknowledged order")
	panel.post_response = {}
	panel.hero_list.select(1)
	panel.hero_list.item_selected.emit(1)
	await get_tree().process_frame
	check(panel.hero_id == 11, "second hero independently selectable")
	panel.response.readiness.viewer_ready = true
	panel.apply_planning(panel.response)
	check(panel.frozen and panel.stance.disabled and panel.save_button.disabled, "Ready freezes controls")
	for code in Text.LOCALES:
		Text.locale = code
		panel.refresh_text()
		check(panel.save_button.text != "arena_save_order", "locale " + code + " resolved")
		check(not Text.text("arena_execution_cancelled").is_empty(), "locale technical state " + code)
	Text.locale = "en"
	panel.reset()
	check(panel.room_id == 0 and panel.last_saved_order.is_empty(), "reset clears actor/battle ack")
	panel.response.readiness.viewer_ready = false
	await panel.refresh(3)
	panel.stance.select(0)
	panel.stance.item_selected.emit(0)
	panel.delay = true
	panel.save_button.pressed.emit()
	panel.reset()
	AppState.set_user({"id": 8})
	panel.reply.emit({"ok": true, "hero_id": 10, "stance": "attack", "order_version": "late-foreign-session"})
	await get_tree().process_frame
	check(panel.last_saved_order.is_empty() and panel.room_id == 0, "late save acknowledgement cannot cross session/reset boundary")
	AppState.set_user({"id": 7})
	panel.queue_free()
	await _test_save_read_race(own, other)
	await _test_deferred_startup(own)
	var scene := load("res://scenes/arena/ArenaScene.tscn")
	check(scene != null, "production Arena scene loads")
	var arena: Node = scene.instantiate()
	arena.set_script(load("res://tests/arena_ui_scene_probe.gd"))
	add_child(arena)
	await get_tree().process_frame
	var sparse := {"id": 77, "owner_epoch": 3, "owner_id": 7, "available_for_gameplay": true, "name":"Solo"}
	var prior_cache: Array = HeroManager.get_heroes().duplicate(true)
	check(arena._apply_arena_roster({"ok":true,"roster":[sparse,other]}), "accept signed-in fast roster without waiting for full inventory")
	arena._lobby.hero_list.item_selected.emit(0)
	check(arena._lobby.hero_list.item_count == 1 and arena._room_admission().expected_owner_epochs == {"77":3}, "fast roster validates owner and binds real owner epoch")
	arena._on_heroes_loaded([own])
	check(arena._lobby.owned_hero(77).get("id") == 77 and HeroManager.get_heroes()==prior_cache,"late general list cannot replace the dedicated roster or pollute full cache")
	check(arena._apply_arena_roster({"ok":true,"roster":[]}) and arena._find_hero(77).is_empty() and arena._lobby.hero_list.item_count == 0, "empty server roster invalidates selection")
	var compact_queue := LobbyProbe.new()
	add_child(compact_queue)
	compact_queue.show_heroes([sparse])
	compact_queue.hero_list.item_selected.emit(0)
	await compact_queue._find_battle()
	check(compact_queue.last_submit.get("hero_id") == 77 and compact_queue.last_submit.get("expected_owner_epoch") == 3, "authenticated queue accepts fast hero not in full cache")
	compact_queue.queue_free()
	arena._selected_room_id = 12
	arena._current_room = {"id":12,"team_a_ids":[7],"team_a_hero_ids":[77]}
	sparse.merge({"activity":"room","activity_room_id":12,"available_for_gameplay":false},true)
	check(arena._hero_is_available_for_selection(sparse),"same locked lineup may grant readiness")
	var board = arena._preparation_board
	board._viewer = 7
	board._profile_mode = "five_v_five"
	board._room = {"team_a_ids":[7.0],"team_b_ids":[8.0],"status":"planning","ready_a":[]}
	check(board._can_edit("a") and not board._can_edit("b"),"JSON participant IDs authorize only the actual owner")
	board._room.ready_a = [7.0]
	check(not board._can_edit("a"),"JSON Ready actor locks the deployment")
	sparse.activity_room_id = 11
	check(not arena._hero_is_available_for_selection(sparse),"other room activity remains blocked")
	arena._reset_room_flow_state(false)
	check(arena.find_child("FindBattleBtn", true, false) != null, "real scene has matchmaking control")
	check(arena.find_child("SaveOrderBtn", true, false) != null, "real scene has order save control")
	check(arena.find_child("QueueCancelBtn", true, false) != null, "real scene has supported cancellation control")
	check(arena.get_node("%RaidBossBtn").disabled, "production Raid remains disabled")
	check(arena._lobby.mode == "one_v_one", "actual default supported mode")
	check(arena.find_child("ArenaLanguage", true, false).item_count == 3, "three actual locale choices")
	var language: OptionButton = arena.find_child("ArenaLanguage", true, false)
	for index in range(3):
		check(language.get_item_metadata(index) == Text.LOCALES[index], "actual locale choice binds " + Text.LOCALES[index])
	var nav_names := ["SettingsBtn", "AuctionBtn", "GenerateBtn", "ArenaBtn", "HeroBtn", "WarehouseBtn", "LogoutBtn", "ExitBtn", "BackToModeBtn"]
	var nav_labels := {"en": ["Settings", "Auction", "Generate", "Arena", "Heroes", "Inventory", "Log out", "Player hub", "Back"], "uk": ["Налаштування", "Аукціон", "Створити", "Арена", "Герої", "Склад", "Вийти", "Кабінет", "Назад"], "pl": ["Ustawienia", "Aukcja", "Generuj", "Arena", "Bohaterowie", "Ekwipunek", "Wyloguj", "Panel gracza", "Wstecz"]}
	var initial_viewport := get_window().size
	get_window().size = Vector2i(1024, 768)
	for index in range(language.item_count):
		language.select(index)
		language.item_selected.emit(index)
		await get_tree().process_frame
		await get_tree().process_frame
		var code := str(language.get_item_metadata(index))
		for button_index in range(nav_names.size()):
			var button: Button = arena.get_node("%" + nav_names[button_index])
			check(button.text == nav_labels[code][button_index], "real Arena readable " + code + " " + nav_names[button_index])
		var topbar: Control = arena.get_node("MainLayout/TopBar")
		check(topbar.get_global_rect().position.x >= 0 and topbar.get_global_rect().end.x <= 1024, "real Arena " + code + " top bar fits 1024 viewport")
		var controls_fit := true
		var previous_end := topbar.global_position.x
		for node in topbar.get_node("TopBarContent").get_children():
			var control := node as Control
			controls_fit = controls_fit and control.global_position.x >= previous_end and control.get_global_rect().end.x <= topbar.get_global_rect().end.x and control.size.x >= control.get_combined_minimum_size().x
			previous_end = control.get_global_rect().end.x
		check(controls_fit, "real Arena " + code + " top bar controls neither overlap nor clip at 1024")
	get_window().size = initial_viewport
	Text.locale = "en"
	arena._selected_room_id = 3
	arena._handle_room_ws_event({"event": "simulation_started", "room_id": 999})
	check(not arena._simulation_started_handled, "foreign room transition is rejected")
	arena.queue_free()
	await get_tree().process_frame
	var parse_path := OS.get_environment("ARENA_DRIVER_PARSE")
	if not parse_path.is_empty():
		var driver := GDScript.new()
		driver.source_code = FileAccess.get_file_as_string(parse_path)
		check(driver.reload() == OK, "verification live driver parses without running its journey")
	print("[ArenaUI] assertions=%d failures=%d" % [checks, failures])
	get_tree().quit(0 if failures == 0 else 1)
