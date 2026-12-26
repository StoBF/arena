extends Node

## Headless contract gate for the canonical Raid V2 player projection.

const RaidFlowScript := preload("res://scripts/raid/RaidClientFlow.gd")
const Text := preload("res://scripts/arena/ArenaText.gd")
const ROOM := "11111111-2222-4333-8444-555555555555"
const INCARNATION := "22222222-2222-4333-8444-555555555555"
const BOSS := "33333333-2222-4333-8444-555555555555"
var checks := 0

class FlowFixture extends "res://scripts/raid/RaidClientFlow.gd":
	var owner := 71
	var token := "controlled-raid-token"
	var origin := "http://127.0.0.1:1"
	var reads: Array[String] = []
	var writes: Array[Dictionary] = []
	var lose_response := false
	var commit_create := true
	var fail_reads := false
	var server := {"enabled": true, "local_profile": "mvp_raid_nonfatal_v1", "room": {}}
	func _context() -> Dictionary:
		return {"user_id": owner, "token": token, "origin": origin, "revision": _view_revision}
	func _request_get(path: String) -> Dictionary:
		reads.append(path)
		var response := {"ok": true}
		if fail_reads:
			response = {"ok": false, "_status_code": 0}
		elif path == "/raid-v2/catalog":
			response = {"ok": true, "feature_enabled": server.enabled, "local_profile": server.local_profile, "bosses": [{"id": BOSS, "display_name": "Vault Warden (local)", "max_heroes": 5}]}
		elif path == "/raid-v2/calendar":
			response = {"ok": true, "items": [{"id": INCARNATION, "boss_identity_id": BOSS, "availability": "OPEN"}]}
		elif path.begins_with("/raid-v2/bosses/"):
			response = {"ok": true, "boss": {"id": path.get_slice("/", 3), "display_name": "Vault Warden (local)", "category": "SOLO", "current_level": 1, "max_heroes": 5, "policy_snapshot": {"description_localized": {"en": "Basic attacks; nonfatal local boss.", "uk": "Базові атаки; локальний бос без остаточної смерті.", "pl": "Zwykłe ataki; lokalny boss bez trwałej śmierci."}, "boss_combatant": {"max_hp": 229, "attack_power": 9, "starting_stamina": 90}, "contribution_policy": {"minimum_share": 0.01}}}, "incarnations": [{"id": INCARNATION, "state": "ALIVE"}], "loot_preview": [{"display_name": "DEMO // Alloy 2772ac56", "quantity": 1, "chance": 1}]}
		elif path == "/raid-v2/rooms" or path.begins_with("/raid-v2/rooms?"):
			response = {"ok": true, "items": [] if server.room.is_empty() else [server.room.duplicate(true)]}
		elif path.ends_with("/result"):
			response = {"ok": true, "room_id": ROOM, "battle_uuid": INCARNATION, "outcome": "RAIDERS_VICTORY", "summary": {}}
		elif path.ends_with("/contribution"):
			response = {"ok": true, "room_id": ROOM, "rows": [{"user_id": null}, {"user_id": owner, "normalized_share": "0.5", "eligible": true}]}
		elif path.ends_with("/rewards"):
			response = {"ok": true, "room_id": ROOM, "status": "SETTLED", "settlement": {"id": "settlement-one", "state": "COMPLETED"}, "effects": [{"user_id": owner, "effect_key": "raid-award-71", "effect_type": "PHYSICAL_ITEM", "state": "APPLIED", "physical_item_ownership_id": 999, "payload_snapshot": {"display_name": "DEMO // Alloy 2772ac56", "quantity": 1}, "result": {"item_instance_id": 801, "quantity": 1, "ownership_version": 1, "delivery": "warehouse", "user_id": owner}}]}
		elif path.ends_with("/replay"):
			response = {"ok": true, "manifest": {}, "events": [], "checkpoints": []}
		else:
			response = server.room.duplicate(true)
			response.ok = true
			response.id = path.get_slice("/", 3)
		for frame in range(2):
			await (Engine.get_main_loop() as SceneTree).process_frame
		return response
	func _request_post(path: String, body: Dictionary, headers: PackedStringArray) -> Dictionary:
		writes.append({"path": path, "body": body.duplicate(true), "headers": headers})
		await (Engine.get_main_loop() as SceneTree).process_frame
		if path == "/raid-v2/rooms" and commit_create:
			server.room = {"id": ROOM, "incarnation_id": INCARNATION, "creator_user_id": owner, "raid_leader_user_id": owner, "state": "PREPARING", "queue_status": "NONE", "is_active_challenge": false, "room_idempotency_key": str(headers[0]).trim_prefix("Idempotency-Key: "), "participants": []}
		elif path.ends_with("/join"):
			server.room.participants.append({"user_id": owner, "hero_id": body.hero_id, "participant_state": "ACTIVE", "is_ready": false})
		elif path.ends_with("/queue"):
			server.room.queue_status = "QUEUED"
		elif path.ends_with("/lock"):
			server.room.state = "LOCKED"
			server.room.lock_id = "controlled-lock"
			for row: Dictionary in server.room.participants:
				row.readiness_state_version = 3
		elif path.ends_with("/ready"):
			for row: Dictionary in server.room.participants:
				if int(row.hero_id) == int(body.hero_id) and int(row.user_id) == owner:
					if body.get("expected_lock_id") != server.room.lock_id or int(body.get("expected_readiness_version", 0)) != int(row.readiness_state_version):
						return {"ok":false, "_status_code":409, "detail":{"code":"READINESS_STALE"}}
					row.is_ready = body.ready
					row.readiness_state_version += 1
			if server.room.participants.all(func(row: Dictionary): return row.is_ready):
				server.room.state = "READY_COUNTDOWN"
		elif path.ends_with("/start"):
			server.room.state = "STARTING"
		var response: Dictionary = server.room.duplicate(true)
		response.ok = true
		response.erase("participants") # Actual mutation responses are not GET room snapshots.
		if path.ends_with("/lock"):
			response = {"ok": true, "room_id": ROOM, "roster_snapshot": server.room.participants.duplicate(true)}
		return {"ok": false, "_status_code": 0} if lose_response else response

