extends Node
## The real top row, betting panel and network code against a small local server.
## The server alone decides the balance; both places must show what it said last.
const BettingPanel := preload("res://scripts/arena/BettingPanel.gd")
const CommandDeck := preload("res://scripts/ui/components/CommandNavigation.gd")
const Board := preload("res://scripts/arena/PreparationBoard.gd")
const Words := preload("res://scripts/ui/experience/ExperienceText.gd")
const ACCOUNT := "/auth/me"
const LATE := "/auth/me?late" # Told apart from the panel's own reads.
var checks := 0
var failures: Array[String] = []
var server := TCPServer.new()
var clients: Array[Dictionary] = []
var accounts := {"first": {"id": 71, "balance": "1000.00", "reserved": "0.00"}, "second": {"id": 72, "balance": "55.00", "reserved": "0.00"}}
var available := {"first": "1000.00", "second": "55.00"}
var tickets := {"first": [], "second": []}
var battles: Array[Dictionary] = []
var requests: Array[String] = []
var down := false # Every connection is dropped without an answer.
var lose_ticket := false # The bet is taken, the answer to it is lost.
var hold := "" # The next answer for this path is written now and sent later.
var held: Array[Dictionary] = []
var unsent := 0 # How many of them are still kept back.
var late_answers := 0
var late_balance := ""
var panel: BettingPanel
var deck: Control


func _ready() -> void:
	_run.call_deferred()


func _check(value: bool, label: String) -> void:
	checks += 1
	if not value:
		failures.append(label)
		push_error("%s | top %s | panel %s" % [label, _top(), _panel_text().replace("\n", " / ")])


func _process(_delta: float) -> void:
	while server.is_connection_available():
		clients.append({"peer": server.take_connection(), "data": PackedByteArray(), "done": false})
	for client in clients:
		var peer: StreamPeerTCP = client.peer
		peer.poll()
		if client.done or peer.get_status() != StreamPeerTCP.STATUS_CONNECTED:
			continue
		if down:
			client.done = true
			peer.disconnect_from_host()
			continue
		var waiting := peer.get_available_bytes()
		if waiting > 0:
			client.data.append_array(peer.get_data(waiting)[1])
		var text: String = client.data.get_string_from_utf8()
		var head := text.find("\r\n\r\n")
		if head < 0:
			continue
		var length := 0
		var player := ""
		for line in text.left(head).split("\r\n"):
			if line.to_lower().begins_with("content-length:"):
				length = int(line.get_slice(":", 1))
			if line.to_lower().begins_with("authorization:"):
				player = line.get_slice("Bearer ", 1).strip_edges()
		if client.data.size() < head + 4 + length:
			continue
		client.done = true
		var first := text.get_slice("\r\n", 0).split(" ")
		requests.append(first[0] + " " + first[1])
		var body := JSON.stringify(_answer(first[0], first[1], player)).to_utf8_buffer()
		if first[0] == "POST" and lose_ticket:
			peer.disconnect_from_host()
		elif first[1] == hold:
			hold = ""
			held.append({"peer": peer, "body": body})
			unsent += 1
		else:
			_send(peer, body)


func _send(peer: StreamPeerTCP, body: PackedByteArray) -> void:
	peer.put_data(("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\nConnection: close\r\n\r\n" % body.size()).to_utf8_buffer())
	peer.put_data(body)


func _release(index: int) -> void:
	_send(held[index].peer, held[index].body)
	unsent -= 1


func _answer(method: String, path: String, player: String) -> Dictionary:
	if path in [ACCOUNT, LATE]:
		return accounts[player]
	if method == "POST" and path == "/betting/fixed/tickets":
		tickets[player].push_front({"id": tickets[player].size() + 5, "stake": 100, "locked_odds": "1.8000", "state": "RESERVED", "payout": null})
		# Deliberately not "balance minus stake": the game must not work it out itself.
		_money(player, "1000.07", "100.05", "900.02")
		return {"id": 5, "locked_odds": "1.8000", "state": "RESERVED"}
	if path == "/betting/fixed/scheduled":
		return {"matches": battles}
	if path.begins_with("/betting/fixed/jobs/"):
		var offer := {"id": 10, "market_type": "pvp_outcome", "state": "OPEN", "deadline": "2099-01-01T00:00:00", "odds": {"a": "1.8000", "b": "1.8000", "draw": "3.0000"}, "odds_version": "v1", "limits": {"min_stake": 1, "max_stake": 1000, "account_liability": 10000, "market_payout": 50000}}
		return {"available_balance": available[player], "can_bet": true, "disabled_reason": null, "offers": [offer]}
	return {"tickets": tickets[player]}


func _money(player: String, balance: String, reserved: String, free: String) -> void:
	accounts[player].balance = balance
	accounts[player].reserved = reserved
	available[player] = free


