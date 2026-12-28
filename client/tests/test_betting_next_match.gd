extends Node
## The real betting panel and network code against a small local server.
## A finished battle leaves the server's list; the panel must move on by itself.
const BettingPanel := preload("res://scripts/arena/BettingPanel.gd")
var checks := 0
var failures: Array[String] = []
var server := TCPServer.new()
var clients: Array[Dictionary] = []
var battles: Array[Dictionary] = [] # What /scheduled lists now.
var posts: Array[Dictionary] = []
var down := false # Every connection is dropped without an answer.
var lose_ticket := false # The ticket arrives, the answer to it does not.
var panel: BettingPanel


func _ready() -> void:
	_run.call_deferred()


func _check(value: bool, label: String) -> void:
	checks += 1
	if not value:
		failures.append(label)
		push_error(label)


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
		for line in text.left(head).split("\r\n"):
			if line.to_lower().begins_with("content-length:"):
				length = int(line.get_slice(":", 1))
		if client.data.size() < head + 4 + length:
			continue
		client.done = true
		var first := text.get_slice("\r\n", 0).split(" ")
		var answer := _answer(first[0], first[1], text.substr(head + 4))
		if first[0] == "POST" and lose_ticket:
			peer.disconnect_from_host()
			continue
		var body := JSON.stringify(answer).to_utf8_buffer()
		peer.put_data(("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\nConnection: close\r\n\r\n" % body.size()).to_utf8_buffer())
		peer.put_data(body)


func _answer(method: String, path: String, body: String) -> Dictionary:
	if method == "POST" and path == "/betting/fixed/tickets":
		posts.append(JSON.parse_string(body))
		return {"id": posts.size(), "locked_odds": "1.8000", "state": "RESERVED"}
	if path == "/betting/fixed/scheduled":
		return {"matches": battles}
	if path.begins_with("/betting/fixed/jobs/"):
		var job := path.get_file()
		var state := "COMPLETED" # The server still answers for a finished battle.
		for battle in battles:
			if battle.job_id == job:
				state = battle.state
		var offer := {"id": int(job.trim_prefix("job-")) * 10, "market_type": "pvp_outcome", "state": "OPEN" if state == "QUEUED" else "SETTLED" if state == "COMPLETED" else "CLOSED", "deadline": "2099-01-01T00:00:00", "odds": {"a": "1.8000", "b": "1.8000", "draw": "3.0000"}, "odds_version": "v1", "limits": {"min_stake": 1, "max_stake": 1000, "account_liability": 5000, "market_payout": 50000}}
		return {"available_balance": "1000.00", "can_bet": state == "QUEUED", "disabled_reason": null, "offers": [offer]}
	return {"tickets": []}


func _battle(number: int, state := "QUEUED") -> Dictionary:
	return {"job_id": "job-%d" % number, "room_id": number, "mode": "one_v_one", "state": state}


func _on(number: int) -> bool:
	return panel._job_id == "job-%d" % number and panel._room_id == number \
		and panel._matches.selected >= 0 and panel._matches.get_item_metadata(panel._matches.selected).job_id == panel._job_id \
		and panel._offers.size() == 1 and int(panel._offers[0].id) == number * 10


func _last_offer() -> int:
	return int(posts[-1].get("offer_id", 0)) if not posts.is_empty() else 0


func _bet() -> void:
	if panel._confirm.disabled:
		return
	panel._review()
	for dialog in panel.find_children("*", "ConfirmationDialog", true, false):
		dialog.queue_free()
	await panel._send()


func _run() -> void:
	_check(server.listen(0, "127.0.0.1") == OK, "local server listens")
	ServerConfig._ip = "127.0.0.1"
	ServerConfig._http_port = server.get_local_port()
	ServerConfig._use_https = false
	AppState.store_tokens("betting-token", "betting-refresh")
	AppState.set_user({"id": 71, "balance": "1000.00", "reserved": "0.00"})
	NetworkManager._auth_state = "authenticated"
	panel = BettingPanel.new()
	add_child(panel)

	battles = [_battle(1)]
	await panel.refresh()
	_check(_on(1) and not panel._confirm.disabled, "first battle: the bet button works")
	await _bet()
	_check(posts.size() == 1 and _last_offer() == 10, "first battle: one ticket for its own offer")

	battles = [_battle(2)]
	await panel.refresh()
	_check(_on(2) and not panel._confirm.disabled, "first battle ended: the panel is on the second and the button works")
	await _bet()
	_check(posts.size() == 2 and _last_offer() == 20, "second battle: one ticket for its own offer")

	# The connection is gone while the second battle ends.
	battles = [_battle(2, "RUNNING")]
	await panel.refresh()
	_check(_on(2) and panel._confirm.disabled, "a running battle stays on screen and takes no bets")
	down = true
	battles = [_battle(3)]
	await panel.refresh()
	_check(panel._job_id == "job-2" and panel._confirm.disabled, "no connection: nothing is guessed and no bet is offered")
	down = false
	await panel.refresh()
	_check(_on(3) and not panel._confirm.disabled, "connection is back: the panel is on the third battle and the button works")

	# The answer to a bet is lost and the battle ends before the player retries.
	lose_ticket = true
	await _bet()
	lose_ticket = false
	var sent := posts.size()
	battles = [_battle(4, "RUNNING"), _battle(5)]
	await panel.refresh()
	_check(_on(5) and not panel._confirm.disabled, "the next battle that still takes bets is chosen before a running one")
	_check(sent == 3 and posts.size() == 3, "the unanswered bet is not sent again by the game")
	await _bet()
	_check(posts.size() == 4 and _last_offer() == 50 and posts[-1].request_key != posts[2].request_key, "a bet on the next battle is a new bet with its own key")

	# The player's own choice is kept for as long as that battle is listed.
	panel._matches.select(0)
	panel._matches.item_selected.emit(0)
	while panel._loading:
		await get_tree().process_frame
	await panel.refresh()
	_check(_on(4), "the player's choice of a listed battle is kept")

	battles = []
	await panel.refresh()
	_check(panel._job_id == "" and panel._room_id == 0 and panel._confirm.disabled and panel._offers.is_empty() and panel._quote.text == "" and panel._status.text != "", "no battles: no old quote, no bet, a clear message")
	battles = [_battle(6)]
	await panel.refresh()
	_check(_on(6) and not panel._confirm.disabled, "a battle after an empty list: the button works again")
	_check(posts.size() == 4, "the game never sent a bet by itself")

	panel.queue_free()
	NetworkManager._auth_state = "recovering"
	await get_tree().create_timer(0.3).timeout
	server.stop()
	print("[BettingNextMatch] checks=%d failures=%s" % [checks, failures])
	get_tree().quit(0 if failures.is_empty() else 1)
