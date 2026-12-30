extends Node
## HP kept after battles, on the real screens against a small local server:
## medical centre, spectator bets, Arena lobby, preparation board and raid lobby.
## Every screen is also shown a server without the rule: it must look as before.
const Text := preload("res://scripts/arena/ArenaText.gd")
const HeroHp := preload("res://scripts/ui/components/HeroHp.gd")
const BettingPanel := preload("res://scripts/arena/BettingPanel.gd")
const Board := preload("res://scripts/arena/PreparationBoard.gd")
const Planning := preload("res://scripts/arena/ArenaPlanningPanel.gd")
const Probe := preload("res://tests/arena_ui_scene_probe.gd")
const LANGUAGES := ["en", "uk", "pl"]
var checks := 0
var failures: Array[String] = []
var server := TCPServer.new()
var clients: Array[Dictionary] = []
var posts: Array[Dictionary] = [] # path and raw body of every command
var hero := {}
var refusal := {} # The next command is refused with this detail.
var matches: Array = []
var quote := {}

class RosterProbe extends "res://tests/arena_ui_scene_probe.gd":
	var asked := 0
	func _fetch_arena_options() -> void:
		asked += 1


func _ready() -> void:
	_run.call_deferred()


func check(value: bool, label: String) -> void:
	checks += 1
	if not value:
		failures.append(label)
		push_error("[HeroHp] " + label)


func _process(_delta: float) -> void:
	while server.is_connection_available():
		clients.append({"peer": server.take_connection(), "data": PackedByteArray(), "done": false})
	for client in clients:
		var peer: StreamPeerTCP = client.peer
		peer.poll()
		if client.done or peer.get_status() != StreamPeerTCP.STATUS_CONNECTED:
			continue
		var waiting := peer.get_available_bytes()
		if waiting > 0:
			client.data.append_array(peer.get_data(waiting)[1])
		var text: String = client.data.get_string_from_utf8()
		var head := text.find("\r\n\r\n")
		if head < 0:
			continue
		var length := 0
		for line in text.left(head).split("\r\n"):
			if line.to_lower().begins_with("content-length:"):
				length = int(line.get_slice(":", 1))
		if client.data.size() < head + 4 + length:
			continue
		client.done = true
		var first := text.get_slice("\r\n", 0).split(" ")
		var status := "200 OK"
		var answer: Dictionary = {}
		if first[0] == "POST":
			posts.append({"path": first[1], "body": text.substr(head + 4)})
			if not refusal.is_empty():
				status = "409 Conflict"
				answer = {"detail": refusal}
				refusal = {}
			else:
				answer = {"charged_gold": 37}
		else:
			answer = _get_answer(first[1])
		var body := JSON.stringify(answer).to_utf8_buffer()
		peer.put_data(("HTTP/1.1 %s\r\nContent-Type: application/json\r\nContent-Length: %d\r\nConnection: close\r\n\r\n" % [status, body.size()]).to_utf8_buffer())
		peer.put_data(body)


func _get_answer(path: String) -> Dictionary:
	if path == "/heroes/41":
		return hero
	if path == "/healing/41/status":
		return {"condition": "healthy", "active_heals": [], "body_parts": [], "healing_history": []}
	if path == "/auth/me":
		return {"id": 7, "username": "hp", "balance": "963.00", "reserved": "0.00"}
	if path == "/betting/fixed/scheduled":
		return {"matches": matches}
	if path.begins_with("/betting/fixed/jobs/"):
		return quote
	return {"items": [hero], "total": 1, "limit": 100, "offset": 0, "tickets": []}


func recovery(percent: int, seconds: Variant = 0) -> Dictionary:
	return {"current_hp": percent * 2, "max_hp": 200, "percent": percent, "full": percent == 100,
		"seconds_to_full": seconds, "restore_gold": 100 - percent}


func make_hero(id: int, title: String, kept: Variant = null, owner := 7) -> Dictionary:
	var value := {"id": id, "owner_id": owner, "owner_epoch": 1, "name": title, "primary_role": "STRIKER",
		"available_for_gameplay": true, "activity": null, "activity_room_id": null, "current_hp": 200, "max_hp": 200}
	if kept != null:
		value.merge({"hp_recovery": kept, "current_hp": kept.current_hp}, true)
	return value


