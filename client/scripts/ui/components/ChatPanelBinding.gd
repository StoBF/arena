extends Node
## Shared chat UI; Arena owns the separate room HTTP/WebSocket transport.

signal channel_changed(channel: String)
signal reading_unread_changed(count: int)

const MESSAGE_LIMIT: int = 200
const Words := preload("res://scripts/ui/components/ChatPresentationText.gd")

var _manager: Node
var _messages: RichTextLabel
var _input: LineEdit
var _send: Button
var _tabs: Array[Button] = []
var _recipient: LineEdit
var _recipient_row: HBoxContainer
var _close_private: Button
var _status: Label
var _notice: Button
var _notice_peer: int = 0
var _list_scroll: ScrollContainer
var _list: VBoxContainer
var _list_rows: Array = []
var _conversations: Array = []
var _request_row: HBoxContainer
var _read_elapsed: float = 0.0
var _channel: String = ""
var _recipient_id: int = 0
var _last_private_recipient: int = 0
var _revision: int = 0
var _history_loading: bool = false
var _buffered: Array[Dictionary] = []
var _entries: Array[Dictionary] = []
var _seen_ids: Dictionary = {}
var _seen_delivery_ids: Dictionary = {}
var _drafts: Dictionary = {}
var _draft_versions: Dictionary = {}
var _pending_versions: Dictionary = {}
var _room_id: int = 0
var _room_sending: bool = false
var _room_available: bool = true
var _reading_unread: int = 0
var _restoring_scroll: bool = false
var _render_lengths: Array[int] = []
var _pending_reading_scroll: float = -1.0
var _restore_scheduled: bool = false
var _contacts: Dictionary = {}
var _contact_menu: PopupMenu
var _contact_target: Dictionary = {}
var _requests_button: Button
var _requests_menu: PopupMenu
var _requests: Array = []
## Requests this player sent and that were not accepted, by recipient.
var _sent_requests: Dictionary = {}
var _seen_requests: Dictionary = {}
var _requests_generation: int = 0
var _chosen_request: Dictionary = {}
var _contact_poll: float = 0.0
var _contact_loading: bool = false
## One unresolved first-contact intent per conversation, with its own nonce.
var _contact_intents: Dictionary = {}
var _contact_send: Dictionary:
	get:
		return _contact_intents.get(_draft_key(), {})
var _public_channel: String = "general"
var _contact_preference: String = "requests"
var _suggest_due: int = 0
var _suggest_query: String = ""
var _suggest_items: Array = []
var _suggest_panel: PanelContainer
var _suggest_scroll: ScrollContainer
var _suggest_list: VBoxContainer
var _suggest_selected: int = 0
var _suggest_generation: int = 0


func configure(manager: Node, messages: RichTextLabel, input: LineEdit, send: Button, tabs: Array) -> void:
	_manager = manager
	_messages = messages
	_input = input
	_send = send
	_tabs.assign(tabs)
	for index in mini(_tabs.size(), 3):
		_tabs[index].text = Words.text(["general", "trade", "private"][index])
	_send.text = Words.text("send")
	_input.placeholder_text = Words.text("message_placeholder")
	_input.tooltip_text = Words.text("whisper_help")
	_messages.selection_enabled = true
	_messages.meta_clicked.connect(_on_author_clicked)
	_messages.get_v_scroll_bar().value_changed.connect(_on_scroll_changed)
	_input.max_length = 2000
	_input.text_changed.connect(_on_input_changed)
	_input.gui_input.connect(_on_input_gui_input)
	_input.focus_exited.connect(_dismiss_suggestions)
	# An ordinary non-modal control, rather than PopupMenu, keeps typing focus
	# in the composer while the asynchronous identity lookup completes.
	_suggest_panel = PanelContainer.new()
	_suggest_panel.name = "WhisperSuggestions"
	_suggest_panel.visible = false
	_suggest_panel.z_index = 100
	_input.add_child(_suggest_panel)
	_suggest_scroll = ScrollContainer.new()
	_suggest_scroll.custom_minimum_size = Vector2(160, 100)
	_suggest_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	_suggest_panel.add_child(_suggest_scroll)
	_suggest_list = VBoxContainer.new()
	_suggest_list.add_theme_constant_override("separation", 0)
	_suggest_list.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_suggest_scroll.add_child(_suggest_list)
	var parent: Node = _messages.get_parent()
	_recipient_row = HBoxContainer.new()
	_recipient_row.visible = false
	parent.add_child(_recipient_row)
	parent.move_child(_recipient_row, _messages.get_index())
	_recipient = LineEdit.new()
	_recipient.name = "PrivateRecipient"
	_recipient.placeholder_text = Words.text("player_id")
	_recipient.tooltip_text = Words.text("private_recipient")
	_recipient.max_length = 96
	_recipient.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_recipient_row.add_child(_recipient)
	_close_private = Button.new()
	_close_private.text = "×"
	_close_private.tooltip_text = Words.text("close_private")
	_close_private.pressed.connect(func() -> void: switch_channel(_public_channel))
	_recipient_row.add_child(_close_private)
	_recipient.text_submitted.connect(_on_recipient_submitted)
	_recipient.focus_exited.connect(func() -> void: _on_recipient_submitted(_recipient.text))
	_notice = _line_button()
	_notice.name = "PrivateNotice"
	_notice.visible = false
	_notice.pressed.connect(func() -> void: open_conversation(_notice_peer))
	parent.add_child(_notice)
	parent.move_child(_notice, _recipient_row.get_index())
	_list_scroll = ScrollContainer.new()
	_list_scroll.name = "PrivateConversations"
	_list_scroll.visible = false
	_list_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_list_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	parent.add_child(_list_scroll)
	parent.move_child(_list_scroll, _messages.get_index())
	_list = VBoxContainer.new()
	_list.add_theme_constant_override("separation", 2)
	_list.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_list_scroll.add_child(_list)
	_request_row = HBoxContainer.new()
	_request_row.name = "ContactRequestActions"
	_request_row.visible = false
	parent.add_child(_request_row)
	parent.move_child(_request_row, _messages.get_index() + 1)
	for action in ["accept", "decline", "block"]:
		var button := Button.new()
		button.name = action.capitalize()
		button.text = Words.text(action)
		button.add_theme_font_size_override("font_size", 11)
		button.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		button.pressed.connect(func() -> void:
			_chosen_request = _incoming_request()
			_request_action(["accept", "decline", "block"].find(action) + 1))
		_request_row.add_child(button)
	_contact_menu = PopupMenu.new()
	_contact_menu.name = "ContactActions"
	add_child(_contact_menu)
	_contact_menu.id_pressed.connect(_on_contact_action)
	_requests_button = Button.new()
	_requests_button.name = "ContactRequests"
	_requests_button.text = Words.text("requests", {"count": 0})
	_requests_button.clip_text = true
	_requests_button.custom_minimum_size.x = 74
	_requests_button.pressed.connect(_open_requests)
	_recipient_row.add_child(_requests_button)
	_requests_menu = PopupMenu.new()
	add_child(_requests_menu)
	_requests_menu.id_pressed.connect(_select_request)
	_status = Label.new()
	_status.name = "ChatConnectionStatus"
	_status.add_theme_font_size_override("font_size", 11)
	_status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	parent.add_child(_status)
	_manager.message_received.connect(receive_message)
	_manager.connection_changed.connect(_on_connection_changed)
	_manager.inbox_changed.connect(_on_inbox_changed)
	if _manager.has_signal("send_state_changed"):
		_manager.send_state_changed.connect(_on_send_state_changed)
	_manager.watch_inbox()
	if _manager.has_signal("battle_result_received"):
		_manager.battle_result_received.connect(_on_battle_result)
	_on_inbox_changed(_manager.inbox_items(), _manager.unread_count())
	_update_send_state()


