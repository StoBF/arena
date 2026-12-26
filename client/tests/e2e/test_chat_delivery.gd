extends Node

const Binding := preload("res://scripts/ui/components/ChatPanelBinding.gd")
var _config: Dictionary
var _stored: Array = []
var _checks: int = 0
var _failed: bool = false
var _panel: VBoxContainer
var _binding: Node
var _tabs: Array = []

func _ready() -> void:
	_run.call_deferred()

func _require(condition: bool, label: String) -> bool:
	_checks += 1
	if not condition:
		_failed = true
		push_error("[ChatDeliveryE2E] " + label)
		get_tree().quit(1)
	return condition

func _until(predicate: Callable, label: String) -> bool:
	var deadline: int = Time.get_ticks_msec() + 15000
	while not predicate.call() and Time.get_ticks_msec() < deadline:
		await get_tree().create_timer(0.05).timeout
	return _require(predicate.call(), label)

func _marker(name: String) -> String:
	return str(_config.shared_dir).path_join(name + ".json")

func _write_marker(name: String) -> void:
	var file := FileAccess.open(_marker(name), FileAccess.WRITE)
	file.store_string(JSON.stringify({"phase": name, "checks": _checks}))
	file.close()

func _run() -> void:
	# The labels below are English, whatever language this computer prefers.
	preload("res://scripts/arena/ArenaText.gd").locale = "en"
	_config = JSON.parse_string(FileAccess.get_file_as_string(OS.get_environment("ARENA_GODOT_CHAT_CONFIG")))
	ServerConfig._ip = "127.0.0.1"
	ServerConfig._http_port = int(_config.port)
	ServerConfig._ws_port = int(_config.port)
	ServerConfig._use_https = false
	var login: Dictionary = await NetworkManager.post_json(ApiRoutes.AUTH_LOGIN, {"login": _config.email, "password": _config.password})
	if not _require(login.get("ok", false), "Godot login failed"):
		return
	AppState.store_tokens(str(login.access_token), str(login.get("refresh_token", "")))
	var me: Dictionary = await NetworkManager.get_json(ApiRoutes.AUTH_ME)
	if not _require(me.get("ok", false), "Godot profile load failed"):
		return
	AppState.consume_authenticated_me_response(me)
	ChatManager.message_stored.connect(func(data: Dictionary) -> void: _stored.append(data))
	if _config.mode == "sender":
		await _sender()
	else:
		await _receiver()
	if is_instance_valid(_panel):
		remove_child(_panel)
		_panel.queue_free()
	ChatManager.disconnect_current()
	AppState.clear_tokens()
	await _until(func() -> bool: return NetworkManager._active_requests.is_empty(), "HTTP requests drained")
	await get_tree().process_frame
	await get_tree().process_frame
	print("[ChatDeliveryE2E] mode=%s checks=%d %s" % [_config.mode, _checks, "failed" if _failed else "passed"])
	get_tree().quit(1 if _failed else 0)

func _sender() -> void:
	ChatManager.connect_channel("private")
	if not await _until(ChatManager.is_connected_to_chat, "sender connected"):
		return
	_require(ChatManager.send_message("offline first", int(_config.peer_id)), "first send accepted")
	if not await _until(func() -> bool: return _stored.size() == 1, "first message stored"):
		return
	_write_marker("sender-first")
	if not await _until(func() -> bool: return FileAccess.file_exists(_marker("receiver-ready")), "receiver opened and read first message"):
		return
	_require(ChatManager.send_message("live second", int(_config.peer_id)), "live send accepted")
	if not await _until(func() -> bool: return _stored.size() == 2, "second message stored"):
		return
	if not await _until(func() -> bool: return FileAccess.file_exists(_marker("receiver-disconnected")), "receiver disconnected"):
		return
	_require(ChatManager.send_message("offline third", int(_config.peer_id)), "third send accepted")
	if not await _until(func() -> bool: return _stored.size() == 3, "third message stored"):
		return
	_write_marker("sender-third")
	await _until(func() -> bool: return FileAccess.file_exists(_marker("receiver-done")), "receiver finished")

func _receiver() -> void:
	_panel = VBoxContainer.new()
	_panel.size = Vector2(360, 600)
	add_child(_panel)
	var tab_row := HBoxContainer.new()
	_panel.add_child(tab_row)
	for title in ["General", "Auction", "Private"]:
		var tab := Button.new()
		tab.text = title
		tab.toggle_mode = true
		tab_row.add_child(tab)
		_tabs.append(tab)
	var messages := RichTextLabel.new()
	messages.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_panel.add_child(messages)
	var input := LineEdit.new()
	_panel.add_child(input)
	var send := Button.new()
	_panel.add_child(send)
	_binding = Binding.new()
	_panel.add_child(_binding)
	_binding.configure(ChatManager, messages, input, send, _tabs)
	# Headless windows cannot be focused. Drive the same read callback explicitly
	# only after verifying that the selected conversation has rendered its rows.
	_binding.set_process(false)
	await _binding.switch_channel("general")
	if not await _until(func() -> bool: return ChatManager.unread_count() == 1, "offline unread discovered while in general"):
		return
	_require(_tabs[2].text == "Private (1)", "private badge reflects inbox")
	_require(not messages.get_parsed_text().contains("offline first"), "private body is absent from general")
	_require(_binding._notice.visible and _binding._notice_peer == int(_config.peer_id) and _binding._notice.text.contains("offline first"), "the notice names the sender and shows the text")
	await _binding.switch_channel("private", int(_config.peer_id))
	if not await _until(func() -> bool: return _binding._entries.size() == 1 and ChatManager.is_connected_to_chat(), "offline history and socket replay deduplicated"):
		return
	_require(messages.get_parsed_text().contains("offline first"), "offline text rendered")
	_binding._acknowledge_displayed_private()
	if not await _until(func() -> bool: return ChatManager.unread_count() == 0, "first receipt confirmed"):
		return
	_write_marker("receiver-ready")
	if not await _until(func() -> bool: return messages.get_parsed_text().contains("live second"), "live Redis message rendered"):
		return
	_binding._acknowledge_displayed_private()
	if not await _until(func() -> bool: return ChatManager._read_confirmed.get(int(_config.peer_id), 0) >= int(_binding._entries[-1].delivery_id), "second receipt confirmed"):
		return
	ChatManager.disconnect_current()
	_write_marker("receiver-disconnected")
	if not await _until(func() -> bool: return FileAccess.file_exists(_marker("sender-third")), "third message persisted while disconnected"):
		return
	ChatManager.connect_channel("private")
	if not await _until(func() -> bool: return messages.get_parsed_text().contains("offline third"), "reconnect delivered third message"):
		return
	_require(_binding._entries.size() == 3, "no duplicate private rows after reconnect")
	_binding._acknowledge_displayed_private()
	await _until(func() -> bool: return ChatManager.unread_count() == 0 and ChatManager._read_confirmed.get(int(_config.peer_id), 0) >= int(_binding._entries[-1].delivery_id), "all unread cleared by recipient reads")
	_require(_tabs[2].text == "Private", "badge clears after server acknowledgement")
	_write_marker("receiver-done")
