extends SceneTree
## Controlled transport and production UI. No real room, lifecycle or reward writes.
const OLD := "11111111-2222-4333-8444-555555555555"
const CURRENT := "22222222-2222-4333-8444-555555555555"
const ROOM := "33333333-2222-4333-8444-555555555555"
var checks := 0
var failures := 0


class HistoryFixture extends "res://scripts/raid/RaidClientFlow.gd":
	var owner := 81
	var reads_fail := false
	var remote := {"11111111-2222-4333-8444-555555555555": {"ok": true, "id": "11111111-2222-4333-8444-555555555555", "state": "COMPLETED"}, "33333333-2222-4333-8444-555555555555": {"ok": true, "id": "33333333-2222-4333-8444-555555555555", "state": "PREPARING"}}
	func _context() -> Dictionary:
		return {"user_id": owner, "origin": "http://127.0.0.1:1", "revision": _view_revision}
	func _request_get(path: String) -> Dictionary:
		await (Engine.get_main_loop() as SceneTree).process_frame
		if reads_fail: return {"ok": false, "_status_code": 403}
		var target := path.get_slice("/", 3)
		if path.ends_with("/result"): return {"ok": true, "room_id": target, "battle_uuid": target, "outcome": "BOSS_VICTORY"}
		if path.ends_with("/contribution") or path.ends_with("/rewards"): return {"ok": true, "room_id": target}
		return remote.get(target, {"ok": false, "_status_code": 404}).duplicate(true)
	func _request_post(_path: String, _body: Dictionary, _headers: PackedStringArray) -> Dictionary:
		await (Engine.get_main_loop() as SceneTree).process_frame
		return remote["33333333-2222-4333-8444-555555555555"].duplicate(true)


func _initialize() -> void:
	_run.call_deferred()


func _check(value: bool, message: String) -> void:
	checks += 1
	if not value:
		failures += 1
		push_error(message)


func _frames(count := 4) -> void:
	for index in range(count):
		await process_frame