func switch_channel(channel: String, recipient_id: int = 0) -> void:
	if channel == _channel and (channel != "private" or recipient_id in [0, _recipient_id]):
		return
	if channel not in ["general", "trade", "private"]:
		return
	if channel == "private":
		if recipient_id <= 0:
			recipient_id = _last_private_recipient
		else:
			_last_private_recipient = recipient_id
	_begin_channel(channel, recipient_id if channel == "private" else 0)
	var revision: int = _revision
	if channel == "private" and recipient_id <= 0:
		_set_status(Words.text("no_recipient"))
		_update_send_state()
		return
	_history_loading = true
	_set_status(Words.text("loading"))
	_manager.connect_channel(channel)
	_update_send_state()
	var history: Array = await _manager.load_history(channel, recipient_id)
	finish_history(revision, history)


func _begin_channel(channel: String, recipient_id: int = 0, room_id: int = 0) -> void:
	_dismiss_suggestions()
	_suggest_query = ""
	_suggest_items.clear()
	if channel in ["general", "trade"]:
		_public_channel = channel
	if _channel != "":
		_drafts[_draft_key()] = _input.text
	_revision += 1
	_channel = channel
	_recipient_id = recipient_id
	_room_id = room_id
	_room_sending = false
	_input.text = str(_drafts.get(_draft_key(), ""))
	_entries.clear()
	_render_lengths.clear()
	_pending_reading_scroll = -1.0
	_restore_scheduled = false
	_restoring_scroll = false
	_seen_ids.clear()
	_seen_delivery_ids.clear()
	_buffered.clear()
	_messages.clear()
	_messages.scroll_following = true
	_reading_unread = 0
	reading_unread_changed.emit(0)
	_history_loading = false
	for index in _tabs.size():
		_tabs[index].set_pressed_no_signal(channel == ["general", "trade", "private"][index])
	_recipient_row.visible = channel == "private"
	var listing: bool = channel == "private" and recipient_id <= 0
	_messages.visible = not listing
	_list_scroll.visible = listing
	_request_row.visible = false
	if listing:
		_refresh_conversations()
	_refresh_private_view()
	_recipient.text = Words.text("private_to", {"name": _contacts[recipient_id]}) if _contacts.has(recipient_id) else (str(recipient_id) if recipient_id > 0 else "")
	_recipient.tooltip_text = Words.text("private_to", {"name": _recipient.text}) if channel == "private" and recipient_id > 0 else Words.text("private_recipient")
	_manager.disconnect_current()
	channel_changed.emit(channel)


func show_room(room_id: int) -> int:
	if _channel == "room" and _room_id == room_id:
		return -1
	_begin_channel("room", 0, room_id)
	if room_id > 0 and _manager.has_method("connect_room_channel"):
		_manager.connect_room_channel(room_id)
	_history_loading = room_id > 0
	_set_status(Words.text("loading" if room_id > 0 else "no_room"))
	_update_send_state()
	return _revision


func finish_history(revision: int, history: Array, error: String = "") -> void:
	if revision != _revision or not is_inside_tree() or is_queued_for_deletion():
		return
	for message in history:
		if message is Dictionary:
			append_message(message)
	_history_loading = false
	for message in _buffered:
		append_message(message)
	_buffered.clear()
	_sync_request_entry()
	_on_connection_changed(_manager.is_connected_to_chat())
	if error != "":
		_set_status(error)


func set_room_sending(sending: bool) -> void:
	_room_sending = sending
	_update_send_state()


func confirm_room_send(room_id: int, draft: String) -> void:
	var key: String = "room:%d" % room_id
	if _drafts.get(key) == draft:
		_drafts.erase(key)
	if _channel == "room" and _room_id == room_id and _input.text == draft:
		_input.clear()
	_update_send_state()


func forget_rooms() -> void:
	if _channel == "room":
		_input.clear()
		show_room(0)
	for key in _drafts.keys():
		if str(key).begins_with("room:"):
			_drafts.erase(key)


func receive_message(channel: String, data: Dictionary) -> void:
	if channel != _channel:
		return
	if channel == "room" and data.has("room_id") and int(data.room_id) != _room_id:
		return
	if channel == "private" and str(data.get("type", "")) not in ["error", "system"]:
		var sender: int = int(data.get("sender_id", data.get("from", 0)))
		var recipient: int = int(data.get("recipient_id", data.get("to", 0)))
		if sender != _recipient_id and recipient != _recipient_id:
			return
		# A stored message proves consent: the waiting copy must not stay beside it.
		if _sent_requests.has(_recipient_id):
			_requests_changed()
			_sent_requests.erase(_recipient_id)
			_sync_request_entry()
	if _history_loading:
		_buffered.append(data)
		if _buffered.size() > MESSAGE_LIMIT:
			_buffered.pop_front()
	else:
		append_message(data)


