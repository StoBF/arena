extends Node
## Controlled server receipts and delayed transport; no HTTP, reward grant or DB.
const Words := preload("res://scripts/ui/experience/ExperienceText.gd")
const Reward := preload("res://scripts/arena/BattleRewardPresentation.gd")
const BATTLE := "11111111-2222-4333-8444-555555555555"
const OWNER := 71

class ArenaFixture extends "res://scenes/arena/ArenaScene.gd":
	var origin := "http://127.0.0.1:1"
	var response: Dictionary = {}
	var requests: Array[String] = []
	var rendered := 0
	var capture_only := true
	func _ready() -> void:
		pass
	func _result_origin() -> String:
		return origin
	func _result_get(endpoint: String) -> Dictionary:
		requests.append(endpoint)
		var saved := response.duplicate(true)
		await get_tree().process_frame
		return saved
	func _show_result_screen(result: Dictionary) -> void:
		rendered += 1
		if capture_only:
			_last_result_payload = result.duplicate(true)
		else:
			super(result)
	func _refresh_replay_button_availability(_room: int) -> void:
		pass

var checks := 0
var failures: Array[String] = []


func _ready() -> void:
	# This scene supplies controlled result/account reads; never launch the
	# real chat connector for its synthetic account transitions.
	ChatManager.set_process(false)
	AppState.session_changed.disconnect(ChatManager._on_session_changed)
	call_deferred("_run")


func _check(condition: bool, label: String) -> void:
	checks += 1
	if not condition:
		failures.append(label)
		push_error(label)


func _receipt(reason := "AWARDED", delivery := "warehouse") -> Dictionary:
	return {"version": Reward.VERSION, "award_id": "pvp-material:%s:%d" % [BATTLE, OWNER], "battle_uuid": BATTLE, "recipient_user_id": OWNER, "profile": Reward.PROFILE, "status": "SETTLED", "reason": reason, "quantity": 1 if reason == "AWARDED" else 0, "material": {"template_item_id": 2, "name": "DEMO // Alloy 2772ac56", "type": "material"}, "delivery": delivery if reason == "AWARDED" else null, "item_instance_id": 801 if reason == "AWARDED" else null, "ownership_version": 1 if reason == "AWARDED" else null, "completion_day": "2026-11-08", "quota": {"limit": 3, "rewarded_wins_today": 2}}


func _result(receipt: Dictionary) -> Dictionary:
	return {"room_id": 701, "battle_uuid": BATTLE, "viewer_outcome": "victory", "winner_team": "A", "rewards": {str(OWNER): receipt.duplicate(true)}}


func _fixture() -> ArenaFixture:
	AppState.store_tokens("controlled-token", "controlled-refresh")
	AppState.set_user({"id": OWNER, "balance": "1000.00", "reserved": "12.00"})
	var scene: Variant = load("res://scenes/arena/ArenaScene.tscn").instantiate()
	scene.set_script(ArenaFixture)
	add_child(scene)
	scene._selected_room_id = 701
	return scene


func _frames() -> void:
	await get_tree().process_frame
	await get_tree().process_frame