func _run() -> void:
	var prior: Variant = load("res://tests/test_raid_client_contract.gd")
	var words: Variant = load("res://scripts/arena/ArenaText.gd")
	var scene: Variant = load("res://scenes/arena/ArenaScene.tscn").instantiate()
	scene.set_script(prior.ArenaFixture)
	root.add_child(scene)
	var flow: Variant = prior.FlowFixture.new()
	flow.storage_path = "user://mvp09b-history.cfg"
	scene._raid_flow = flow
	scene._raid_active = true
	flow.state_changed.connect(scene._on_raid_state_changed)
	flow.server.room = {"id": ROOM, "state": "COMPLETED", "incarnation_id": OLD}
	flow._save_room_id(ROOM)
	await flow.reconnect(flow.saved_room_id())
	var posts: int = flow.writes.size()
	await scene._on_raid_catalog_pressed()
	_check(flow.room.is_empty() and flow.result.is_empty() and flow.state_name() == "CATALOG", "normal Back leaves historical room and stops its polling target")
	_check(flow.saved_room_id() == ROOM and flow.writes.size() == posts, "leaving history preserves saved UUID and performs reads only")
	_check(scene._raid_surface.find_child("RaidResumeRoom", true, false) != null, "existing Resume control keeps saved history accessible")
	var details := {"boss": {"current_incarnation_id": CURRENT, "current_incarnation_state": "ALIVE"}, "incarnations": [{"id": OLD, "incarnation_sequence": 1, "state": "ALIVE"}, {"id": CURRENT, "incarnation_sequence": 2, "state": "ALIVE"}]}
	_check(scene._raid_alive_incarnation(details).get("id") == CURRENT, "new room selects explicit server current pointer even when historical ALIVE appears first")
	details.incarnations[1].state = "SCHEDULED"
	_check(scene._raid_alive_incarnation(details).is_empty(), "scheduled current incarnation cannot admit a room via older ALIVE history")
	details.incarnations[1].state = "ALIVE"
	details.boss.erase("current_incarnation_id")
	_check(scene._raid_alive_incarnation(details).is_empty(), "missing current pointer fails closed rather than guessing from history")
	details.boss.current_incarnation_id = ROOM
	_check(scene._raid_alive_incarnation(details).is_empty(), "current pointer absent from details cannot enable Create")
	details.boss.current_incarnation_id = CURRENT
	_check(not scene._raid_current_status({"current_incarnation_id": CURRENT, "current_incarnation_state": "SCHEDULED", "current_respawn_at": null}).contains("<null>"), "missing deadline is unavailable rather than an invented timestamp")
	var old_locale: String = words.current_locale()
	for locale: String in ["en", "uk", "pl"]:
		words.set_locale(locale)
		_check(scene._raid_current_status(details.boss).contains(CURRENT), "current availability identifies new incarnation in " + locale)
		var waiting := {"current_incarnation_id": OLD, "current_incarnation_state": "DEFEATED", "current_respawn_at": "2026-11-09T17:15:50.000495Z"}
		_check(scene._raid_current_status(waiting).contains(waiting.current_respawn_at), "unavailable view shows persisted server deadline in " + locale)
		_check(not words.text("raid_history_result", {"room": ROOM}).contains("raid_history_result") and words.text("raid_history_result", {"room": ROOM}).contains(ROOM), "completed result is distinguished from current availability in " + locale)
	words.set_locale(old_locale)
	# An unacknowledged old create cannot be used to target the successor.
	var pending_flow: Variant = prior.FlowFixture.new()
	pending_flow.storage_path = "user://mvp09b-create.cfg"
	pending_flow.lose_response = true
	pending_flow.commit_create = false
	pending_flow.fail_reads = true
	await pending_flow.create_room(OLD, "SOLO")
	var pending: Dictionary = pending_flow._pending_create()
	var before: int = pending_flow.writes.size()
	var rejected: Dictionary = await pending_flow.create_room(CURRENT, "SOLO")
	_check(rejected.get("code") == "RAID_CREATE_UNCONFIRMED" and pending_flow.writes.size() == before and pending_flow._pending_create() == pending, "old unresolved create is never cleared or silently retargeted to current incarnation")
	scene._raid_flow = pending_flow
	scene._render_raid_boss_details(details)
	_check(scene._raid_surface.find_child("RaidCreateRoom", true, false).disabled and scene._raid_surface.find_child("RaidRetryCreate", true, false) != null, "normal UI offers explicit original-request retry while disabling new Create")
	pending_flow.lose_response = false
	pending_flow.commit_create = true
	pending_flow.fail_reads = false
	await scene._on_retry_canonical_raid_creation()
	_check(pending_flow.writes.back().body.incarnation_id == OLD and pending_flow.writes.back().headers[0] == "Idempotency-Key: " + str(pending.key), "explicit UI retry submits exactly old incarnation and persisted key")
	_check(pending_flow._pending_create().is_empty(), "accepted original request is acknowledged before another intentional create")
	await pending_flow.create_room(CURRENT, "SOLO")
	_check(pending_flow.writes.back().body.incarnation_id == CURRENT and pending_flow.writes.back().headers[0] != "Idempotency-Key: " + str(pending.key), "a later intentional new room gets current incarnation and distinct operation identity")
	var empty: Variant = prior.FlowFixture.new()
	empty.storage_path = "user://mvp09b-no-create.cfg"
	var missing: Dictionary = await empty.retry_pending_create()
	_check(missing.get("code") == "RAID_CREATE_UNCONFIRMED" and empty.writes.is_empty(), "retry without stored intent never mints a new operation")
	var history := HistoryFixture.new()
	history.storage_path = "user://mvp09b-two-results.cfg"
	await history.reconnect(OLD)
	await history.create_room(CURRENT, "SOLO")
	_check(history.saved_room_id() == ROOM and history.other_completed_room_id() == OLD, "intentional fresh creation retains verified old completed room beside new current room")
	history.remote[ROOM].state = "COMPLETED"
	await history.reconnect(ROOM)
	scene._raid_flow = history
	scene._render_raid_catalog({"bosses": []})
	_check(scene._raid_surface.find_child("RaidResumeRoom", true, false) != null and scene._raid_surface.find_child("RaidOtherSavedResult", true, false) != null, "normal catalogue exposes current and other completed result controls")
	var restarted := HistoryFixture.new()
	restarted.storage_path = history.storage_path
	restarted.remote = history.remote
	_check(restarted.saved_room_id() == ROOM and restarted.other_completed_room_id() == OLD, "both result pointers survive a fresh flow with the same config")
	await restarted.reconnect(restarted.other_completed_room_id())
	_check(restarted.result.get("room_id") == OLD and restarted.saved_room_id() == ROOM and restarted.other_completed_room_id() == OLD, "authorized old-result reads preserve current saved room and old history pointer")
	await restarted.reconnect(restarted.saved_room_id())
	_check(restarted.result.get("room_id") == ROOM, "the new saved result remains reachable after reading historical result")
	restarted.owner = 82
	_check(restarted.saved_room_id().is_empty() and restarted.other_completed_room_id().is_empty(), "both completed pointers are scoped to account and origin")
	restarted.owner = 81
	restarted.reads_fail = true
	var pointer_before := restarted.other_completed_room_id()
	await restarted.reconnect(OLD)
	_check(restarted.other_completed_room_id() == pointer_before and restarted.saved_room_id() == ROOM, "revoked or failed historical read cannot invent or replace saved result pointers")
	scene._raid_active = false
	await _frames(8)
	scene.queue_free()
	await _frames()
	print("[MVP09BRaidCurrentTest] checks=%d failures=%d controlled_ui=true real_encounters=0" % [checks, failures])
	quit(0 if failures == 0 else 1)