func append_message(data: Dictionary) -> void:
	data = data.duplicate(true)
	if str(data.get("created_at", "")).length() < 16 and not data.has("_client_received_time"):
		data["_client_received_time"] = Time.get_time_string_from_system()
	var message_key: String = _message_key(data)
	var delivery: Variant = data.get("delivery_id")
	var delivery_id: int = int(delivery) if delivery != null else 0
	if message_key != "" and _seen_ids.has(message_key):
		return
	if delivery_id > 0 and _seen_delivery_ids.has(delivery_id):
		return
	var scroll: VScrollBar = _messages.get_v_scroll_bar()
	var at_bottom: bool = _pending_reading_scroll < 0.0 and (_messages.scroll_following or scroll.value + scroll.page >= scroll.max_value - 4.0)
	var saved_scroll: float = _pending_reading_scroll if _pending_reading_scroll >= 0.0 else scroll.value
	_messages.scroll_following = at_bottom
	var removed_height: float = 0.0
	if _entries.size() >= MESSAGE_LIMIT and not _render_lengths.is_empty():
		var line: int = _messages.get_character_line(_render_lengths[0])
		if line >= 0:
			removed_height = maxf(0.0, _messages.get_line_offset(line) - _messages.get_line_offset(0))
	_restoring_scroll = true
	_entries.append(data)
	if message_key != "":
		_seen_ids[message_key] = true
	if delivery_id > 0:
		_seen_delivery_ids[delivery_id] = true
	if _entries.size() > MESSAGE_LIMIT:
		var removed: Dictionary = _entries.pop_front()
		_seen_ids.erase(_message_key(removed))
		var removed_delivery: Variant = removed.get("delivery_id")
		if removed_delivery != null:
			_seen_delivery_ids.erase(int(removed_delivery))
		_redraw()
	else:
		_render_entry(data)
	if not at_bottom:
		_reading_unread += 1
		reading_unread_changed.emit(_reading_unread)
		_pending_reading_scroll = maxf(0.0, saved_scroll - removed_height)
		if not _restore_scheduled:
			_restore_scheduled = true
			_restore_reading_scroll.call_deferred(_revision)
	else:
		_restoring_scroll = false


func _redraw() -> void:
	_messages.clear()
	_render_lengths.clear()
	for entry in _entries:
		_render_entry(entry)


func _on_battle_result(message: Dictionary) -> void:
	# Durable battle notifications have their own result surface, outside live chat.
	pass


func _render_message(data: Dictionary) -> void:
	_render_timestamp(data)
	var value: Variant = data.get("system_metadata")
	if value is Dictionary and value.get("kind") == "battle_result":
		var outcome: String = str(value.get("outcome", "draw"))
		_messages.push_color(Color("74edff") if outcome == "victory" else Color("ff777d") if outcome == "defeat" else Color("d7e2ec"))
		if value.get("replay_available", false):
			_messages.push_meta(value)
		_messages.add_text(preload("res://scripts/arena/ArenaText.gd").text("battle_result_" + outcome) + " · " + str(data.get("text", "")) + "\n")
		if value.get("replay_available", false):
			_messages.pop()
		_messages.pop()
		return
	var sender_id: int = int(data.get("sender_id", data.get("from", 0)))
	var sender_name: String = str(data.get("nickname", "")).strip_edges()
	if sender_name in ["", "<null>"]:
		sender_name = str(data.get("username", "")).strip_edges()
	if sender_name in ["", "<null>"]:
		sender_name = Words.text("player", {"id": sender_id}) if sender_id > 0 else Words.text("system")
	_messages.push_color(Color("00d0ff"))
	if sender_id > 0 and sender_id != AppState.user_id() and str(data.get("type", "")) not in ["system", "error"]:
		if _channel != "room":
			_contacts[sender_id] = sender_name
		_messages.push_meta({"kind": "contact", "id": sender_id, "name": sender_name})
	_messages.add_text(sender_name)
	if sender_id > 0 and sender_id != AppState.user_id() and str(data.get("type", "")) not in ["system", "error"]:
		_messages.pop()
	_messages.pop()
	_messages.add_text(": " + str(data.get("text", "")) + "\n")


func send_message() -> bool:
	var text: String = _input.text.strip_edges()
	if text == "" or _history_loading or _channel == "room":
		return false
	# Never let an unresolved private command become a public post.
	if _channel in ["general", "trade"] and _is_private_command(text):
		if _suggest_panel.visible and _suggest_query == _whisper_query(text):
			_choose_suggestion(_suggest_selected)
			return false
		_resolve_whisper(text)
		return false
	if _channel == "private" and _manager.has_method("supports_contact_requests"):
		if _recipient_id <= 0 or bool(_contact_send.get("busy", false)):
			return false
		if _awaits_consent():
			_set_status(_resting_status())
			return false
		# Changed words are a new message; the same words repeat the same intent.
		if not _contact_send.is_empty() and str(_contact_send.get("text", "")) != text:
			_contact_intents.erase(_draft_key())
		_send_contact(text, _recipient_id, _draft_key(), AppState.session_epoch())
		return true
	if not _manager.send_message(text, _recipient_id):
		_set_status(Words.text("send_failed"))
		return false
	_remember_send_version()
	if not _manager.has_signal("send_state_changed"):
		_input.clear()
	_set_status(Words.text("sending"))
	_update_send_state()
	return true


func _on_send_state_changed(state: String) -> void:
	if state == "stored":
		var receipt: Variant = _manager.get("last_send_receipt")
		if receipt is Dictionary and not receipt.is_empty():
			var key: String = "%s:%d" % [str(receipt.get("channel", "")), int(receipt.get("to", 0))]
			var sent: String = str(receipt.get("text", ""))
			var nonce: String = str(receipt.get("nonce", ""))
			var unchanged: bool = _pending_versions.has(nonce) and int(_pending_versions[nonce]) == int(_draft_versions.get(key, 0))
			_pending_versions.erase(nonce)
			if unchanged and str(_drafts.get(key, "")).strip_edges() == sent:
				_drafts.erase(key)
			if unchanged and _draft_key() == key and _input.text.strip_edges() == sent:
				_input.clear()
		elif not _manager.has_method("supports_contact_requests"):
			_input.clear()
		_set_status(_resting_status())
	elif state == "failed":
		_set_status(Words.text("send_failed"))
	elif state == "retryable":
		_set_status(Words.text("delivery_unconfirmed"))
	else:
		_set_status(Words.text("sending"))
	_update_send_state()


func _on_connection_changed(connected: bool) -> void:
	if _channel == "room":
		if not _history_loading:
			_set_status("" if _room_id > 0 else Words.text("no_room"))
	elif _channel == "private" and _recipient_id <= 0:
		_set_status(Words.text("no_recipient"))
	elif not _history_loading:
		_set_status(_resting_status() if connected else Words.text("reconnecting"))
	if _channel != "room" and _manager.get("_send_pending") is Dictionary and not _manager.get("_send_pending").is_empty():
		_set_status(Words.text("delivery_unconfirmed" if bool(_manager.get("_send_retry_available")) else "sending"))
	_status.visible = not _status.text.is_empty()
	_update_send_state()


