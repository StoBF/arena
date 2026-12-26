extends Node
## Three independent Godot processes, actual auth, dock and WebSocket transport.
## Test synchronization writes only stage markers and synthetic account IDs.
const Dock := preload("res://scripts/ui/components/GlobalChatDock.gd")
var role := ""
var root_dir := ""
var run_id := ""
var dock: Control
var checks := 0
var failed := false

func _ready() -> void:
	_run.call_deferred()

func marker(name: String, value: String = "1") -> void:
	var file := FileAccess.open(root_dir.path_join(name + ".txt"), FileAccess.WRITE)
	file.store_string(value)

func wait_for(condition: Callable, description: String, seconds: float = 240.0) -> bool:
	var limit: int = Time.get_ticks_msec() + int(seconds * 1000.0)
	while Time.get_ticks_msec() < limit:
		if condition.call():
			checks += 1
			return true
		await get_tree().create_timer(0.1).timeout
	failed = true
	push_error("[ContactLiveTest] " + role + " failed: " + description)
	return false

func exists(name: String) -> bool:
	return FileAccess.file_exists(root_dir.path_join(name + ".txt"))

func read_id(name: String) -> int:
	return int(FileAccess.get_file_as_string(root_dir.path_join(name + ".txt")))

func _run() -> void:
	role = OS.get_environment("CONTACT_TEST_ROLE")
	root_dir = OS.get_environment("CONTACT_TEST_DIR")
	run_id = OS.get_environment("CONTACT_TEST_RUN")
	var nickname: String = "ct" + run_id + role
	var password := OS.get_environment("CONTACT_TEST_PASSWORD")
	if password.is_empty():
		push_error("[ContactLiveTest] missing ephemeral test credential")
		get_tree().quit(1)
		return
	var account: Dictionary = await NetworkManager.post_json("/auth/register", {"email": nickname + "@example.com", "nickname": nickname, "password": password})
	if not account.get("ok", false):
		push_error("[ContactLiveTest] registration failed " + str(account.get("_status_code", 0)))
		get_tree().quit(1)
		return
	var auth: Dictionary = await NetworkManager.post_json("/auth/login", {"login": nickname, "password": password})
	if not auth.get("ok", false):
		push_error("[ContactLiveTest] login failed " + str(auth.get("_status_code", 0)))
		get_tree().quit(1)
		return
	AppState.store_tokens(str(auth.access_token), str(auth.refresh_token), true)
	AppState.set_user(account)
	dock = Dock.new()
	dock.chat_manager = ChatManager
	add_child(dock)
	if not await wait_for(func() -> bool: return ChatManager.is_connected_to_chat() and str(ChatManager.get("_live_ticket")) != "" and not dock.binding._history_loading, "live connection and initial history"):
		get_tree().quit(1)
		return
	if role == "A":
		dock.binding._set_preference("all", AppState.session_epoch())
		await wait_for(func() -> bool: return dock.binding._contact_preference == "all", "contact preference PUT")
		dock.binding._set_preference("requests", AppState.session_epoch())
		await wait_for(func() -> bool: return dock.binding._contact_preference == "requests", "restore request preference")
	marker(role + "_online", str(AppState.user_id()))
	if not await wait_for(func() -> bool: return exists("A_online") and exists("B_online") and exists("C_online"), "all clients online"):
		get_tree().quit(1)
		return
	if role == "A":
		dock.input.text = "Fictional public hello"
		marker("public_send_started")
		dock._send_message()
		await wait_for(func() -> bool: return ChatManager.get("_send_pending").is_empty(), "public receipt")
		marker("public_sent")
		await wait_for(func() -> bool: return not dock.binding._requests.is_empty(), "request in dock")
		if not dock.binding._requests.is_empty():
			dock.binding._select_request(0)
			dock.binding._request_action(1)
			await wait_for(func() -> bool: return dock.binding._channel == "private" and dock.binding._recipient_id == read_id("B_online"), "accept opens sender")
			await wait_for(func() -> bool: return ChatManager.is_connected_to_chat() and not dock.binding._history_loading, "private connection and history")
			marker("accepted")
			dock.input.text = "Fictional private reply"
			marker("private_send_started")
			dock._send_message()
			await wait_for(func() -> bool: return dock.binding._contact_send.is_empty() and ChatManager.get("_send_pending").is_empty(), "private reply receipt")
			marker("reply_sent")
		await wait_for(func() -> bool: return exists("mention_sent"), "public mention sent")
	elif role == "B":
		await wait_for(func() -> bool: return exists("public_sent"), "public stage")
		await wait_for(func() -> bool: return dock.binding._contacts.has(read_id("A_online")), "public author received")
		marker("public_received")
		dock.input.text = "public draft preserved"
		dock.binding._on_author_clicked({"kind": "contact", "id": read_id("A_online"), "name": "ct" + run_id + "A"})
		dock.binding._on_contact_action(1)
		await wait_for(func() -> bool: return ChatManager.is_connected_to_chat() and not dock.binding._history_loading, "private connection and history")
		dock.input.text = "Fictional request preview"
		dock._send_message()
		await wait_for(func() -> bool: return dock.binding._contact_send.is_empty(), "request receipt")
		await wait_for(func() -> bool: return exists("accepted") and exists("reply_sent"), "accepted and replied")
		await wait_for(func() -> bool: return dock.messages.get_parsed_text().contains("Fictional private reply"), "private reply delivered")
		marker("private_received")
		dock.binding._close_private.pressed.emit()
		await wait_for(func() -> bool: return ChatManager.is_connected_to_chat() and not dock.binding._history_loading, "public reconnection and history")
		if dock.input.text != "public draft preserved":
			failed = true
			push_error("[ContactLiveTest] public draft was not restored")
		dock.binding._contact_menu.clear()
		dock.input.text = "/w @ct" + run_id + "A"
		dock._send_message()
		await wait_for(func() -> bool: return dock.binding._contact_menu.item_count > 0, "command recipient suggestions")
		dock.binding._on_contact_action(1000000 + read_id("A_online"))
		await wait_for(func() -> bool: return dock.binding._channel == "private" and ChatManager.is_connected_to_chat() and not dock.binding._history_loading, "command private composer")
		dock.input.text = "Fictional command private"
		dock._send_message()
		await wait_for(func() -> bool: return dock.binding._contact_send.is_empty() and ChatManager.get("_send_pending").is_empty(), "command private receipt")
		dock.binding._close_private.pressed.emit()
		await wait_for(func() -> bool: return ChatManager.is_connected_to_chat() and not dock.binding._history_loading, "public reconnection after command")
		dock.input.text = "@ct" + run_id + "A fictional public mention"
		dock._send_message()
		await wait_for(func() -> bool: return ChatManager.get("_send_pending").is_empty(), "public mention receipt")
		marker("mention_sent")
	else:
		await wait_for(func() -> bool: return exists("mention_sent"), "public mention stage")
		await wait_for(func() -> bool: return dock.messages.get_parsed_text().contains("fictional public mention"), "public mention delivered")
		if not dock.binding._requests.is_empty() or dock.messages.get_parsed_text().contains("Fictional private") or dock.messages.get_parsed_text().contains("Fictional request"):
			failed = true
			push_error("[ContactLiveTest] third client saw private data")
	marker(role + "_done")
	await wait_for(func() -> bool: return exists("A_done") and exists("B_done") and exists("C_done"), "all clients finished")
	await _completion_scenarios(password)
	print("[ContactLiveTest] role=%s checks=%d failed=%s" % [role, checks, str(failed)])
	ChatManager.set_process(false)
	ChatManager.disconnect_current()
	AppState.clear_tokens()
	get_tree().quit(1 if failed else 0)