func settle(condition: Callable) -> bool:
	for step in 300:
		if condition.call():
			return true
		await get_tree().process_frame
	return false


func _run() -> void:
	check(server.listen(0, "127.0.0.1") == OK, "local server listens")
	ServerConfig._ip = "127.0.0.1"
	ServerConfig._http_port = server.get_local_port()
	ServerConfig._use_https = false
	AppState.store_tokens("hp-token", "hp-refresh")
	AppState.set_user({"id": 7, "balance": "1000.00", "reserved": "0.00"})
	NetworkManager._auth_state = "authenticated"
	ChatManager.set_process(false)
	await _medical()
	await _betting()
	await _lobby()
	await _board()
	await _raid()
	Text.locale = "en"
	NetworkManager._auth_state = "recovering"
	await get_tree().create_timer(0.3).timeout
	server.stop()
	print("[HeroHp] checks=%d failures=%s" % [checks, failures])
	get_tree().quit(0 if failures.is_empty() else 1)


# ── Medical centre ──────────────────────────────────────────────────────────

func _open_medical(language: String) -> Control:
	Text.locale = language
	HeroManager._heroes = [hero]
	var scene: Control = load("res://scenes/medical/MedicalScene.tscn").instantiate()
	add_child(scene)
	check(await settle(func() -> bool: return _button(scene) != null and not scene._refresh.disabled), language + ": the medical centre shows the hero")
	return scene


func _button(scene: Control) -> Button:
	return scene._state.find_child("RestoreHPButton", true, false)