func _update_send_state() -> void:
	if _channel == "room":
		_input.editable = _room_id > 0 and _room_available
		_send.disabled = not _room_available or _room_id <= 0 or _history_loading or _room_sending or _input.text.strip_edges() == ""
		return
	var has_recipient: bool = _channel != "private" or _recipient_id > 0
	# The draft stays editable while consent is pending; only sending waits.
	var waiting: bool = _awaits_consent()
	_input.editable = has_recipient
	_send.disabled = not has_recipient or _history_loading or waiting or not _manager.is_connected_to_chat() or _input.text.strip_edges() == ""
	if _manager.get("_send_pending") is Dictionary and not _manager.get("_send_pending").is_empty():
		var pending: Dictionary = _manager.get("_send_pending")
		var same: bool = str(pending.get("channel", "")) == _channel and int(pending.get("to", 0)) == _recipient_id
		_send.disabled = not (same and bool(_manager.get("_send_retry_available")))
	_send.text = Words.text("retry" if _manager.get("_send_retry_available") == true else "send")


func _on_input_changed(_text: String) -> void:
	_dismiss_suggestions()
	var key: String = _draft_key()
	_draft_versions[key] = int(_draft_versions.get(key, 0)) + 1
	if _channel in ["general", "trade"] and _is_private_command(_input.text.strip_edges()):
		_suggest_due = Time.get_ticks_msec() + 350
	else:
		_suggest_due = 0
		_suggest_items.clear()
		_suggest_query = ""
	_update_send_state()


func _on_input_gui_input(event: InputEvent) -> void:
	if event is InputEventKey and event.pressed and not event.echo and event.keycode == KEY_ESCAPE and _channel in ["general", "trade"] and _is_private_command(_input.text):
		_dismiss_suggestions()
		_input.accept_event()
		return
	if _suggest_panel.visible and event is InputEventKey and event.pressed and not event.echo:
		if event.keycode == KEY_DOWN or event.keycode == KEY_UP:
			_suggest_selected = posmod(_suggest_selected + (1 if event.keycode == KEY_DOWN else -1), _suggest_list.get_child_count())
			_highlight_suggestion()
			_input.accept_event()
			return
		if event.keycode == KEY_ESCAPE:
			_hide_suggestions()
			_input.accept_event()
			return
	if event.is_action_pressed("ui_cancel") and _channel == "private":
		switch_channel(_public_channel)
		_input.accept_event()


func _remember_send_version() -> void:
	var pending: Variant = _manager.get("_send_pending")
	if pending is Dictionary and not pending.is_empty():
		var nonce: String = str(pending.get("nonce", ""))
		if nonce != "" and not _pending_versions.has(nonce):
			_pending_versions[nonce] = int(_draft_versions.get(_draft_key(), 0))


func _on_author_clicked(meta: Variant) -> void:
	if meta is Dictionary and meta.get("kind") == "contact":
		_contact_target = meta
		_contact_menu.clear()
		if _channel != "room" or _contacts.has(int(meta.get("id", 0))):
			_contact_menu.add_item(Words.text("message_privately"), 1)
		if _channel in ["general", "trade", "room"]:
			_contact_menu.add_item(Words.text("mention_channel"), 2)
		_contact_menu.position = Vector2i(get_viewport().get_mouse_position())
		_contact_menu.popup()
		return
	if meta is Dictionary and _manager.has_method("open_result_replay"):
		_manager.open_result_replay(meta)
		return
	var recipient_id: int = int(meta)
	if recipient_id > 0 and recipient_id != AppState.user_id():
		switch_channel("private", recipient_id)


func _on_recipient_submitted(value: String) -> void:
	if _channel != "private":
		return
	if _contacts.has(_recipient_id) and value == Words.text("private_to", {"name": _contacts[_recipient_id]}):
		return
	if not value.is_valid_int() or int(value) <= 0 or int(value) == AppState.user_id():
		_set_status(Words.text("another_player"))
		return
	if int(value) != _recipient_id:
		switch_channel("private", int(value))


func _draft_key() -> String:
	if _channel == "room":
		return "room:%d" % _room_id
	return "%s:%d" % [_channel, _recipient_id]


func _on_inbox_changed(items: Array, unread_count: int) -> void:
	if _tabs.size() >= 3:
		var total_unread: int = unread_count + _requests.size()
		var badge: String = "99+" if total_unread > 99 else str(total_unread)
		_tabs[2].text = Words.text("private_badge", {"count": badge}) if total_unread > 0 else Words.text("private")
		_tabs[2].tooltip_text = Words.text("unread_messages", {"count": unread_count})
	_refresh_private_view()


## Everything waiting for this player first, then the other conversations.
func _private_rows() -> Array:
	var rows: Array = []
	var known: Dictionary = {}
	var add := func(peer: int, kind: String, item: Dictionary, text_key: String) -> void:
		if peer <= 0 or known.has(peer):
			return
		known[peer] = true
		rows.append({"peer": peer, "kind": kind, "name": _peer_name(peer, item), "count": int(item.get("unread_count", 0)),
			"at": str(item.get("created_at", "")), "text": str(item.get(text_key, "")), "id": int(item.get("id", 0))})
	for item: Dictionary in _requests:
		add.call(int(item.get("sender_id", 0)), "request", item, "preview")
	for item: Variant in _manager.inbox_items():
		if item is Dictionary:
			add.call(int(item.get("sender_id", 0)), "unread", item, "latest_text")
	for peer: int in _sent_requests:
		add.call(peer, str(_sent_requests[peer].get("status", "pending")), _sent_requests[peer], "preview")
	for item: Dictionary in _conversations:
		add.call(int(item.get("user_id", 0)), "read", item, "latest_text")
	return rows


func _peer_name(peer: int, item: Dictionary) -> String:
	var nickname: String = str(item.get("nickname", "")).strip_edges()
	return Words.text("player", {"id": peer}) if nickname in ["", "<null>"] else nickname


func _row_text(row: Dictionary) -> String:
	var title: String = str(row.name)
	match str(row.kind):
		"request": title = "● " + Words.text("request_from", {"name": row.name})
		"unread": title = "● %s (%d)" % [row.name, row.count]
		"pending": title = Words.text("request_waiting", {"name": row.name})
		"not_accepted": title = Words.text("request_not_accepted", {"name": row.name})
	return " · ".join([title, local_time(str(row.at)), str(row.text).replace("\n", " ")].filter(func(part: String) -> bool: return part != ""))