func _settle(state: String, payout: int, balance: String) -> void:
	tickets.first[0].state = state
	tickets.first[0].payout = payout
	_money("first", balance, "0.00", balance)


func _top() -> String:
	return deck._balance.text.trim_prefix("◈ ") if is_instance_valid(deck) else ""


func _panel_text() -> String:
	var lines := PackedStringArray()
	if is_instance_valid(panel):
		for label: Label in panel._body.find_children("*", "Label", false, false):
			lines.append(label.text)
	return "\n".join(lines)


func _in_panel(balance: String, reserved: String) -> bool:
	return _panel_text().contains(Words.text("reward_current_account") % [balance, reserved])


func _check_both(balance: String, reserved: String, label: String) -> void:
	_check(_top() == balance, label + " (top row)")
	_check(_in_panel(balance, reserved), label + " (panel)")


func _asked(path: String) -> int:
	return requests.count("GET " + path)


func _until(condition: Callable, seconds := 6.0) -> bool:
	var end := Time.get_ticks_msec() + int(seconds * 1000.0)
	while not condition.call():
		if Time.get_ticks_msec() > end:
			return false
		await get_tree().process_frame
	return true


## Until every request has its answer, except the ones held back on purpose.
func _idle() -> void:
	while panel._loading and unsent == 0 or NetworkManager._active_requests.size() > unsent:
		await get_tree().process_frame


func _refresh() -> void:
	await _idle()
	await panel.refresh()
	await _idle()


func _bet() -> void:
	panel._review()
	for dialog in panel.find_children("*", "ConfirmationDialog", true, false):
		dialog.queue_free()
	await panel._send()
	await _idle()


func _sign_in(player: String) -> void:
	AppState.store_tokens(player, player + "-refresh")
	AppState.consume_authenticated_me_response(await NetworkManager.get_json(ACCOUNT))


func _open_panel() -> void:
	panel = BettingPanel.new()
	add_child(panel)
	panel._toggle.button_pressed = true
	await _refresh()