func _run() -> void:
	get_tree().root.size = Vector2i(1280, 720)
	var team := {"room_id":7,"team_a_user_ids":[71.0],"viewer_team":"a",
		"execution":{"room_id":7.0,"battle_uuid":BATTLE,"state":"COMPLETED"},
		"rewards":{"71":{"user_id":71.0,"currency":25.0,"resources":[]}}}
	_check(Reward.credit(team,OWNER,BATTLE).contains("+25"),"own confirmed currency on the main result")
	_check(Reward.summary(team,OWNER,BATTLE).contains("+25"),"currency is not a malformed material receipt")
	_check(Reward.credit(team,OWNER+1,BATTLE).is_empty(),"never present peer payment")
	_check(Reward.credit(team,OWNER,"foreign").is_empty(),"stale rewards rejected")
	team.execution.state="TECHNICAL_CANCELLED"
	_check(Reward.credit(team,OWNER,BATTLE).is_empty(),"no award on cancellation")
	var receipt := _receipt()
	for locale: String in ["en", "uk", "pl"]:
		Words.Language.set_locale(locale)
		var text := Reward.summary(_result(receipt), OWNER, BATTLE)
		_check(text.contains(receipt.material.name) and text.contains("801") and text.contains(receipt.award_id) and text.contains(BATTLE), "saved material name, physical ID, battle and award identity in " + locale)
		_check(text.contains(Words.text("reward_dev_profile")) and text.contains(Words.text("reward_quota") % ["2026-11-08", 2, 3]) and text.contains(Words.text("reward_historical_note")), "DEV policy, frozen UTC quota and historical entitlement disclosure in " + locale)
		_check(text.contains(Words.text("reward_material_route")), "settled material explains normal Storage/Forge/market/equip route in " + locale)
		_check(Reward.summary(_result(_receipt("AWARDED", "overflow")), OWNER).contains(Words.text("reward_delivery_overflow")), "overflow delivery is explicit in " + locale)
		for reason: String in Reward.ZERO_REASONS:
			text = Reward.summary(_result(_receipt(reason)), OWNER)
			_check(text.contains(Words.text("reward_zero") % Words.text(Reward.ZERO_REASONS[reason])) and not text.contains("801"), "zero reason " + reason + " in " + locale)
		_check(Reward.summary(_result(_receipt("LOSS")), OWNER).contains(Words.text("reward_material_route")), "zero-reward player also sees normal buy/craft/equip route in " + locale)
		_check(Reward.summary({"battle_uuid": BATTLE, "rewards": {}}, OWNER).contains(Words.text("reward_no_profile")), "old/disabled result remains receipt-free in " + locale)
		var pending := receipt.duplicate(true)
		pending.status = "PENDING"
		_check(Reward.summary(_result(pending), OWNER).contains(Words.text("reward_pending")) and not Reward.summary(_result(pending), OWNER).contains("801"), "pending receipt never claims received material in " + locale)
	Words.Language.set_locale("en")
	_check(Reward.summary(_result(receipt), OWNER + 1).contains(Words.text("reward_no_recipient")), "other recipient is never presented as current account reward")
	for field: String in ["battle_uuid", "recipient_user_id", "quantity", "ownership_version"]:
		var invalid := receipt.duplicate(true)
		invalid[field] = "wrong" if field == "battle_uuid" else -1
		_check(Reward.summary(_result(invalid), OWNER, BATTLE).contains(Words.text("reward_unconfirmed")), "invalid receipt identity/value is not awarded: " + field)
	_check(Reward.summary(_result(receipt), OWNER, "other-battle").contains(Words.text("reward_unconfirmed")), "receipt must match currently displayed battle")
	var scene := _fixture()
	scene.response = {"ok": true, "result": _result(receipt)}
	scene._fetch_room_result("fixture")
	scene._fetch_room_result("duplicate")
	await _frames()
	_check(scene.requests.size() == 1 and scene.rendered == 1 and scene._result_loaded, "duplicate result intent performs one read and one presentation")
	_check(AppState.balance() == "1000.00", "receipt rendering never increments local balance")
	scene._reset_room_completion_guards()
	scene._last_result_payload.clear()
	scene._fetch_room_result("late-owner")
	AppState.set_user({"id": OWNER + 1, "balance": "77.00"})
	await _frames()
	_check(scene.rendered == 1 and not scene._result_loaded, "late result from previous account cannot render")
	AppState.set_user({"id": OWNER, "balance": "1000.00"})
	for changed: String in ["token", "origin", "room", "revision"]:
		scene._reset_room_completion_guards()
		scene._fetch_room_result("late-" + changed)
		match changed:
			"token":
				AppState.store_tokens("new-controlled-token", "controlled-refresh")
				AppState.set_user({"id": OWNER, "balance": "1000.00"})
			"origin": scene.origin += "/changed"
			"room": scene._selected_room_id += 1
			"revision": scene._result_request_revision += 2
		await _frames()
		_check(scene.rendered == 1 and not scene._result_loaded, "late result blocked after " + changed + " handoff")
		scene._selected_room_id = 701
	scene._reset_room_completion_guards()
	scene._last_result_payload = _result(receipt)
	scene.response = {"ok": true, "id": OWNER, "balance": "987.25", "reserved": "3.50"}
	await scene._refresh_user_and_money()
	_check(AppState.balance() == "987.25" and scene._result_details.text.contains(Words.text("reward_current_account") % ["987.25", "3.50"]), "current balance/reserved are read from authoritative account response")
	_check(scene._result_details.text.contains(receipt.award_id), "account reconciliation preserves original structured receipt")
	# Delayed replies intentionally differ from the last confirmed state.
	scene.response = {"ok": true, "id": OWNER, "balance": "998.00", "reserved": "2.50"}
	for changed: String in ["owner", "token", "origin", "room", "battle", "revision"]:
		scene._refresh_user_and_money()
		match changed:
			"owner": AppState.set_user({"id": OWNER + 1, "balance": "77.00"})
			"token":
				AppState.store_tokens("another-controlled-token", "controlled-refresh")
				AppState.set_user({"id": OWNER, "balance": "987.25"})
			"origin": scene.origin += "/changed"
			"room": scene._selected_room_id += 1
			"battle": scene._last_result_payload.battle_uuid = "other-battle"
			"revision": scene._result_request_revision += 2
		await _frames()
		_check(AppState.balance() == ("77.00" if changed == "owner" else "987.25"), "late account read blocked after " + changed + " handoff")
		AppState.set_user({"id": OWNER, "balance": "987.25"})
		scene._selected_room_id = 701
		scene._last_result_payload = _result(receipt)
	scene.response = {"ok": true, "id": OWNER + 1, "balance": "1.00"}
	await scene._refresh_user_and_money()
	_check(AppState.balance() == "987.25" and scene._result_details.text.contains(Words.text("reward_account_unavailable")), "wrong-owner account response cannot replace current account")
	scene.capture_only = false
	scene.response = {"ok": true, "id": OWNER, "balance": "987.25", "reserved": "3.50"}
	for locale: String in ["en", "uk", "pl"]:
		Words.Language.set_locale(locale)
		scene._show_result_screen(_result(receipt))
		await _frames()
		_check(scene._result_details.text.contains(receipt.award_id) and scene._result_details.text.contains(receipt.material.name), "normal ResultDetails renders exact receipt and material in " + locale)
		var viewport := Rect2(Vector2.ZERO, Vector2(get_tree().root.size))
		_check(viewport.encloses(scene._open_replay_btn.get_global_rect()) and viewport.encloses(scene._result_details.get_global_rect()), "normal receipt and Replay fit 1280x720 in " + locale)
	scene.queue_free()
	await get_tree().process_frame
	print("[PvPRewardPresentationTest] checks=%d failures=%d; controlled receipts/transport, no HTTP/DB/grants" % [checks, failures.size()])
	get_tree().quit(0 if failures.is_empty() else 1)