## Shows who wrote without leaving the current channel or touching the draft.
func _refresh_private_view() -> void:
	if not is_instance_valid(_notice):
		return
	var rows: Array = _private_rows()
	var newest: Dictionary = {}
	for row: Dictionary in rows:
		if row.kind not in ["request", "unread"] or (_channel == "private" and row.peer == _recipient_id):
			continue
		if row.kind == "request" and _seen_requests.has(row.id):
			continue
		if newest.is_empty() or str(row.at).substr(0, 19) > str(newest.at).substr(0, 19):
			newest = row
	_notice.visible = not newest.is_empty() and not _list_scroll.visible
	_notice_peer = int(newest.get("peer", 0))
	if not newest.is_empty():
		_notice.text = _row_text(newest)
		_notice.tooltip_text = Words.text("open_conversation", {"name": newest.name})
	if not _list_scroll.visible or rows == _list_rows:
		return
	_clear_list()
	_list_rows = rows
	for row: Dictionary in rows:
		var button := _line_button()
		button.text = _row_text(row)
		button.tooltip_text = Words.text("open_conversation", {"name": row.name})
		button.pressed.connect(open_conversation.bind(int(row.peer)))
		_list.add_child(button)


func _clear_list() -> void:
	_list_rows = []
	for child in _list.get_children():
		_list.remove_child(child)
		child.queue_free()


func _line_button() -> Button:
	var button := Button.new()
	button.alignment = HORIZONTAL_ALIGNMENT_LEFT
	button.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	button.clip_text = true
	button.custom_minimum_size.y = 28
	button.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	button.add_theme_font_size_override("font_size", 12)
	return button


func open_conversation(peer: int) -> void:
	for row: Dictionary in _private_rows():
		if row.peer == peer:
			_contacts[peer] = str(row.name)
	if peer > 0:
		switch_channel("private", peer)


func open_conversation_list() -> void:
	_last_private_recipient = 0
	_clear_list()
	_begin_channel("private")
	_on_connection_changed(_manager.is_connected_to_chat())


## The private tab carries the unread badge, so it leads to what is waiting.
func press_private_tab() -> void:
	var waiting: Array = _private_rows().filter(func(row: Dictionary) -> bool:
		return row.kind in ["request", "unread"] and not (_channel == "private" and row.peer == _recipient_id))
	if waiting.size() == 1:
		open_conversation(int(waiting[0].peer))
	elif waiting.is_empty() and _channel != "private" and _last_private_recipient > 0:
		switch_channel("private")
	else:
		open_conversation_list()


func _refresh_conversations() -> void:
	if _manager.has_method("supports_contact_requests") and AppState.user_id() > 0 and NetworkManager.polling_allowed():
		NetworkManager.get_json_for_node(ApiRoutes.CHAT_CONVERSATIONS, self, "_receive_conversations", {"epoch": AppState.session_epoch()})


func _receive_conversations(response: Dictionary, context: Dictionary) -> void:
	if int(context.get("epoch", -1)) == AppState.session_epoch() and response.get("ok", false):
		_conversations = response.get("items", [])
		_refresh_private_view()


func _incoming_request() -> Dictionary:
	if _channel == "private" and _recipient_id > 0:
		for item: Dictionary in _requests:
			if int(item.get("sender_id", 0)) == _recipient_id:
				return item
	return {}


func _awaits_consent() -> bool:
	return _channel == "private" and (not _incoming_request().is_empty()
		or str(_sent_requests.get(_recipient_id, {}).get("status", "")) == "pending")


func _resting_status() -> String:
	if _channel != "private" or _recipient_id <= 0:
		return ""
	var values: Dictionary = {"name": _contacts.get(_recipient_id, Words.text("player", {"id": _recipient_id}))}
	if not _incoming_request().is_empty():
		return Words.text("request_explain", values)
	# After a lost connection the kept draft must not look like a sent message.
	if not _contact_send.is_empty() and str(_contact_send.text) == _input.text.strip_edges():
		return Words.text("sending" if bool(_contact_send.get("busy", false)) else "contact_unconfirmed")
	var sent: Dictionary = _sent_requests.get(_recipient_id, {})
	return "" if sent.is_empty() else Words.text("sent_pending" if sent.status == "pending" else "sent_not_accepted", values)


## Shows the undelivered request inside its conversation, until it is resolved.
func _sync_request_entry() -> void:
	if not is_instance_valid(_request_row) or _history_loading:
		return
	var incoming: Dictionary = _incoming_request()
	var sent: Dictionary = _sent_requests.get(_recipient_id, {}) if _channel == "private" else {}
	var item: Dictionary = incoming if not incoming.is_empty() else sent
	var key: String = "" if item.is_empty() else "%d:%s" % [int(item.get("id", 0)), str(item.get("status", "incoming"))]
	var shown: String = ""
	for entry: Dictionary in _entries:
		shown = str(entry.get("request_key", shown))
	if key == shown:
		return
	if shown != "":
		_entries = _entries.filter(func(entry: Dictionary) -> bool: return not entry.has("request_key"))
		_seen_ids.erase("request:" + shown)
		_redraw()
	if key != "":
		append_message({"request_key": key, "type": "request", "text": str(item.get("preview", "")), "created_at": str(item.get("created_at", "")),
			"sender_id": AppState.user_id() if incoming.is_empty() else _recipient_id,
			"nickname": AppState.display_name() if incoming.is_empty() else _peer_name(_recipient_id, item)})
	if not incoming.is_empty():
		_seen_requests[int(incoming.get("id", 0))] = true
	_request_row.visible = not incoming.is_empty()
	_on_connection_changed(_manager.is_connected_to_chat())
	_refresh_private_view()


## A local decision outdates any answer that is still on its way.
func _requests_changed() -> void:
	_requests_generation += 1
	_contact_poll = 0.0


func _on_contact_action(action: int) -> void:
	if action >= 1000000:
		var chosen: int = action - 1000000
		if _contacts.has(chosen):
			switch_channel("private", chosen)
			_input.grab_focus()
		return
	var target: int = int(_contact_target.get("id", 0))
	if target <= 0 or target == AppState.user_id():
		return
	if action == 1:
		_contacts[target] = str(_contact_target.get("name", ""))
		switch_channel("private", target)
	elif action == 2 and _channel in ["general", "trade", "room"]:
		_input.text += "@" + str(_contact_target.get("name", "")) + " "
		_input.grab_focus()


func open_visible_contacts(anchor: Control) -> void:
	_contact_menu.clear()
	var count: int = 0
	for identity in _contacts:
		var id: int = int(identity)
		if id > 0 and id != AppState.user_id():
			_contact_menu.add_item("%s (#%d)" % [str(_contacts[id]), id], 1000000 + id)
			count += 1
	if count == 0:
		_set_status(Words.text("contact_unresolved"))
		return
	_contact_menu.position = Vector2i(anchor.global_position)
	_contact_menu.popup()