func _completion_scenarios(password: String) -> void:
	# A and B publish while C is online, then disconnect their live sockets.
	# Requests are submitted while their chat clients are offline.
	if role in ["A", "B"]:
		if dock.binding._channel != "general":
			dock.binding.switch_channel("general")
		await wait_for(func() -> bool: return ChatManager.is_connected_to_chat() and not dock.binding._history_loading, "completion public connection")
		dock.input.text = "fictional completion discovery " + role
		dock._send_message()
		await wait_for(func() -> bool: return ChatManager.get("_send_pending").is_empty(), "completion public receipt")
		marker(role + "_discovery")
		await wait_for(func() -> bool: return exists("C_discovered"), "C saw both authors")
		dock.binding._contact_poll = 99999.0
		ChatManager.disconnect_current()
		marker(role + "_offline")
		await wait_for(func() -> bool: return exists(role + "_request_sent"), "request sent while offline")
		ChatManager.connect_channel("general")
		dock.binding._contact_poll = 0.0
		await wait_for(func() -> bool: return ChatManager.is_connected_to_chat() and not dock.binding._requests.is_empty(), "reconnect and offline request")
		var request: Dictionary = dock.binding._requests[0]
		if int(request.get("sender_id", 0)) != read_id("C_online"):
			failed = true
			push_error("[ContactLiveTest] unexpected request sender")
		dock.binding._select_request(0)
		dock.binding._request_action(2 if role == "A" else 3)
		await wait_for(func() -> bool: return dock.binding._requests.is_empty(), "decline or block persisted")
		marker(role + "_resolved")
		await wait_for(func() -> bool: return exists("C_completion_done"), "completion finished")
	else:
		await wait_for(func() -> bool: return exists("A_discovery") and exists("B_discovery") and dock.binding._contacts.has(read_id("A_online")) and dock.binding._contacts.has(read_id("B_online")), "both public authors discovered")
		marker("C_discovered")
		await wait_for(func() -> bool: return exists("A_offline") and exists("B_offline"), "recipients offline")
		for recipient in ["A", "B"]:
			if dock.binding._channel != "general":
				dock.binding.switch_channel("general")
			await wait_for(func() -> bool: return ChatManager.is_connected_to_chat() and not dock.binding._history_loading, "sender public connection")
			dock.input.grab_focus()
			dock.input.text = "/w @ct" + run_id + recipient
			dock.input.text_changed.emit(dock.input.text)
			await wait_for(func() -> bool: return dock.binding._suggest_panel.visible, "visible suggestions while typing")
			if not dock.input.has_focus() or int(dock.binding._suggest_items[0].get("id", 0)) != read_id(recipient + "_online"):
				failed = true
				push_error("[ContactLiveTest] typing suggestions or focus mismatch")
			dock.binding._choose_suggestion(0)
			await wait_for(func() -> bool: return dock.binding._channel == "private" and ChatManager.is_connected_to_chat() and not dock.binding._history_loading, "suggestion private composer")
			dock.input.text = "fictional offline request " + recipient
			dock._send_message()
			await wait_for(func() -> bool: return dock.binding._contact_send.is_empty(), "offline request confirmed")
			marker(recipient + "_request_sent")
			await wait_for(func() -> bool: return exists(recipient + "_resolved"), "recipient resolved request")
		var rejected: Dictionary = await NetworkManager.post_json("/chat/contact-requests", {"recipient_id": read_id("B_online"), "preview": "fictional blocked retry", "nonce": "00000000-0000-4000-8000-000000000002", "session": str(ChatManager.get("_live_ticket"))})
		if rejected.get("ok", false):
			failed = true
			push_error("[ContactLiveTest] blocked sender could contact recipient")
		AppState.clear_tokens()
		if not dock.binding._contacts.is_empty() or not dock.binding._requests.is_empty() or not ChatManager.get("_live_cache").is_empty():
			failed = true
			push_error("[ContactLiveTest] account logout retained chat state")
		var nickname: String = "ct" + run_id + "D"
		var account: Dictionary = await NetworkManager.post_json("/auth/register", {"email": nickname + "@example.com", "nickname": nickname, "password": password})
		var auth: Dictionary = await NetworkManager.post_json("/auth/login", {"login": nickname, "password": password})
		if not account.get("ok", false) or not auth.get("ok", false):
			failed = true
			push_error("[ContactLiveTest] second account login failed")
		else:
			AppState.store_tokens(str(auth.access_token), str(auth.refresh_token), true)
			AppState.set_user(account)
			await wait_for(func() -> bool: return ChatManager.is_connected_to_chat() and not dock.binding._history_loading, "second account connected")
			if not dock.binding._requests.is_empty() or dock.messages.get_parsed_text().contains("fictional offline request"):
				failed = true
				push_error("[ContactLiveTest] second account saw prior private state")
		marker("C_completion_done")