class ArenaFixture extends "res://scenes/arena/ArenaScene.gd":
	func _ready() -> void:
		pass


func _check(value: bool, label: String, failures: Array[String]) -> void:
	checks += 1
	if not value:
		failures.append(label)


func _frames(count := 8) -> void:
	for frame in range(count):
		await get_tree().process_frame


func _focused_checks(failures: Array[String]) -> void:
	get_tree().root.size = Vector2i(1280, 720)
	AppState.store_tokens("controlled-raid-token", "controlled-refresh")
	# Match LoginScene: new credentials invalidate any previous principal before
	# the authenticated /auth/me profile is accepted. Setting user first is
	# intentionally cleared by store_tokens and would test an anonymous UI.
	AppState.consume_authenticated_me_response({"ok":true,"id":71,"balance":"1000.00"})
	_check(AppState.user_id() == 71, "controlled authenticated principal is installed after new credentials", failures)
	HeroManager._heroes = [{"id": 701, "owner_id": 71, "name": "Owned generated hero", "available_for_gameplay": true}, {"id": 703, "owner_id": 71, "name": "Other eligible hero", "available_for_gameplay": true}]
	var flow := FlowFixture.new()
	flow.storage_path = "user://raid-focused.cfg"
	flow.server.enabled = false
	var disabled: Dictionary = await flow.load_catalog()
	_check(not disabled.ok and flow.state_name() == "ERROR", "disabled catalog remains fail closed", failures)
	flow.server.enabled = true
	await flow.load_catalog()
	await flow.select_boss(BOSS)
	flow.lose_response = true
	var created: Dictionary = await flow.create_room(INCARNATION, "SOLO")
	_check(created.ok and flow.writes.size() == 1 and str(flow.room.id) == ROOM, "lost create response finds exact own original key using GET rooms without another POST", failures)
	_check(flow.saved_room_id() == ROOM and flow._pending_create().is_empty(), "accepted room and cleared create intent persist atomically", failures)
	flow.lose_response = false
	var unknown := FlowFixture.new()
	unknown.storage_path = "user://raid-unconfirmed.cfg"
	unknown.lose_response = true
	unknown.commit_create = false
	unknown.fail_reads = true
	await unknown.create_room(INCARNATION, "SOLO")
	var pending: Dictionary = unknown._pending_create()
	_check(not pending.is_empty() and pending.has("key"), "unreadable outcome retains create UUID and original body on disk", failures)
	var retry := FlowFixture.new()
	retry.storage_path = unknown.storage_path
	await retry.create_room(INCARNATION, "SOLO")
	_check(str(retry.writes[0].headers[0]) == "Idempotency-Key: " + str(pending.key), "fresh flow explicit retry reuses persisted create intent instead of minting a new room key", failures)
	retry.owner = 72
	_check(retry.saved_room_id().is_empty() and retry._pending_create().is_empty(), "persisted room and creation intent are scoped to account plus origin", failures)
	await flow.reserve_hero(ROOM, 701)
	var other := FlowFixture.new()
	other.owner = 72
	other.server = flow.server
	other.storage_path = flow.storage_path
	await other.join_room(ROOM, 702)
	await flow.refresh_room(ROOM)
	_check(flow.room.participants.size() == 2 and other.room.participants.size() == 2, "join/reserve use actual GET room membership snapshot for both accounts", failures)
	await flow.queue_room(ROOM)
	flow.server.room.is_active_challenge = true # Controlled existing-worker projection, not a real worker claim.
	await flow.lock_room(ROOM)
	_check(flow.state_name() == "LOCKED" and flow.room.id == ROOM and flow.room.participants.size() == 2, "lock snapshot response cannot replace room ID/participants; GET room drives Ready", failures)
	await flow.set_ready(ROOM, 701)
	_check(flow.writes.back().body.expected_readiness_version == 3 and flow.writes.back().body.expected_lock_id == "controlled-lock", "Ready binds the observed participant revision and frozen lineup", failures)
	await flow.set_ready(ROOM, 701, false)
	var count_before := flow.writes.size()
	await flow.set_ready(ROOM, 701, true, 3, "controlled-lock")
	_check(flow.writes.size() == count_before and not flow.room.participants[0].is_ready, "delayed UI action only refreshes; never resends Ready under a new revision", failures)
	flow.server.room.participants[0].readiness_state_version += 1
	await flow.set_ready(ROOM, 701)
	await flow.reconnect(ROOM)
	_check(flow.writes.size() == count_before + 1 and not flow.room.participants[0].is_ready, "stale Ready and reconnect do not repeat consent", failures)
	await flow.set_ready(ROOM, 701)
	await other.refresh_room(ROOM)
	await other.set_ready(ROOM, 702)
	await flow.refresh_room(ROOM)
	flow.start_room(ROOM, true)
	flow.start_room(ROOM, true)
	await _frames()
	_check(flow.writes.filter(func(row: Dictionary): return row.path.ends_with("/start")).size() == 1 and flow.room.state == "STARTING", "rapid Start intent sends once and preserves existing leader/all-ready request", failures)
	_check(flow.writes.all(func(row: Dictionary): return not row.body.has("winner") and not row.body.has("reward") and not row.body.has("damage")), "all Raid mutations carry only player intent, no outcome/loot/damage authority", failures)
	flow.server.room.state = "COMPLETED"
	var restored := FlowFixture.new()
	restored.server = flow.server
	restored.storage_path = flow.storage_path
	await restored.reconnect(restored.saved_room_id())
	_check(restored.writes.is_empty() and restored.result.outcome == "RAIDERS_VICTORY" and restored.rewards.effects.size() == 1, "fresh flow restores same result/personal receipt through reads only", failures)
	await restored.refresh_room(ROOM)
	_check(restored.state_name() == "RESULT", "terminal polling keeps the saved result visible", failures)
	var replay: Dictionary = await restored.load_replay()
	_check(not replay.ok and restored.last_error.code == "RAID_REPLAY_UNSUPPORTED", "unsupported replay fails truthfully without a fabricated package", failures)
	# Delayed reads cannot overwrite a new principal, origin, boss or room.
	restored.load_result(ROOM)
	restored.result = {"marker": "new principal state"}
	var before: Dictionary = restored.result.duplicate(true)
	restored.owner = 73
	await _frames()
	_check(restored.result == before, "late account response cannot replace prior accepted result", failures)
	restored.owner = 71
	restored.refresh_room(ROOM)
	restored.room["marker"] = "new origin state"
	restored.origin = "http://127.0.0.1:2"
	await _frames()
	_check(restored.room.get("marker") == "new origin state", "late origin response cannot admit another room snapshot", failures)
	restored.origin = "http://127.0.0.1:1"
	restored.select_boss(BOSS)
	var newer := "44444444-2222-4333-8444-555555555555"
	restored.select_boss(newer)
	await _frames()
	_check(restored.boss_details.boss.id == newer, "late boss preview cannot overwrite a newer selection", failures)
	restored.refresh_room(ROOM)
	restored.refresh_room(newer)
	await _frames()
	_check(restored.room.id == newer, "late room read cannot overwrite a newer room selection", failures)
	# Render the production surface and controls using the same controlled flow.
	var scene: Variant = load("res://scenes/arena/ArenaScene.tscn").instantiate()
	scene.set_script(ArenaFixture)
	add_child(scene)
	scene._raid_flow = flow
	scene._raid_active = true
	scene._mode_selection_panel.get_node("ModeButtons").hide()
	scene._mode_selection_panel.get_node("ModeTitle").hide()
	flow.state_changed.connect(scene._on_raid_state_changed)
	flow.flow_error.connect(scene._on_raid_flow_error)
	flow.server.enabled = false
	await scene._refresh_raid_availability()
	_check(scene._raid_boss_btn.disabled, "normal Raid control stays unavailable on default-disabled server", failures)
	flow.server.enabled = true
	flow.server.local_profile = ""
	await scene._refresh_raid_availability()
	_check(scene._raid_boss_btn.disabled, "global feature flag alone does not enable the owned local surface", failures)
	flow.server.local_profile = "mvp_raid_nonfatal_v1"
	await scene._refresh_raid_availability()
	_check(not scene._raid_boss_btn.disabled, "normal Raid control is enabled only by explicit local server capability", failures)
	await flow.select_boss(BOSS)
	for locale: String in ["en", "uk", "pl"]:
		Text.set_locale(locale)
		scene._render_raid_boss_details(flow.boss_details)
		await _frames(3)
		var label_text := ""
		for node: Node in scene._raid_surface.get_children():
			if node is Label:
				label_text += node.text
		_check(label_text.contains("DEMO // Alloy 2772ac56") and label_text.contains("229") and label_text.contains(Text.text("raid_loot_eligibility", {"share": str(1.0)})), "normal boss preview shows actual parameters, material/chance/account allocation in " + locale, failures)
		var button: Button = scene._raid_surface.find_child("RaidCreateRoom", true, false)
		_check(button != null and button.size.x >= 250 and button.text == Text.text("raid_create"), "normal localized create control has readable width in " + locale, failures)
	Text.set_locale("en")
	var capped := {"id": ROOM, "state": "PREPARING", "raid_leader_user_id": 71, "participants": []}
	for number in range(5):
		capped.participants.append({"user_id": 72, "hero_id": 900 + number, "participant_state": "ACTIVE", "is_ready": false})
	scene._render_raid_room_state("ROOM_LOBBY", capped)
	_check(scene._raid_surface.find_child("RaidReserveHero_703", true, false).disabled, "five heroes TOTAL disables another own contribution", failures)
	capped.participants.clear()
	HeroManager._heroes[1].available_for_gameplay = false
	scene._render_raid_room_state("ROOM_LOBBY", capped)
	_check(scene._raid_surface.find_child("RaidReserveHero_703", true, false).disabled, "unavailable owned hero cannot be selected before server prerequisites", failures)
	HeroManager._heroes[1].available_for_gameplay = true
	flow.room = flow.server.room.duplicate(true)
	flow.room.state = "LOCKED"
	flow.room.raid_leader_user_id = 72
	flow.room.participants[0].is_ready = false
	scene._render_raid_room_state("LOCKED", flow.room)
	_check(scene._raid_surface.find_child("RaidReadyHero_701", true, false) != null and scene._raid_surface.find_child("RaidReadyHero_702", true, false) == null, "normal Ready is rendered only for this account's own contributed hero", failures)
	var before_posts := flow.writes.size()
	await scene._on_ready_canonical_raid_room(ROOM, 701)
	_check(flow.writes.size() == before_posts + 1 and flow.writes.back().path.ends_with("/ready"), "nonleader Ready does not invoke the leader-only Lock mutation", failures)
	flow.result = {"room_id": ROOM, "battle_uuid": INCARNATION, "outcome": "RAIDERS_VICTORY"}
	await scene._load_raid_result_projections()
	_check(scene._format_raid_result_projection().contains("801") and not scene._format_raid_result_projection().contains("999"), "reward shows actual saved physical instance, never ownership-row ID", failures)
	# A mixed-account projection must still exclude another participant's item.
	# Keep normal transport receipts unchanged for reconnect's exact-one check.
	flow.rewards.effects.append({"user_id":72,"effect_key":"another-player-award","effect_type":"PHYSICAL_ITEM","state":"APPLIED","payload_snapshot":{"display_name":"OTHER PLAYER ITEM","quantity":1},"result":{"item_instance_id":802,"quantity":1,"delivery":"warehouse","user_id":72}})
	_check(not scene._format_raid_result_projection().contains("802") and not scene._format_raid_result_projection().contains("OTHER PLAYER ITEM"), "another player's physical reward is never projected as this account's loot", failures)
	flow.rewards = {"settlement": {"id": "zero-one", "state": "COMPLETED"}, "effects": [], "status": "ZERO", "zero_reason": "DEFEAT"}
	for locale: String in ["en", "uk", "pl"]:
		Text.set_locale(locale)
		var rendered: String = scene._format_raid_result_projection()
		_check(rendered.contains(Text.text("raid_zero_defeat")) and not rendered.contains("801"), "settled zero outcome is explicit and localized in " + locale, failures)
	flow.rewards = {}
	_check(scene._format_raid_result_projection() == Text.text("raid_pending_reward"), "unsettled/read-missing projection remains pending rather than invented zero", failures)
	scene._raid_active = false
	await _frames(12) # Drain controlled deferred projections before releasing the fixture.
	scene.queue_free()
	await _frames(4)