func _send_contact(text: String, recipient: int, key: String, epoch: int) -> void:
	if recipient <= 0:
		return
	if not _contact_intents.has(key):
		var hex := Crypto.new().generate_random_bytes(16).hex_encode()
		_contact_intents[key] = {"to": recipient, "text": text, "nonce": "%s-%s-%s-%s-%s" % [hex.substr(0, 8), hex.substr(8, 4), hex.substr(12, 4), hex.substr(16, 4), hex.substr(20, 12)]}
	var intent: Dictionary = _contact_intents[key]
	intent["version"] = int(_draft_versions.get(key, 0))
	intent["busy"] = true
	_set_status(Words.text("sending"))
	var response: Dictionary = await _post_contact({"recipient_id": recipient, "preview": text, "nonce": intent.nonce, "session": str(_manager.get("_live_ticket"))})
	if epoch != AppState.session_epoch() or not is_inside_tree():
		return
	intent["busy"] = false
	var viewing: bool = _draft_key() == key
	if not response.get("ok", false):
		# Keep the nonce when the outcome is unknown; a retry repeats the same intent.
		var definite: bool = _contact_response_definite(int(response.get("_status_code", 0)))
		if definite:
			_contact_intents.erase(key)
		if viewing:
			_set_status(Words.text("contact_unconfirmed" if not definite else "contact_failed" if text.length() > 240 else "contact_unavailable"))
		return
	var status: String = str(response.get("status", ""))
	var unchanged: bool = int(intent.version) == int(_draft_versions.get(key, 0))
	if status in ["pending", "accepted"]:
		if unchanged and str(_drafts.get(key, "")).strip_edges() == text:
			_drafts.erase(key)
		if unchanged and viewing and _input.text.strip_edges() == text:
			_input.clear()
		_contact_intents.erase(key)
		_requests_changed()
		if status == "pending":
			_sent_requests[recipient] = {"id": 0, "recipient_id": recipient, "nickname": _contacts.get(recipient, ""), "preview": text,
				"created_at": Time.get_datetime_string_from_system(true), "status": "pending"}
		_sync_request_entry()
		if viewing:
			_set_status(_resting_status())
			_update_send_state()
	elif status == "direct":
		# The permission check does not store a message. Only the explicitly
		# selected private socket may send it, never a newly selected channel.
		if viewing and unchanged and _manager.send_message(text, recipient, str(intent.nonce)):
			_remember_send_version()
			_contact_intents.erase(key)
			_set_status(Words.text("sending"))
		elif viewing:
			_set_status(Words.text("contact_retry"))
	elif viewing:
		_set_status(Words.text("contact_failed"))


func _post_contact(payload: Dictionary) -> Dictionary:
	return await NetworkManager.post_json("/chat/contact-requests", payload)


func _refresh_requests(epoch: int) -> void:
	_contact_loading = true
	# The application shell can close while this periodic read is in flight.
	# Keep its await in the autoload; a freed binding must not orphan it.
	NetworkManager.get_json_for_node("/chat/contact-requests", self, "_receive_requests", {"epoch": epoch, "generation": _requests_generation})


func _receive_requests(response: Dictionary, context: Dictionary) -> void:
	if int(context.get("epoch", -1)) != AppState.session_epoch() or not is_inside_tree():
		return
	_contact_loading = false
	if int(context.get("generation", _requests_generation)) != _requests_generation:
		return
	if response.get("ok", false):
		_requests = response.get("items", [])
		_sent_requests.clear()
		for item: Dictionary in response.get("sent", []):
			_sent_requests[int(item.get("recipient_id", 0))] = item
		_sync_request_entry()
		_requests_button.text = Words.text("requests", {"count": _requests.size()})
		_on_inbox_changed(_manager.inbox_items(), _manager.unread_count())


func _open_requests() -> void:
	var epoch: int = AppState.session_epoch()
	await _load_preference(epoch)
	if epoch != AppState.session_epoch() or not is_inside_tree() or _channel != "private":
		return
	_requests_menu.clear()
	for i in _requests.size():
		var item: Dictionary = _requests[i]
		_requests_menu.add_item(str(item.get("nickname", Words.text("player", {"id": item.get("sender_id", 0)}))) + ": " + str(item.get("preview", "")), i)
	_requests_menu.add_separator(Words.text("contact_preference"))
	for index in range(3):
		var mode: String = ["requests", "all", "accepted"][index]
		_requests_menu.add_check_item(Words.text("preference_" + mode), 1000000 + index)
		_requests_menu.set_item_checked(_requests_menu.item_count - 1, mode == _contact_preference)
	_requests_menu.position = Vector2i(_requests_button.global_position + Vector2(0, _requests_button.size.y))
	_requests_menu.popup()


func _select_request(index: int) -> void:
	if index >= 1000000 and index < 1000003:
		_set_preference(["requests", "all", "accepted"][index - 1000000], AppState.session_epoch())
		return
	if index < 0 or index >= _requests.size():
		return
	_chosen_request = _requests[index]
	open_conversation(int(_chosen_request.get("sender_id", 0)))


func _load_preference(epoch: int) -> void:
	var result: Dictionary = await NetworkManager.get_json("/chat/contact-preference")
	if epoch == AppState.session_epoch() and is_inside_tree() and result.get("ok", false):
		_contact_preference = str(result.get("mode", "requests"))


func _set_preference(mode: String, epoch: int) -> void:
	var result: Dictionary = await NetworkManager.put_json("/chat/contact-preference", {"mode": mode})
	if epoch != AppState.session_epoch() or not is_inside_tree():
		return
	if result.get("ok", false):
		_contact_preference = mode
	else:
		_set_status(Words.text("contact_failed"))


func _request_action(action: int) -> void:
	var item: Dictionary = _chosen_request.duplicate(true)
	var epoch: int = AppState.session_epoch()
	var verb: String = {1: "accept", 2: "decline", 3: "block"}.get(action, "")
	if verb == "" or int(item.get("id", 0)) <= 0:
		return
	var result: Dictionary = await NetworkManager.post_json("/chat/contact-requests/%d/%s" % [int(item.id), verb], {})
	if epoch != AppState.session_epoch() or not is_inside_tree():
		return
	# The player may have opened something else meanwhile: never pull them back.
	var viewing: bool = _channel == "private" and _recipient_id == int(item.get("sender_id", 0))
	var code: int = int(result.get("_status_code", 0))
	_requests_changed()
	if result.get("ok", false) or code in [404, 409]:
		_requests = _requests.filter(func(row: Dictionary) -> bool: return int(row.get("id", 0)) != int(item.id))
		if viewing and verb != "accept":
			open_conversation_list()
		_sync_request_entry()
		_on_inbox_changed(_manager.inbox_items(), _manager.unread_count())
	if viewing and not result.get("ok", false):
		_set_status(Words.text("request_gone" if code in [404, 409] else "action_failed"))
	elif viewing and verb != "accept":
		_set_status(Words.text("request_declined" if verb == "decline" else "request_blocked", {"name": item.get("nickname", "")}))