func _medical() -> void:
	var expected := {"en": ["HP 63%, full in 23 min", "Restore full HP · 37 gold", "HP is full"],
		"uk": ["Здоров’я 63%, повне через 23 хв", "Відновити все здоров’я · 37 золота", "Здоров’я повне"],
		"pl": ["PŻ 63%, pełne za 23 min", "Przywróć pełne PŻ · 37 złota", "PŻ są pełne"]}
	for language: String in LANGUAGES:
		hero = make_hero(41, "Hurt", recovery(63, 1332))
		var scene := await _open_medical(language)
		var line: Label = scene._state.find_child("MedicalHPRecovery", true, false)
		check(line != null and line.text == expected[language][0], language + ": share and time to full: " + (line.text if line else "none"))
		check(_button(scene).text == expected[language][1] and not _button(scene).disabled, language + ": the button names the server's price: " + _button(scene).text)
		check(scene._note.text == HeroHp.text("medical_note"), language + ": the note explains the rule")
		check(scene._recovery_timer.time_left > 0.0 and scene._recovery_timer.time_left <= 60.0, language + ": HP is read again while it returns")

		# A refusal and a success, each told in the player's language.
		for code: String in ["HERO_HP_ALREADY_FULL", "HERO_HP_PRICE_CHANGED", "INSUFFICIENT_AVAILABLE_COINS", "HERO_ACTIVITY_CONFLICT", "SOMETHING_ELSE"]:
			refusal = {"code": code}
			await _press(scene)
			var words: String = HeroHp.text(code) if HeroHp.WORDS.has(code) else scene.Words.text("operation_failed")
			check(scene._status.text == words and code not in scene._status.text, language + ": refusal in words: " + scene._status.text)
		posts.clear()
		await _press(scene)
		check(posts.size() == 1 and posts[0].path == "/healing/41/restore-hp" and "\"max_gold\":37" in posts[0].body and "\"max_gold\":37.0" not in posts[0].body
			and "\"operation_id\":\"godot-medical-" in posts[0].body and "expected_owner_epoch" not in posts[0].body, language + ": one command with the confirmed price: " + str(posts))
		check(scene._status.text == HeroHp.text("restored") % 37, language + ": the charge is confirmed: " + scene._status.text)

		# Full HP: nothing to buy, nothing to wait for.
		hero = make_hero(41, "Hurt", recovery(100))
		scene._refresh_state()
		check(await settle(func() -> bool: return _button(scene) != null and _button(scene).text == expected[language][2]), language + ": full HP is said in words")
		check(_button(scene).disabled and scene._recovery_timer.is_stopped(), language + ": at full HP the button is inactive")
		scene.queue_free()
		await get_tree().process_frame

	# A payment without an answer is repeated with its own key, but never after HP was full.
	Text.locale = "en"
	hero = make_hero(41, "Hurt", recovery(63, 1332))
	var scene := await _open_medical("en")
	var keys: Array = []
	for step in 3:
		if step == 2:
			hero = make_hero(41, "Hurt", recovery(100))
			scene._refresh_state()
			await settle(func() -> bool: return _button(scene).disabled and not scene._refresh.disabled)
			hero = make_hero(41, "Hurt", recovery(63, 1332))
			scene._refresh_state()
			await settle(func() -> bool: return not _button(scene).disabled and not scene._refresh.disabled)
		refusal = {"code": "UNCLEAR"}
		posts.clear()
		await _press(scene)
		keys.append(JSON.parse_string(posts[0].body).operation_id)
	check(keys[0] == keys[1] and keys[1] != keys[2], "the same payment keeps its key, a new loss gets a new one: " + str(keys))
	# The question on screen is not replaced while HP returns.
	_button(scene).pressed.emit()
	var revision: int = scene._revision
	scene._on_recovery_timer()
	check(scene._confirm.visible and scene._revision == revision and scene._recovery_timer.time_left > 0.0, "an open question keeps its price")
	scene._confirm.hide()
	scene._confirm.canceled.emit()
	hero.hp_recovery = recovery(64, 1296)
	scene._on_recovery_timer()
	check(await settle(func() -> bool: return "36 gold" in _button(scene).text), "HP is read again by itself and the price falls")
	hero = make_hero(41, "Hurt", {"current_hp": 0, "max_hp": 200, "percent": 0, "full": false, "seconds_to_full": null, "restore_gold": null})
	hero.is_dead = true
	scene._refresh_state()
	check(await settle(func() -> bool: return _button(scene).disabled and not scene._refresh.disabled), "a dead hero cannot buy HP")
	scene.queue_free()
	await get_tree().process_frame

	# Without the rule the free button and its command are unchanged.
	hero = make_hero(41, "Hurt")
	scene = await _open_medical("en")
	check(_button(scene).text == scene.Words.text("restore_hp") and not _button(scene).disabled and scene._note.text == scene.Words.text("medical_note"), "rule off: the free button as before")
	check(scene._state.find_child("MedicalHPRecovery", true, false) == null and scene._recovery_timer.is_stopped(), "rule off: no share, no timer")
	posts.clear()
	await _press(scene)
	check(posts.size() == 1 and posts[0].path == "/heroes/41/heal" and posts[0].body in ["", "{}"], "rule off: the free command as before: " + str(posts))
	check(scene._status.text == scene.Words.text("operation_confirmed"), "rule off: the same confirmation")
	scene.queue_free()
	await get_tree().process_frame


func _press(scene: Control) -> void:
	_button(scene).pressed.emit()
	check(scene._confirm.visible, "the player is asked first")
	scene._confirm.hide()
	scene._confirm.confirmed.emit()
	await settle(func() -> bool: return not scene._pending and not scene._refresh.disabled)


# ── Bets ────────────────────────────────────────────────────────────────────

