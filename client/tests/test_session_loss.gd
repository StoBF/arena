extends Node
## A lost login ends once: one message, the login page, no further requests.
## A refused action (403) or a lost connection never ends it. The server is replaced.
const AuthText := preload("res://scenes/auth/AuthText.gd")
const ENDED := "Your login has ended. Sign in again: your rooms and battles are kept."

class FakeNetwork extends "res://autoload/NetworkManager.gd":
	var sent: Array[String] = []
	var refresh_status := 200
	var status := 401
	var states: Array[String] = []
	func _ready() -> void:
		AppState.tokens_changed.connect(_on_tokens_changed)
		session_recovery_changed.connect(func(state: String, _message: String) -> void: states.append(state))
	func _dispatch_json(_method: String, path: String, _body: Dictionary = {}, _headers: PackedStringArray = PackedStringArray()) -> Dictionary:
		sent.append(path)
		await get_tree().process_frame
		if path == ApiRoutes.AUTH_REFRESH:
			return {"ok": refresh_status == 200, "_status_code": refresh_status, "access_token": "renewed"}
		return {"ok": status == 200, "_status_code": status}
	func refreshes() -> int:
		return sent.count(ApiRoutes.AUTH_REFRESH)

var failures := 0
var checks := 0

func check(value: bool, label: String) -> void:
	checks += 1
	if not value:
		failures += 1
		push_error("[SessionLoss] " + label)

func fresh(changes: Dictionary = {}) -> FakeNetwork:
	AppState.clear_tokens()
	AppState.store_tokens("expired", "credential")
	var network := FakeNetwork.new()
	add_child(network)
	for key: String in changes:
		network.set(key, changes[key])
	return network

func _ready() -> void:
	_run.call_deferred()

func _run() -> void:
	# Both tokens are refused: many callers, one attempt, one announcement.
	var network := fresh({"refresh_status": 401})
	var done: Array = []
	for index in 6:
		(func() -> void: done.append(await network.get_json("/heroes/"))).call()
	while done.size() < 6:
		await get_tree().process_frame
	for index in 5:
		await network.get_json("/battle/room/1")
	check(network.refreshes() == 1, "one refresh for all refused requests")
	check(network.states.count("sign_in_required") == 1, "sign-in is announced once, got %s" % str(network.states))
	check(not AppState.is_logged_in() and AppState.refresh_token() == "", "both tokens are erased")

	# A late signal of the ended login arrives while the player is signing in.
	var epoch := AppState.session_epoch()
	await network.refresh_auth_tokens()
	check(AppState.session_epoch() == epoch, "a late signal does not disturb the login in progress")
	network.free()

	# 403 is a refusal, not the end of the login.
	network = fresh({"status": 403})
	var refused: Dictionary = await network.get_json("/battle/room/1")
	check(int(refused._status_code) == 403 and network.refreshes() == 0 and AppState.is_logged_in(), "403 neither renews nor ends the login")
	network.free()
	network = fresh({"refresh_status": 403})
	await network.get_json("/heroes/")
	check(AppState.is_logged_in() and AppState.refresh_token() == "credential", "403 for the renewal keeps the login")
	network.free()
	network = fresh({"refresh_status": 503})
	await network.get_json("/heroes/")

	# The renewal failed for a moment: the game itself tries again later.
	var before := network.refreshes()
	check(network.get("_refresh_retry_after") > Time.get_ticks_msec(), "the next renewal is planned")
	network.refresh_status = 200
	network.set("_refresh_retry_after", Time.get_ticks_msec() + 20)
	await get_tree().create_timer(0.2).timeout
	check(network.refreshes() == before + 1 and network.protected_session_available(), "the renewal resumes without the player")
	network.free()

	# No connection: polling waits longer each time, and any answer ends the wait.
	network = fresh({"status": 0})
	if network.has_method("polling_allowed"):
		var loose: Variant = network  # The older client has none of these members.
		var restored: Array = []
		loose.connection_restored.connect(func() -> void: restored.append(true))
		var pauses: Array[int] = []
		for index in 7:
			await network.get_json("/battle/room/1")
			check(not loose.polling_allowed() and network.protected_session_available(), "polling waits, the login stays")
			var pause: int = loose._offline_until - Time.get_ticks_msec()
			await network.get_json("/battle/room/1")
			check(loose._offline_until - Time.get_ticks_msec() <= pause, "requests of the same moment count once")
			pauses.append(roundi(pause / 1000.0))
			loose._offline_until = Time.get_ticks_msec()
		check(pauses == [1, 2, 4, 8, 15, 15, 15], "the pauses grow, got %s" % str(pauses))
		network.status = 200
		await network.get_json("/battle/room/1")
		await network.get_json("/battle/room/1")
		check(loose.polling_allowed() and restored.size() == 1, "an answer restores polling once")
		check(network.refreshes() == 0 and AppState.is_logged_in(), "a lost connection is not a lost login")
	else:
		check(false, "polling pauses without a connection")
	network.free()
	AppState.clear_tokens()
	await shell()
	AppState.clear_tokens()
	print("[SessionLoss] checks=%d failures=%d" % [checks, failures])
	get_tree().quit(1 if failures else 0)

## The real application shell, page change and login form.
func shell() -> void:
	var main: Node = load("res://scenes/Main.tscn").instantiate()
	UIManager._current_scene_name = ""
	add_child(main)
	NetworkManager._set_auth_state("authenticated", "")
	AppState.store_tokens("access", "credential")
	UIManager.navigate_to("Settings")
	NetworkManager._set_auth_state("recovering", "wait")
	check(UIManager._current_scene_name == "Settings" and main._session_banner.visible, "a renewal in progress keeps the page")
	AppState.clear_tokens()
	NetworkManager._set_auth_state("sign_in_required", "ended")
	await get_tree().process_frame
	await get_tree().process_frame
	check(UIManager._current_scene_name == "Login", "a lost login opens the login page")
	check(not main._session_banner.visible, "there is no second message")
	var form := UIManager._current_scene
	if UIManager._current_scene_name == "Login":
		check(form._error_label.text == AuthText.message(ENDED) and form._error_label.text != "", "the login page explains why")
	# A request of the old page that arrives after this must not reopen the form.
	await NetworkManager.get_json("/heroes/")
	await get_tree().process_frame
	check(UIManager._current_scene == form, "the form the player is typing in stays")

	# Signing out by hand is not a lost login.
	NetworkManager._set_auth_state("authenticated", "")
	AppState.store_tokens("access", "credential")
	UIManager.navigate_to("Settings")
	EventBus.logout_requested.emit()
	await NetworkManager.get_json("/heroes/")
	await get_tree().process_frame
	await get_tree().process_frame
	check(UIManager._current_scene_name == "Login" and not main._session_banner.visible, "sign-out opens the login page")
	if UIManager._current_scene_name == "Login":
		check(UIManager._current_scene._error_label.text != AuthText.message(ENDED), "sign-out shows no warning")
	main.queue_free()
	await get_tree().process_frame