func _resolve_whisper(text: String) -> void:
	var query: String = _whisper_query(text)
	if query.is_empty() or query.length() > 64:
		_set_status(Words.text("contact_unresolved"))
		return
	var epoch: int = AppState.session_epoch()
	var revision: int = _revision
	var matches: Array = _suggest_items if query == _suggest_query else []
	if query != _suggest_query:
		var response: Dictionary = await NetworkManager.get_json("/chat/contact-identities?q=" + query.uri_encode() + "&session=" + str(_manager.get("_live_ticket")).uri_encode())
		matches = response.get("items", []) if response.get("ok", false) else []
	if epoch != AppState.session_epoch() or revision != _revision or not is_inside_tree() or _input.text.strip_edges() != text:
		return
	_contact_menu.clear()
	var count: int = 0
	for item in matches:
		if item is Dictionary and int(item.get("id", 0)) > 0 and int(item.id) != AppState.user_id():
			var id: int = int(item.id)
			_contacts[id] = str(item.get("nickname", ""))
			_contact_menu.add_item("%s (#%d)" % [_contacts[id], id], 1000000 + id)
			count += 1
	if count == 0:
		_set_status(Words.text("contact_unresolved"))
		return
	_contact_menu.position = Vector2i(_input.global_position)
	_contact_menu.popup()


func _whisper_query(text: String) -> String:
	var query: String = text.substr(2).strip_edges()
	if query.begins_with("@"):
		query = query.substr(1).strip_edges()
	if query.begins_with("\"") and query.ends_with("\"") and query.length() >= 2:
		query = query.substr(1, query.length() - 2)
	return query


static func _is_private_command(text: String) -> bool:
	var expression := RegEx.new()
	expression.compile("(?i)^/w(?:$|\\s|@)")
	return expression.search(text.strip_edges()) != null


static func _contact_response_definite(status: int) -> bool:
	# A gateway or application may fail after committing the request. Retain
	# its identity for transport failures, timeouts and every 5xx response.
	return status >= 400 and status < 500 and status != 408


func _fetch_suggestions(text: String, epoch: int, revision: int, generation: int) -> void:
	var query: String = _whisper_query(text)
	if query.is_empty() or query.length() > 64 or not _manager.has_method("supports_contact_requests"):
		return
	var response: Dictionary = await _get_suggestion_response(query)
	if epoch != AppState.session_epoch() or revision != _revision or generation != _suggest_generation or not is_inside_tree() or _input.text.strip_edges() != text:
		return
	_suggest_query = query
	_suggest_items = response.get("items", []) if response.get("ok", false) else []
	if not _suggest_items.is_empty():
		_set_status(Words.text("contact_suggestions", {"count": _suggest_items.size()}))
		_show_suggestions()


func _get_suggestion_response(query: String) -> Dictionary:
	return await NetworkManager.get_json("/chat/contact-identities?q=" + query.uri_encode() + "&session=" + str(_manager.get("_live_ticket")).uri_encode())


func _hide_suggestions() -> void:
	if is_instance_valid(_suggest_panel):
		_suggest_panel.hide()


func _dismiss_suggestions() -> void:
	_suggest_generation += 1
	_suggest_due = 0
	_hide_suggestions()


func _show_suggestions() -> void:
	for child in _suggest_list.get_children():
		_suggest_list.remove_child(child)
		child.queue_free()
	var valid: Array = []
	for item in _suggest_items:
		if item is Dictionary and int(item.get("id", 0)) > 0 and int(item.id) != AppState.user_id():
			valid.append(item)
		if valid.size() >= 10:
			break
	_suggest_items = valid
	if valid.is_empty() or not _input.has_focus():
		_hide_suggestions()
		return
	_suggest_selected = 0
	for i in valid.size():
		var button := Button.new()
		button.text = "%s (#%d)" % [str(valid[i].get("nickname", "")), int(valid[i].id)]
		button.clip_text = true
		button.focus_mode = Control.FOCUS_NONE
		button.alignment = HORIZONTAL_ALIGNMENT_LEFT
		button.pressed.connect(_choose_suggestion.bind(i))
		_suggest_list.add_child(button)
	_suggest_panel.size = Vector2(maxf(_input.size.x, 160.0), 0)
	_suggest_panel.reset_size()
	_suggest_panel.position = Vector2(0, -_suggest_panel.size.y)
	_suggest_panel.show()
	_highlight_suggestion()


func _highlight_suggestion() -> void:
	for i in _suggest_list.get_child_count():
		var button: Button = _suggest_list.get_child(i)
		button.modulate = Color(0.6, 1.0, 1.0) if i == _suggest_selected else Color.WHITE
	if _suggest_list.get_child_count() > 0:
		_suggest_scroll.ensure_control_visible.call_deferred(_suggest_list.get_child(_suggest_selected))


func _choose_suggestion(index: int) -> void:
	if index < 0 or index >= _suggest_items.size() or _suggest_query != _whisper_query(_input.text.strip_edges()):
		return
	var item: Dictionary = _suggest_items[index]
	var chosen: int = int(item.id)
	_contacts[chosen] = str(item.get("nickname", ""))
	_hide_suggestions()
	switch_channel("private", chosen)
	_input.grab_focus()


func _process(delta: float) -> void:
	if _suggest_due > 0 and Time.get_ticks_msec() >= _suggest_due:
		_suggest_due = 0
		_fetch_suggestions(_input.text.strip_edges(), AppState.session_epoch(), _revision, _suggest_generation)
	_contact_poll -= delta
	if _contact_poll <= 0.0 and not _contact_loading and AppState.user_id() > 0 and NetworkManager.polling_allowed() and _manager.has_method("supports_contact_requests"):
		_contact_poll = 3.0
		_refresh_requests(AppState.session_epoch())
		if _list_scroll.visible:
			_refresh_conversations()
	_read_elapsed += delta
	if _read_elapsed < 1.0:
		return
	_read_elapsed = 0.0
	if not is_instance_valid(_messages) or _channel != "private" or _history_loading:
		return
	# Windows may report focus for a minimized game, where nobody can read.
	if not _messages.is_visible_in_tree() or not get_window().has_focus() or get_window().mode == Window.MODE_MINIMIZED:
		return
	var scroll: VScrollBar = _messages.get_v_scroll_bar()
	if scroll.value + scroll.page < scroll.max_value - 4.0:
		return
	_acknowledge_displayed_private()