func _ready() -> void:
	call_deferred("_run")


func _run() -> void:
	# This fixture owns controlled Raid transport only. Installing a dummy
	# authenticated principal must not open the independent live chat transport.
	var chat_was_processing := ChatManager.is_processing()
	var chat_callback := Callable(ChatManager,"_on_session_changed")
	var chat_was_connected := AppState.session_changed.is_connected(chat_callback)
	var http_request_counter: int = NetworkManager.get("_next_request_id")
	ChatManager.set_process(false)
	if chat_was_connected:
		AppState.session_changed.disconnect(chat_callback)
	var failures: Array[String] = []
	var flow := FileAccess.get_file_as_string("res://scripts/raid/RaidClientFlow.gd")
	var routes := FileAccess.get_file_as_string("res://core/ApiRoutes.gd")
	var arena := FileAccess.get_file_as_string("res://scenes/arena/ArenaScene.gd")
	var flow_instance := RaidFlowScript.new()
	var disabled_response: Dictionary = flow_instance.call("_fail", "RAID_FEATURE_DISABLED", "disabled", 503)
	if flow_instance.state_name() != "ERROR" or bool(disabled_response.get("ok", true)):
		failures.append("Disabled/error response did not enter the fail-closed ERROR state")
	for state_name: String in ["CATALOG", "BOSS_DETAILS", "ROOM_LIST", "ROOM_LOBBY", "LOCKED", "STARTING", "IN_COMBAT", "PROCESSING_RESULT", "RESULT", "REPLAY_AVAILABLE", "ERROR"]:
		if flow.find(state_name) < 0:
			failures.append("Missing Raid state: %s" % state_name)
	for route_name: String in ["RAID_V2_CATALOG", "RAID_V2_CALENDAR", "RAID_V2_BOSS_DETAILS", "RAID_V2_ROOMS", "RAID_V2_ROOM_JOIN", "RAID_V2_ROOM_LOCK", "RAID_V2_ROOM_READY", "RAID_V2_ROOM_START", "RAID_V2_ROOM_RESULT", "RAID_V2_ROOM_REPLAY", "RAID_V2_ROOM_CONTRIBUTION", "RAID_V2_ROOM_REWARDS"]:
		if routes.find(route_name) < 0:
			failures.append("Missing canonical route: %s" % route_name)
	for method_name: String in ["load_catalog", "load_calendar", "select_boss", "list_rooms", "create_room", "join_room", "reserve_hero", "leave_room", "queue_room", "set_ready", "lock_room", "start_room", "cancel_room", "refresh_room", "load_result", "load_contribution", "load_rewards", "load_settlement", "load_replay", "reconnect"]:
		if flow.find("func %s" % method_name) < 0:
			failures.append("Missing canonical Raid client operation: %s" % method_name)
	for forbidden: String in ["/raid-bosses/", "/raid-rooms/", "/battle/raid", "reward_seed"]:
		if flow.find(forbidden) >= 0:
			failures.append("Forbidden client authority/legacy reference: %s" % forbidden)
	if flow.find("CombatReplayLoader.gd") < 0:
		failures.append("Raid flow does not use the production Replay loader")
	if arena.find("RaidClientFlow.gd") < 0 or arena.find("_render_raid_catalog") < 0:
		failures.append("ArenaScene does not expose the canonical Raid surface")
	for ui_contract: String in ["RaidWatchReplay", "RaidWarehouse", "RaidReserveHero_", "RaidReadyHero_", "RaidQueueRoom", "raid_processing"]:
		if arena.find(ui_contract) < 0:
			failures.append("ArenaScene is missing Raid UI contract: %s" % ui_contract)
	if arena.find("AppState.set_replay_launch_payload") < 0 or arena.find("UIManager.navigate_to(\"CombatReplay\")") < 0:
		failures.append("Raid result does not hand the validated package to the production Replay scene")
	if arena.find("_refresh_raid_availability") < 0 or arena.find("local_profile") < 0:
		failures.append("Raid product button remains permanently disabled")
	await _focused_checks(failures)
	_check(int(NetworkManager.get("_next_request_id")) == http_request_counter and (NetworkManager.get("_active_requests") as Dictionary).is_empty(), "controlled Raid fixture performs zero real HTTP requests", failures)
	AppState.clear_tokens()
	if chat_was_connected:
		AppState.session_changed.connect(chat_callback)
	ChatManager.set_process(chat_was_processing)
	await get_tree().process_frame
	if failures.is_empty():
		print("[RaidClientContractTest] checks=%d failures=0; controlled transport, no HTTP/DB/encounter" % checks)
		get_tree().quit(0)
		return
	print("[RaidClientContractTest] checks=%d failures=%d; controlled transport, no HTTP/DB/encounter" % [checks, failures.size()])
	for failure: String in failures:
		push_error("[RaidClientContract] " + failure)
	get_tree().quit(1)