func _run() -> void:
	_check(server.listen(0, "127.0.0.1") == OK, "local server listens")
	ServerConfig._ip = "127.0.0.1"
	ServerConfig._http_port = server.get_local_port()
	ServerConfig._use_https = false
	NetworkManager._auth_state = "authenticated"
	deck = CommandDeck.new()
	add_child(deck)
	battles = [{"job_id": "job-5", "room_id": 5, "mode": "one_v_one", "state": "QUEUED"}]
	await _sign_in("first")
	await _open_panel()
	_check_both("1000.00", "0.00", "before the bet: the top row and the panel show one balance")

	# A loss, then a win.
	await _bet()
	_check_both("1000.07", "100.05", "bet accepted: both show the server's balance and held coins")
	_check(panel._quote.text.contains("900.02"), "bet accepted: the server's available coins are shown")
	var open_line: String = panel._history.text.get_slice("\n", 1)
	_check(open_line.begins_with("#5 · 100 × 1.8000 ·"), "ticket: whole number and whole stake")
	_check(open_line.ends_with(Board.copy("no payout yet", "виплати ще немає", "jeszcze bez wypłaty")), "ticket without a payout: plain words")
	_settle("LOST", 0, "900.00")
	await _refresh()
	_check_both("900.00", "0.00", "battle lost: the top row follows the panel")
	_check(panel._history.text.get_slice("\n", 1).ends_with("· LOST · 0"), "lost ticket: whole payout")
	await _bet()
	_settle("WON", 180, "980.00")
	battles = []
	await _refresh()
	_check_both("980.00", "0.00", "battle won, no battle left on the list: the top row follows the panel")
	_check(panel._history.text.get_slice("\n", 1).ends_with("· WON · 180"), "won ticket: whole payout")

	# Whole numbers elsewhere in the panel, and a raid without a room number.
	battles = [{"job_id": "job-5", "room_id": 5, "mode": "one_v_one", "state": "QUEUED"}, {"job_id": "job-6", "room_id": null, "mode": "raid", "state": "QUEUED"}]
	await _refresh()
	_check(panel._matches.get_item_text(0).begins_with("#5 ·"), "battle number is whole")
	_check(panel._matches.get_item_text(1).begins_with(Board.copy("Raid", "Рейд", "Rajd") + " ·"), "a raid has a name instead of an empty number")
	_check(panel._rules.text.contains("10000;") and panel._rules.text.contains("50000."), "limits are whole")

	# An answer written before the bet comes back after the newer ones.
	hold = LATE
	NetworkManager.get_json_for_node(LATE, self, "_late_account")
	_check(await _until(func() -> bool: return held.size() == 1), "an old account answer is on its way")
	await _bet()
	_settle("LOST", 0, "880.00")
	await _refresh()
	_check_both("880.00", "0.00", "newer balance is shown while the old answer is late")
	_release(0)
	_check(await _until(func() -> bool: return late_answers == 1), "the late answer has arrived")
	_check(late_balance == "980.00", "the late answer carries the old balance")
	_check_both("880.00", "0.00", "the late answer does not bring the old balance back")

	# The panel's own slow read began before the bet and does not hold it up.
	await _idle()
	hold = ACCOUNT
	panel.refresh()
	_check(await _until(func() -> bool: return held.size() == 2), "the panel waits for a slow account answer")
	_bet()
	await _until(func() -> bool: return _top() == "1000.07")
	_check_both("1000.07", "100.05", "bet accepted during a slow read: both show it at once")
	_check(await _until(func() -> bool: return panel._quote.text.contains("900.02")), "bet accepted during a slow read: the available coins are new too")
	_release(1)
	await get_tree().create_timer(0.3).timeout
	await _idle()
	_check_both("1000.07", "100.05", "the slow answer arrives and changes nothing")
	_settle("LOST", 0, "780.00")
	await _refresh()
	_check_both("780.00", "0.00", "battle lost after the slow read")

	# A slow quote began before the bet: the held coins are shown without it.
	hold = "/betting/fixed/jobs/job-5"
	panel.refresh()
	_check(await _until(func() -> bool: return held.size() == 3), "the panel waits for a slow quote")
	_bet()
	await _until(func() -> bool: return _in_panel("1000.07", "100.05"))
	_check_both("1000.07", "100.05", "bet accepted during a slow quote: the held coins are shown without it")
	_release(2)
	_check(await _until(func() -> bool: return panel._quote.text.contains("900.02")), "the slow quote is followed by a new one")
	await _idle()
	_settle("LOST", 0, "680.00")
	await _refresh()
	_check_both("680.00", "0.00", "battle lost after the slow quote")

	# The server takes a bet, its answer is lost, and the connection is gone.
	var posts := requests.count("POST /betting/fixed/tickets")
	lose_ticket = true
	await _bet()
	_check_both("1000.07", "100.05", "answer to the bet is lost: the held coins are still shown")
	lose_ticket = false
	down = true
	_settle("WON", 180, "960.00")
	await _refresh()
	_check_both("1000.07", "100.05", "no connection: the last known balance stays in both places")
	down = false
	await _until(func() -> bool: return _top() == "960.00", 25.0)
	_check_both("960.00", "0.00", "connection is back: right without any press")
	_check(requests.count("POST /betting/fixed/tickets") == posts + 1, "the bet was sent once")

	# A folded panel follows an open bet; a watched battle keeps its end secret.
	await _bet()
	panel._toggle.button_pressed = false
	_settle("LOST", 0, "860.00")
	_check(await _until(func() -> bool: return _top() == "860.00"), "panel folded away: the top row learns how the battle ended")
	await get_tree().create_timer(0.2).timeout
	var asked := _asked(ACCOUNT)
	await get_tree().create_timer(2.6).timeout
	_check(_asked(ACCOUNT) == asked, "nothing is held any more: the folded panel stops asking")
	panel._toggle.button_pressed = true
	await _refresh()
	await _bet()
	panel.hide()
	await _idle()
	_settle("WON", 180, "940.00")
	asked = _asked(ACCOUNT)
	await get_tree().create_timer(2.6).timeout
	_check(_asked(ACCOUNT) == asked and _top() == "1000.07", "battle being watched: the balance does not give the result away")
	panel.show()
	await _until(func() -> bool: return _top() == "940.00")
	_check_both("940.00", "0.00", "back from the battle: the new balance is shown")

	# Another player signs in while an answer for the first one is on its way.
	hold = LATE
	NetworkManager.get_json_for_node(LATE, self, "_late_account")
	_check(await _until(func() -> bool: return held.size() == 4), "an answer for the first player is on its way")
	panel.queue_free()
	AppState.clear_tokens()
	await _sign_in("second")
	await _open_panel()
	_check_both("55.00", "0.00", "second player: own balance in both places")
	_release(3)
	_check(await _until(func() -> bool: return late_answers == 2), "the first player's answer has arrived")
	await _refresh()
	_check_both("55.00", "0.00", "second player: the first player's answer changes nothing")
	_check(not panel._history.text.contains("#"), "second player: no tickets of the first player")

	panel.queue_free()
	NetworkManager._auth_state = "recovering"
	await get_tree().create_timer(0.3).timeout
	server.stop()
	print("[BettingBalance] checks=%d failures=%s" % [checks, failures])
	get_tree().quit(0 if failures.is_empty() else 1)


func _late_account(me: Dictionary, _context: Dictionary) -> void:
	late_answers += 1
	late_balance = str(me.get("balance", ""))
	AppState.consume_authenticated_me_response(me)