func _betting() -> void:
	var words := {"en": "Bets are closed: a hero in this battle starts with less than 100% HP.",
		"uk": "Ставки закрито: у цьому бою є герой, який починає не зі 100% здоров’я.",
		"pl": "Zakłady zamknięte: w tej walce jest bohater, który zaczyna z mniej niż 100% PŻ."}
	var offer := {"id": 5, "market_type": "pvp_outcome", "state": "OPEN", "reason": null, "deadline": "2099-01-01T00:00:00", "odds": {"a": "1.8000", "b": "1.8000", "draw": "3.0000"},
		"odds_version": "v1", "limits": {"min_stake": 1, "max_stake": 1000, "account_liability": 5000, "market_payout": 50000}}
	var open := {"available_balance": "1000.00", "can_bet": true, "disabled_reason": null, "offers": [offer]}
	var closed := open.duplicate(true)
	closed.merge({"can_bet": false, "disabled_reason": "HERO_HP_NOT_FULL"}, true)
	closed.offers[0].merge({"state": "VOID", "reason": "HERO_HP_NOT_FULL"}, true)
	for language: String in LANGUAGES:
		Text.locale = language
		var panel: BettingPanel = BettingPanel.new()
		add_child(panel)
		matches = [{"job_id": "job-1", "room_id": 1, "mode": "one_v_one", "state": "QUEUED", "disabled_reason": "HERO_HP_NOT_FULL"}]
		quote = closed
		await panel.refresh()
		check(panel._closed.visible and panel._closed.text == words[language] and panel._closed.get_index() == panel._matches.get_index() + 1, language + ": the reason for closed bets stands under the battle: " + panel._closed.text)
		check(panel._confirm.disabled and panel._confirm.tooltip_text == words[language], language + ": the button is off and says why")
		panel._request = {"offer_id": 5}
		quote = open
		refusal = {"code": "HERO_HP_NOT_FULL"}
		await panel._send()
		quote = closed
		await panel.refresh()
		check("HERO_HP" not in panel._status.text, language + ": a refused bet names no code")
		# A battle that still takes bets is offered first.
		matches.append({"job_id": "job-2", "room_id": 2, "mode": "one_v_one", "state": "QUEUED"})
		panel._job_id = "gone"
		quote = open
		await panel.refresh()
		check(panel._job_id == "job-2" and panel._status.text.is_empty() and not panel._closed.visible and not panel._confirm.disabled, language + ": an open battle is chosen before a closed one")
		quote = open.duplicate(true)
		quote.merge({"can_bet": false, "disabled_reason": "PARTICIPANT_CANNOT_BET"}, true)
		await panel.refresh()
		check(panel._status.text != "" and not panel._closed.visible and panel._confirm.disabled, language + ": the participant's reason as before")
		panel.queue_free()
		await get_tree().process_frame


# ── Arena lobby and room ────────────────────────────────────────────────────

func _arena(script: Script) -> Node:
	var arena: Node = load("res://scenes/arena/ArenaScene.tscn").instantiate()
	arena.set_script(script)
	add_child(arena)
	arena._lobby._polling = true
	return arena


func _lobby() -> void:
	for language: String in LANGUAGES:
		Text.locale = language
		var arena := _arena(RosterProbe)
		await get_tree().process_frame
		arena._apply_arena_roster({"ok": true, "roster": [make_hero(41, "Whole", recovery(100)), make_hero(42, "Hurt", recovery(63, 1332)), make_hero(43, "Weak", recovery(10, 3240))]})
		arena._set_state(arena.ArenaState.ROOM_LIST)
		var lobby: Node = arena._lobby
		check(lobby.hero_list.get_item_text(0).ends_with(HeroHp.text("value") % 100) and lobby.hero_list.get_item_text(1).ends_with(HeroHp.text("value") % 63), language + ": every hero's HP is in the list")
		check(not lobby.hp_warning.visible, language + ": no warning before a choice")
		lobby._select_hero(0)
		check(not lobby.hp_warning.visible, language + ": no warning at full HP")
		lobby._select_hero(1)
		check(lobby.hp_warning.visible and "Hurt — 63%" in lobby.hp_warning.text and "Whole" not in lobby.hp_warning.text, language + ": the warning before the search: " + lobby.hp_warning.text)
		check(not lobby.find_button.disabled, language + ": the battle is still allowed")
		lobby.set_mode("five_v_five")
		for index in 3:
			lobby._select_team_member(index, true)
		check("Hurt — 63%" in lobby.hp_warning.text and "Weak — 10%" in lobby.hp_warning.text and "Whole" not in lobby.hp_warning.text, language + ": one warning for the team")
		check(arena._healing_timer.time_left > 0.0 and arena._healing_timer.time_left <= 60.0, language + ": HP on screen is read again")
		arena._on_healing_timer()
		check(arena.asked == 1, language + ": the timer asks the server")
		arena._apply_arena_roster({"ok": true, "roster": [make_hero(41, "Whole", recovery(100))]})
		check(arena._healing_timer.is_stopped() and not lobby.hp_warning.visible, language + ": everybody is whole, nothing is asked")
		# Without the rule: the old list, no warning, no questions.
		arena._apply_arena_roster({"ok": true, "roster": [make_hero(41, "Whole"), make_hero(42, "Hurt")]})
		lobby.set_mode("one_v_one")
		lobby._select_hero(1)
		check(not "%" in lobby.hero_list.get_item_text(1) and not lobby.hp_warning.visible and arena._healing_timer.is_stopped(), language + ": rule off, the list as before")
		arena.queue_free()
		await get_tree().process_frame
	check(true, "lobby done")