func _acknowledge_displayed_private() -> void:
	if _channel != "private" or _history_loading:
		return
	var through: int = 0
	for entry in _entries:
		if int(entry.get("sender_id", 0)) != _recipient_id or int(entry.get("recipient_id", 0)) != AppState.user_id():
			continue
		var delivery_id: Variant = entry.get("delivery_id")
		if delivery_id != null:
			through = maxi(through, int(delivery_id))
	if through > 0:
		_manager.mark_private_read(_recipient_id, through)


func _exit_tree() -> void:
	_revision += 1
	if is_instance_valid(_manager):
		if _manager.message_received.is_connected(receive_message):
			_manager.message_received.disconnect(receive_message)
		if _manager.connection_changed.is_connected(_on_connection_changed):
			_manager.connection_changed.disconnect(_on_connection_changed)
		if _manager.inbox_changed.is_connected(_on_inbox_changed):
			_manager.inbox_changed.disconnect(_on_inbox_changed)
		_manager.unwatch_inbox()
		if _manager.has_signal("send_state_changed") and _manager.send_state_changed.is_connected(_on_send_state_changed):
			_manager.send_state_changed.disconnect(_on_send_state_changed)
		_manager.disconnect_current()


func set_room_available(available: bool) -> void:
	_room_available = available
	_update_send_state()

func clear_account() -> void:
	_revision += 1
	_dismiss_suggestions()
	_contact_target.clear()
	_chosen_request.clear()
	_contact_menu.hide()
	_contact_menu.clear()
	_requests_menu.hide()
	_requests_menu.clear()
	_channel = ""
	_recipient_id = 0
	_last_private_recipient = 0
	_room_id = 0
	_history_loading = false
	_room_sending = false
	_entries.clear()
	_render_lengths.clear()
	_pending_reading_scroll = -1.0
	_restore_scheduled = false
	_restoring_scroll = false
	_seen_ids.clear()
	_seen_delivery_ids.clear()
	_drafts.clear()
	_draft_versions.clear()
	_pending_versions.clear()
	_contacts.clear()
	_suggest_due = 0
	_suggest_query = ""
	_suggest_items.clear()
	_hide_suggestions()
	_requests = []
	_sent_requests.clear()
	_seen_requests.clear()
	_conversations = []
	_contact_intents.clear()
	_requests_changed()
	_contact_loading = false
	_contact_poll = 0.0
	_buffered.clear()
	_input.clear()
	_recipient.clear()
	_messages.clear()
	_reading_unread = 0
	reading_unread_changed.emit(0)
	_set_status("")
	_status.hide()
	_recipient_row.hide()
	_request_row.hide()
	_list_scroll.hide()
	_clear_list()
	_messages.show()
	_refresh_private_view()
	_update_send_state()

func refresh_language() -> void:
	for index in mini(_tabs.size(), 3):
		_tabs[index].text = Words.text(["general", "trade", "private"][index])
	_send.text = Words.text("send")
	_input.placeholder_text = Words.text("message_placeholder")
	_input.tooltip_text = Words.text("whisper_help")
	_recipient.placeholder_text = Words.text("player_id")
	_recipient.tooltip_text = Words.text("private_recipient")
	_close_private.tooltip_text = Words.text("close_private")
	_requests_button.text = Words.text("requests", {"count": _requests.size()})
	for button: Button in _request_row.get_children():
		button.text = Words.text(str(button.name).to_lower())
	_clear_list()
	if _channel == "private" and _contacts.has(_recipient_id):
		_recipient.text = Words.text("private_to", {"name": _contacts[_recipient_id]})
	_on_inbox_changed(_manager.inbox_items(), _manager.unread_count())
	_on_connection_changed(_manager.is_connected_to_chat())

func scroll_to_latest() -> void:
	_messages.scroll_following = true
	_messages.get_v_scroll_bar().value = _messages.get_v_scroll_bar().max_value
	_reading_unread = 0
	reading_unread_changed.emit(0)

func _on_scroll_changed(value: float) -> void:
	if _restoring_scroll:
		return
	var scroll: VScrollBar = _messages.get_v_scroll_bar()
	var at_bottom: bool = value + scroll.page >= scroll.max_value - 4.0
	_messages.scroll_following = at_bottom
	if at_bottom and _reading_unread > 0:
		_reading_unread = 0
		reading_unread_changed.emit(0)

func _restore_reading_scroll(revision: int) -> void:
	if revision != _revision:
		return
	_restoring_scroll = true
	var scroll: VScrollBar = _messages.get_v_scroll_bar()
	scroll.value = maxf(0.0, _pending_reading_scroll)
	_pending_reading_scroll = -1.0
	_restore_scheduled = false
	_restoring_scroll = false


func _render_entry(data: Dictionary) -> void:
	var before: int = _messages.get_total_character_count()
	_render_message(data)
	_render_lengths.append(_messages.get_total_character_count() - before)


func _set_status(message: String) -> void:
	_status.text = message
	_status.visible = not message.is_empty()


func _message_key(data: Dictionary) -> String:
	# Room chat and durable/system chat use independent database sequences.
	var metadata: Variant = data.get("system_metadata")
	if data.has("request_key"):
		return "request:" + str(data.request_key)
	if metadata is Dictionary and metadata.get("kind") == "battle_result":
		return "result:" + str(metadata.get("event_id", data.get("id", "")))
	var identifier: int = int(data.get("id", 0))
	if identifier <= 0:
		return ""
	return "room:%d:%d" % [int(data.room_id), identifier] if int(data.get("room_id", 0)) > 0 else "chat:%d" % identifier


## The server sends UTC; the player reads the clock on the wall.
static func local_time(timestamp: String) -> String:
	if timestamp.length() < 16:
		return ""
	var bias: int = int(Time.get_time_zone_from_system().get("bias", 0)) * 60
	var local: String = Time.get_datetime_string_from_unix_time(Time.get_unix_time_from_datetime_string(timestamp.substr(0, 19)) + bias)
	var clock: String = local.substr(11, 5)
	return clock if local.substr(0, 10) == Time.get_date_string_from_system() else "%s.%s %s" % [local.substr(8, 2), local.substr(5, 2), clock]


func _render_timestamp(data: Dictionary) -> void:
	var timestamp: String = str(data.get("created_at", ""))
	var received: bool = timestamp.length() < 16
	var clock: String = str(data.get("_client_received_time", "")).substr(0, 5) if received else local_time(timestamp)
	if clock.is_empty():
		return
	_messages.push_color(Color("82949e"))
	var supports_hint: bool = _messages.has_method("push_hint")
	if supports_hint:
		_messages.call("push_hint", Words.text("receipt_time" if received else "message_time"))
	_messages.add_text(("~" if received else "") + clock + " ")
	if supports_hint:
		_messages.pop()
	_messages.pop()