func _shown_bar(board: Node, chip: String) -> ColorRect:
	var button := board.find_child(chip, true, false)
	var bar: ColorRect = button.get_node("HpBar") if button else null
	return bar if bar and bar.visible else null


func _board() -> void:
	for language: String in LANGUAGES:
		Text.locale = language
		var board: VBoxContainer = Board.new()
		add_child(board)
		var rival := make_hero(51, "Rival", {"current_hp": 80, "max_hp": 200, "percent": 40, "full": false}, 8)
		var room := {"id": 3, "status": "waiting", "team_a_ids": [7], "team_b_ids": [8], "team_a_hero_ids": [], "team_b_hero_ids": [51],
			"team_a_heroes": [], "team_b_heroes": [rival], "ready_a": [], "ready_b": [], "chosen_hero_id": 0}
		board.render(room, [make_hero(41, "Whole", recovery(100)), make_hero(42, "Hurt", recovery(63, 1332))], 7, "one_v_one")
		check(not board._hp_warning.visible, language + ": the rival's HP is no warning for me")
		check(is_equal_approx(_shown_bar(board, "Roster_a_42").get_node("Fill").anchor_right, 0.63) and is_equal_approx(_shown_bar(board, "Roster_b_51").get_node("Fill").anchor_right, 0.4), language + ": both sides see the HP bars")
		var inspector: Label = board._inspectors["b"].find_child("InspectorHp", true, false)
		check(inspector.visible and inspector.text == HeroHp.text("value") % 40, language + ": the rival's HP without a timer: " + inspector.text)
		room.chosen_hero_id = 42
		board.render(room, [make_hero(41, "Whole", recovery(100)), make_hero(42, "Hurt", recovery(63, 1332))], 7, "one_v_one")
		check(board._hp_warning.visible and "Hurt — 63%" in board._hp_warning.text, language + ": the warning for the chosen hero")
		# HP moves with every answer. The buttons must stay the same objects.
		var chip := board.find_child("Roster_a_42", true, false)
		board.render(room, [make_hero(41, "Whole", recovery(100)), make_hero(42, "Hurt", recovery(64, 1296))], 7, "one_v_one")
		check(is_instance_valid(chip) and board.find_child("Roster_a_42", true, false) == chip and not chip.is_queued_for_deletion(), language + ": returning HP does not replace the buttons")
		check("Hurt — 64%" in board._hp_warning.text and is_equal_approx(_shown_bar(board, "Roster_a_42").get_node("Fill").anchor_right, 0.64), language + ": the new HP is shown in place")
		board.render(room, [make_hero(41, "Whole", recovery(100)), make_hero(42, "Hurt", recovery(100))], 7, "one_v_one")
		check(not board._hp_warning.visible, language + ": the warning ends at full HP")
		# Without the rule: no bars, no HP line, no warning; plain HP still redraws as before.
		var plain := make_hero(51, "Rival", null, 8)
		room.team_b_heroes = [plain]
		board.render(room, [make_hero(42, "Hurt")], 7, "one_v_one")
		check(_shown_bar(board, "Roster_a_42") == null and not board._hp_warning.visible and not board._inspectors["b"].find_child("InspectorHp", true, false).visible, language + ": rule off, the board as before")
		board.queue_free()
		var planning: Node = Planning.new()
		add_child(planning)
		planning._owner_user = 7
		planning.room_id = 3
		planning.saving = true # No order options are asked for.
		planning.apply_planning({"room": {"id": 3}, "allied_heroes": [make_hero(42, "Hurt", recovery(63, 1332)), make_hero(43, "Old")]})
		check(planning.hero_list.get_item_text(0) == "Hurt · " + HeroHp.text("value") % 63 and planning.hero_list.get_item_text(1) == "Old · " + Text.text("arena_hp_value", {"hp": 200}), language + ": HP beside the orders: " + planning.hero_list.get_item_text(0))
		planning.queue_free()
		await get_tree().process_frame


# ── Raid lobby ──────────────────────────────────────────────────────────────

func _raid() -> void:
	for language: String in LANGUAGES:
		Text.locale = language
		var arena := _arena(RosterProbe)
		await get_tree().process_frame
		# The hero list was read before the last battle; the Arena knows the present HP.
		HeroManager._heroes = [make_hero(41, "Whole"), make_hero(42, "Hurt", recovery(100)), make_hero(43, "Weak", recovery(100))]
		arena._apply_arena_roster({"ok": true, "roster": [make_hero(41, "Whole", recovery(100)), make_hero(42, "Hurt", recovery(63, 1332)), make_hero(43, "Weak", recovery(10, 3240))]})
		arena._raid_active = true
		var member := {"id": "p", "user_id": 7, "hero_id": 43, "participant_state": "ACTIVE", "is_ready": false, "readiness_state_version": 1, "hero": make_hero(43, "Weak", recovery(10, 3240))}
		var room := {"id": "11111111-1111-4111-8111-111111111111", "state": "PREPARING", "participants": [member], "raid_leader_user_id": 7, "is_active_challenge": true, "queue_status": "NONE", "boss": {"name": "Boss"}}
		arena._render_raid_room_state("ROOM_LOBBY", room)
		var surface: Node = arena._raid_surface
		var reserve: Button = surface.find_child("RaidReserveHero_42", true, false)
		check(reserve != null and reserve.text == "63% Hurt / " + Text.text("raid_reserve") and "Hurt — 63%" in reserve.tooltip_text and not reserve.disabled, language + ": the raid button names the HP: " + (reserve.text if reserve else "none"))
		var warning: Label = surface.find_child("BoardHpWarning", true, false)
		check(warning.visible and "Weak — 10%" in warning.text and "Hurt" not in warning.text, language + ": the raid warning: " + warning.text)
		check(is_equal_approx(_shown_bar(surface, "Roster_b_42").get_node("Fill").anchor_right, 0.63), language + ": the raid board shows the present HP too")
		# After the lock the HP is fixed, and the text says so.
		var locked := room.duplicate(true)
		locked.merge({"state": "LOCKED", "lock_id": "lock"}, true)
		locked.participants[0].hero.hp_recovery.merge({"seconds_to_full": null, "restore_gold": null}, true)
		arena._clear_raid_surface()
		await get_tree().process_frame
		arena._render_raid_room_state("LOCKED", locked)
		warning = arena._raid_surface.find_child("BoardHpWarning", true, false)
		check(warning.visible and warning.text == HeroHp.text("warning_fixed") % "Weak — 10%", language + ": the locked roster: " + warning.text)
		arena._refresh_kept_hp()
		check(arena.asked == 1, language + ": HP is read again for the raid")
		# Without the rule.
		HeroManager._heroes = [make_hero(42, "Hurt"), make_hero(43, "Weak")]
		arena._apply_arena_roster({"ok": true, "roster": [make_hero(42, "Hurt"), make_hero(43, "Weak")]})
		room.participants[0].hero = make_hero(43, "Weak")
		arena._clear_raid_surface()
		await get_tree().process_frame
		arena._render_raid_room_state("ROOM_LOBBY", room)
		reserve = arena._raid_surface.find_child("RaidReserveHero_42", true, false)
		check(reserve.text == Text.text("raid_reserve") + " Hurt" and not arena._raid_surface.find_child("BoardHpWarning", true, false).visible, language + ": rule off, the raid lobby as before")
		arena._refresh_kept_hp()
		check(arena.asked == 1, language + ": rule off, nothing more is asked")
		arena.queue_free()
		await get_tree().process_frame
