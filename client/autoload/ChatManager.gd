extends Node
## Chat system: REST history via GET /chat/history + WebSocket channels.
## Contract: ChatMessageOut { id, channel, sender_id, recipient_id, text, created_at, username }
## WS broadcast: { text, channel, sender_id, username }

signal history_finished()
var _history_flights: Dictionary = {}
signal battle_result_received(message: Dictionary)
signal result_load_failed(message: String)
var _system_messages: Array = []
var _system_seen: Dictionary = {}
var _system_remaining: float = 0.0
var _system_loading: bool = false
var _result_opening: bool = false
var _result_audio: AudioStreamPlayer
var _played_results := ConfigFile.new()
var _played_loaded: bool = false
var _ws: WebSocketPeer = null
var _active_channel: String = ""
var _chat_room_id: int = 0
var _room_sends: Dictionary = {}
var _connected: bool = false
var _pending_local_echoes: Dictionary = {}
var _retry_remaining: float = -1.0
var _retry_attempt: int = 0
var _connecting_since: int = 0
var _inbox: Array = []
var _unread_count: int = 0
var _inbox_watchers: int = 0
var _inbox_remaining: float = 0.0
var _inbox_loading: bool = false
var _session_revision: int = 0
var _read_targets: Dictionary = {}
var _read_confirmed: Dictionary = {}
var _read_inflight: Dictionary = {}
signal live_session_ready()
signal send_state_changed(state: String)
var _live_ticket := ""
var _live_floor := 0
var _live_opening := false
var _live_cursors: Dictionary = {}
var _live_cache: Dictionary = {}
var _live_seen: Dictionary = {}
var _socket_revision := 0
var _send_pending: Dictionary = {}
var _send_retry_available := false
# At most one unresolved intent per live channel (three fixed channel keys).
# Keep its nonce until that channel reconnects and confirms storage.
var _parked_sends: Dictionary = {}
var last_send_receipt: Dictionary = {}

const MAX_MESSAGE_LENGTH: int = 2000
const ECHO_TTL_MS: int = 30000

signal message_received(channel: String, data: Dictionary)
signal connection_changed(connected: bool)
signal inbox_changed(items: Array, unread_count: int)
signal message_stored(data: Dictionary)

func supports_contact_requests() -> bool:
	return true


func _ready() -> void:
	AppState.session_changed.connect(_on_session_changed)
	NetworkManager.session_recovery_changed.connect(_on_auth_recovery_changed)
	NetworkManager.connection_restored.connect(_on_connection_restored)
	print("[ChatManager] Ready")


func connect_channel(channel: String) -> void:
	if channel == _active_channel and _ws != null:
		return
	disconnect_current()
	if channel not in ["general", "trade", "private"]:
		return
	_active_channel = channel
	var parked: Dictionary = _parked_sends.get(channel, {})
	_parked_sends.erase(channel)
	_send_pending = parked.get("intent", {}).duplicate(true)
	_send_retry_available = bool(parked.get("retry_available", false))
	_open_socket()


func _open_socket() -> void:
	if _active_channel == "" or not NetworkManager.protected_session_available():
		return
	var channel: String = _active_channel
	var generation := _socket_revision
	if channel != "room":
		if not await _ensure_live_session():
			if generation == _socket_revision and channel == _active_channel:
				_schedule_reconnect()
			return
		if generation != _socket_revision or channel != _active_channel:
			return
		if _ws != null:
			return

	var ws_path: String
	match channel:
		"general": ws_path = ApiRoutes.WS_GENERAL
		"trade":   ws_path = ApiRoutes.WS_TRADE
		"private": ws_path = ApiRoutes.WS_PRIVATE
		"room":
			if _chat_room_id <= 0:
				return
			ws_path = ApiRoutes.BATTLE_ROOM_WS % _chat_room_id
		_:
			push_error("[ChatManager] Unknown channel: %s" % channel)
			return

	_active_channel = channel
	var token := AppState.access_token()
	var url := ServerConfig.ws_endpoint(ws_path) + "?token=" + token
	if channel != "room":
		url = ServerConfig.ws_endpoint("/ws/live") + "?token=" + token.uri_encode() + "&channel=" + channel + "&session=" + _live_ticket.uri_encode() + "&after=%d" % int(_live_cursors.get(channel, _live_floor))

	_ws = WebSocketPeer.new()
	var err := _ws.connect_to_url(url)
	if err != OK:
		_ws = null
		_schedule_reconnect()
		return

	_connected = false
	_connecting_since = Time.get_ticks_msec()
	print("[ChatManager] Connecting WS channel=%s" % channel)


func disconnect_current() -> void:
	if _active_channel in ["general", "trade", "private"] and not _send_pending.is_empty():
		_parked_sends[_active_channel] = {"intent": _send_pending.duplicate(true), "retry_available": _send_retry_available}
	_send_pending = {}
	_send_retry_available = false
	_socket_revision += 1
	_retry_remaining = -1.0
	_retry_attempt = 0
	if _ws != null:
		_ws.close()
		_ws = null
	if _connected:
		_connected = false
		connection_changed.emit(false)
	_pending_local_echoes.clear()
	_active_channel = ""
	_chat_room_id = 0


func send_message(text: String, recipient_id: int = 0, nonce_override: String = "") -> bool:
	text = text.strip_edges()
	if text == "" or text.length() > MAX_MESSAGE_LENGTH:
		return false
	if _active_channel == "private" and (recipient_id <= 0 or recipient_id == AppState.user_id()):
		return false
	if not _send_pending.is_empty():
		if _send_retry_available and text == str(_send_pending.text) and recipient_id == int(_send_pending.to) and _active_channel == str(_send_pending.channel):
			_send_retry_available = false
			_retry_attempt = 0
			_open_socket()
			send_state_changed.emit("pending")
			return true
		return false
	if _ws == null:
		push_warning("[ChatManager] Cannot send - not connected")
		return false
	_refresh_connection_state_for_send()
	if not _connected:
		push_warning("[ChatManager] Cannot send - not connected")
		return false
	var random_hex := Crypto.new().generate_random_bytes(16).hex_encode()
	var nonce := nonce_override if nonce_override != "" else "%s-%s-%s-%s-%s" % [random_hex.substr(0, 8), random_hex.substr(8, 4), random_hex.substr(12, 4), random_hex.substr(16, 4), random_hex.substr(20, 12)]
	var intent := {"nonce": nonce, "text": text, "to": recipient_id, "channel": _active_channel}
	var wire_text: String = JSON.stringify(intent)
	var err: int = _ws.send_text(wire_text)
	if err != OK:
		push_warning("[ChatManager] Cannot send - websocket err=%d" % err)
		return false
	_send_pending = intent
	_send_retry_available = false
	send_state_changed.emit("pending")
	return true


func load_history(channel: String, recipient_id: int = 0) -> Array:
	var revision: int = _session_revision
	var key: String = "%d|%s|%d" % [revision, channel, recipient_id]
	if _history_flights.has(key):
		var existing: Dictionary = _history_flights[key]
		while not bool(existing.complete):
			await history_finished
		return existing.items.duplicate(true) if revision == _session_revision else []
	var flight: Dictionary = {"complete": false, "items": []}
	_history_flights[key] = flight
	var items: Array = await _load_history_once(channel, recipient_id)
	flight.items = items if revision == _session_revision else []
	flight.complete = true
	_history_flights.erase(key)
	history_finished.emit()
	return flight.items.duplicate(true)


func _load_history_once(channel: String, recipient_id: int = 0) -> Array:
	if channel == "room":
		return await _load_room_history(recipient_id)
	if not await _ensure_live_session():
		return []
	var revision := _session_revision
	var ticket := _live_ticket
	var more := true
	while more:
		var result := await _request_history("/chat/live?session=" + ticket.uri_encode() + "&channel=" + channel + "&after=%d" % int(_live_cursors.get(channel, _live_floor)))
		if revision != _session_revision or ticket != _live_ticket:
			return []
		if not result.get("ok", false):
			return []
		for item: Dictionary in result.get("items", []):
			_cache_live_message(channel, item)
		more = bool(result.get("has_more", false))
	var rows: Array = _live_cache.get(channel, []).duplicate(true)
	if channel == "private":
		rows = rows.filter(func(row: Dictionary) -> bool: return int(row.get("sender_id", 0)) == recipient_id or int(row.get("recipient_id", 0)) == recipient_id)
	return rows


func load_archived_history(channel: String, recipient_id: int = 0) -> Array:
	if channel == "room":
		return await _load_room_history(recipient_id)
	var path := ApiRoutes.CHAT_HISTORY + "?channel=" + channel.uri_encode() + "&limit=50"
	if channel == "private":
		if recipient_id <= 0:
			return []
		path = ApiRoutes.CHAT_PRIVATE_HISTORY + "?user_id=%d&other_id=%d&limit=50" % [AppState.user_id(), recipient_id]
	var result: Dictionary = await _request_history(path)
	if result.get("ok", false):
		var items: Variant = result.get("items", [])
		var history: Array = items.duplicate() if items is Array else []
		history.reverse()
		return history
	print("[ChatManager] History load failed: %s" % str(result.get("error", "")))
	return []


func _ensure_live_session() -> bool:
	if not _live_ticket.is_empty():
		return true
	if _live_opening:
		await live_session_ready
		return not _live_ticket.is_empty()
	if AppState.user_id() <= 0 or not NetworkManager.protected_session_available():
		return false
	_live_opening = true
	var revision := _session_revision
	var result := await NetworkManager.post_json("/chat/session", {})
	if revision == _session_revision:
		_live_opening = false
		if result.get("ok", false):
			_live_ticket = str(result.get("session", ""))
			_live_floor = int(result.get("cursor", 0))
		live_session_ready.emit()
	return revision == _session_revision and not _live_ticket.is_empty()


func _cache_live_message(channel: String, data: Dictionary) -> bool:
	var identifier := int(data.get("id", 0))
	if identifier <= int(_live_cursors.get(channel, _live_floor)) or _live_seen.has(identifier):
		return false
	_live_seen[identifier] = true
	_live_cursors[channel] = maxi(identifier, int(_live_cursors.get(channel, _live_floor)))
	var rows: Array = _live_cache.get(channel, [])
	rows.append(data.duplicate(true))
	rows.sort_custom(func(a: Dictionary, b: Dictionary) -> bool: return int(a.id) < int(b.id))
	if rows.size() > 1000:
		var removed: Dictionary = rows.pop_front()
		_live_seen.erase(int(removed.id))
	_live_cache[channel] = rows
	return true


func _request_history(path: String) -> Dictionary:
	return await NetworkManager.get_json(path)


func is_connected_to_chat() -> bool:
	return _connected


func active_channel() -> String:
	return _active_channel


func _process(delta: float) -> void:
	if AppState.user_id() > 0 and NetworkManager.polling_allowed():
		_system_remaining -= delta
		if _system_remaining <= 0 and not _system_loading:
			refresh_system_messages()
	if _inbox_watchers > 0 and NetworkManager.polling_allowed():
		_inbox_remaining -= delta
		if _inbox_remaining <= 0.0 and not _inbox_loading:
			refresh_inbox()
	if _retry_remaining >= 0.0:
		_retry_remaining -= delta
		if _retry_remaining <= 0.0:
			_retry_remaining = -1.0
			_open_socket()
	if _ws == null:
		return

	_ws.poll()
	var state := _ws.get_ready_state()

	match state:
		WebSocketPeer.STATE_OPEN:
			_retry_attempt = 0
			if not _connected:
				_connected = true
				connection_changed.emit(true)
				print("[ChatManager] WS connected: %s" % _active_channel)
				if not _send_pending.is_empty() and str(_send_pending.channel) == _active_channel:
					_ws.send_text(JSON.stringify(_send_pending))
			while _ws != null and _ws.get_available_packet_count() > 0:
				var pkt := _ws.get_packet()
				var text := pkt.get_string_from_utf8()
				_handle_incoming(text)
		WebSocketPeer.STATE_CLOSED:
			var code: int = _ws.get_close_code()
			var reason: String = _ws.get_close_reason()
			print("[ChatManager] WS closed code=%d reason=%s intentional=false" % [code, reason])
			if _connected:
				_connected = false
				connection_changed.emit(false)
				print("[ChatManager] WS disconnected: %s" % _active_channel)
			_ws = null
			if code == 1008:
				if _retry_attempt < 8:
					_retry_attempt += 1
					NetworkManager.refresh_auth_tokens()
				else:
					_schedule_reconnect()
			else:
				_schedule_reconnect()
		WebSocketPeer.STATE_CONNECTING:
			if Time.get_ticks_msec() - _connecting_since > 10000:
				_ws.close()
				_ws = null
				_schedule_reconnect()
	_expire_local_echoes()


func _schedule_reconnect() -> void:
	if _active_channel == "" or not NetworkManager.protected_session_available():
		return
	if _retry_attempt >= 8:
		_retry_remaining = -1.0
		_send_retry_available = not _send_pending.is_empty()
		if _send_retry_available:
			send_state_changed.emit("retryable")
		connection_changed.emit(false)
		return
	_retry_remaining = minf(30.0, pow(2.0, mini(_retry_attempt, 5)))
	_retry_attempt += 1
	connection_changed.emit(false)


func _handle_incoming(raw: String) -> void:
	var json := JSON.new()
	if json.parse(raw) == OK and json.data is Dictionary:
		var data: Dictionary = json.data
		if _active_channel == "room":
			if str(data.get("event", data.get("type", ""))) == "room_chat" and int(data.get("room_id", 0)) == _chat_room_id:
				message_received.emit("room", room_chat_message(data))
			return
		if _active_channel in ["general", "trade", "private"]:
			match str(data.get("type", "")):
				"cursor":
					return
				"stored":
					if str(data.get("nonce", "")) == str(_send_pending.get("nonce", "")):
						last_send_receipt = _send_pending.duplicate(true)
						_send_pending.clear()
						_send_retry_available = false
						send_state_changed.emit("stored")
						message_stored.emit(data)
					return
				"error":
					_send_pending.clear()
					_send_retry_available = false
					send_state_changed.emit("failed")
					return
			if _cache_live_message(_active_channel, data):
				message_received.emit(_active_channel, data)
			return
		if data.get("system_metadata") is Dictionary:
			_accept_system_message(data, true)
			return
		if str(data.get("type", "")) == "private_read":
			_inbox_remaining = 0.0
			return
		if _active_channel == "private" and str(data.get("type", "")) == "private":
			_inbox_remaining = 0.0
			data["sender_id"] = int(data.get("sender_id", data.get("from", AppState.user_id())))
			data["recipient_id"] = int(data.get("recipient_id", data.get("to", AppState.user_id())))
			if data.get("status", "") == "stored" and int(data["sender_id"]) == AppState.user_id():
				message_stored.emit(data)
		if _consume_pending_local_echo(data):
			print("[ChatManager] Duplicate local chat echo ignored channel=%s" % _active_channel)
			return
		message_received.emit(_active_channel, data)
	else:
		message_received.emit(_active_channel, {"text": raw, "channel": _active_channel})


func _refresh_connection_state_for_send() -> void:
	if _ws == null or _connected:
		return
	_ws.poll()
	if _ws.get_ready_state() == WebSocketPeer.STATE_OPEN:
		_connected = true
		connection_changed.emit(true)
		print("[ChatManager] WS connected before send: %s" % _active_channel)


func _register_pending_local_echo(data: Dictionary) -> void:
	_expire_local_echoes()
	var key: String = _local_echo_key(data)
	var pending: Array = _pending_local_echoes.get(key, [])
	pending.append(Time.get_ticks_msec())
	_pending_local_echoes[key] = pending


func _consume_pending_local_echo(data: Dictionary) -> bool:
	_expire_local_echoes()
	if str(data.get("type", "")) in ["error", "system"] or not data.has("sender_id"):
		return false
	var key: String = _local_echo_key(data)
	if not _pending_local_echoes.has(key):
		return false
	var pending: Array = _pending_local_echoes[key]
	pending.pop_front()
	if pending.is_empty():
		_pending_local_echoes.erase(key)
	return true


func _expire_local_echoes() -> void:
	var cutoff: int = Time.get_ticks_msec() - ECHO_TTL_MS
	for key in _pending_local_echoes.keys():
		var pending: Array = _pending_local_echoes[key]
		while not pending.is_empty() and int(pending[0]) < cutoff:
			pending.pop_front()
		if pending.is_empty():
			_pending_local_echoes.erase(key)


func _local_echo_key(data: Dictionary) -> String:
	var sender_id: int = int(data.get("sender_id", AppState.user_id()))
	var text: String = str(data.get("text", ""))
	var recipient_id: int = int(data.get("recipient_id", 0)) if _active_channel == "private" else 0
	return "%s|%d|%d|%s" % [_active_channel, sender_id, recipient_id, text]


func watch_inbox() -> void:
	_inbox_watchers += 1
	_inbox_remaining = 0.0


func unwatch_inbox() -> void:
	_inbox_watchers = maxi(0, _inbox_watchers - 1)


func inbox_items() -> Array:
	return _inbox.duplicate(true)


func unread_count() -> int:
	return _unread_count


func refresh_inbox() -> void:
	if _inbox_loading or not NetworkManager.protected_session_available():
		return
	_inbox_remaining = 0.5
	_inbox_loading = true
	var revision := _session_revision
	if not await _ensure_live_session():
		if revision == _session_revision:
			_inbox_loading = false
		return
	var result := await _request_history("/chat/live-inbox?session=" + _live_ticket.uri_encode())
	if revision != _session_revision:
		return
	_inbox_loading = false
	if result.get("ok", false):
		_inbox = result.get("items", [])
		_unread_count = int(result.get("unread_count", 0))
		inbox_changed.emit(_inbox, _unread_count)


func refresh_archived_inbox() -> void:
	if _inbox_loading or not NetworkManager.protected_session_available():
		return
	_inbox_loading = true
	_inbox_remaining = 5.0
	var revision: int = _session_revision
	var items: Array = []
	var offset: int = 0
	var count: int = 0
	while true:
		var result: Dictionary = await _request_history(ApiRoutes.CHAT_INBOX + "?limit=100&offset=%d" % offset)
		if revision != _session_revision:
			return
		var page: Variant = result.get("items", [])
		if not result.get("ok", false) or not (page is Array):
			_inbox_loading = false
			return
		items.append_array(page)
		offset += page.size()
		count = int(result.get("unread_count", 0))
		if offset >= int(result.get("total", offset)):
			break
		if page.is_empty():
			_inbox_loading = false
			return
	_inbox = items
	_unread_count = count
	_inbox_loading = false
	# Database IDs may commit out of order. An authoritative unread row can
	# therefore appear below a previously acknowledged cutoff.
	for item in _inbox:
		var sender_id: int = int(item.get("sender_id", 0))
		if int(item.get("last_delivery_id", 0)) <= int(_read_confirmed.get(sender_id, 0)):
			_read_confirmed.erase(sender_id)
	inbox_changed.emit(_inbox, _unread_count)


func mark_private_read(sender_id: int, through_delivery_id: int) -> void:
	if sender_id <= 0 or sender_id == AppState.user_id() or through_delivery_id <= int(_read_confirmed.get(sender_id, 0)):
		return
	_read_targets[sender_id] = maxi(through_delivery_id, int(_read_targets.get(sender_id, 0)))
	if _read_inflight.has(sender_id):
		return
	_read_inflight[sender_id] = true
	var revision: int = _session_revision
	while int(_read_targets.get(sender_id, 0)) > int(_read_confirmed.get(sender_id, 0)):
		var target: int = int(_read_targets[sender_id])
		var result: Dictionary = await _post_read({"sender_id": sender_id, "through_delivery_id": target})
		if revision != _session_revision:
			return
		if not result.get("ok", false):
			break
		_read_confirmed[sender_id] = target
		_inbox_remaining = 0.0
	_read_inflight.erase(sender_id)


func _post_read(payload: Dictionary) -> Dictionary:
	return await NetworkManager.post_json(ApiRoutes.CHAT_PRIVATE_READ, payload)


func _on_session_changed(_user_id: int) -> void:
	_room_sends.clear()
	_system_messages.clear()
	_system_seen.clear()
	_system_loading = false
	_system_remaining = 0.0
	_result_opening = false
	disconnect_current()
	_session_revision += 1
	_live_ticket = ""
	_live_floor = 0
	_live_opening = false
	_live_cursors.clear()
	_live_cache.clear()
	_live_seen.clear()
	_send_pending.clear()
	_parked_sends.clear()
	last_send_receipt.clear()
	_send_retry_available = false
	live_session_ready.emit()
	if _user_id > 0:
		_ensure_live_session.call_deferred()
	_inbox_loading = false
	_inbox_remaining = 0.0
	_inbox.clear()
	_unread_count = 0
	_read_targets.clear()
	_read_confirmed.clear()
	_read_inflight.clear()
	inbox_changed.emit([], 0)


func _on_auth_recovery_changed(state: String, _message: String) -> void:
	if state != "authenticated":
		_retry_remaining = -1.0
		if _ws != null:
			print("[ChatManager] WS closing intentional=true reason=session_recovery")
			_ws.close(1000, "session_recovery")
			_ws = null
		_connected = false
		connection_changed.emit(false)
	elif _active_channel != "" and _ws == null:
		_open_socket()
		_inbox_remaining = 0.0


func _on_connection_restored() -> void:
	# The socket gives up after eight attempts; a returned server deserves more.
	# A message whose delivery is unknown still waits for the player's own retry.
	if _active_channel != "" and _ws == null and not _send_retry_available:
		_retry_attempt = 0
		_retry_remaining = 0.0


func result_messages() -> Array:
	return _system_messages.duplicate(true)


func refresh_system_messages() -> void:
	if AppState.user_id() <= 0 or _system_loading or not NetworkManager.protected_session_available():
		return
	_system_loading = true
	_system_remaining = 5.0
	var revision: int = _session_revision
	var result: Dictionary = await NetworkManager.get_json("/chat/system-history?limit=200")
	if revision != _session_revision:
		return
	_system_loading = false
	if not result.get("ok", false):
		return
	var items: Array = result.get("items", [])
	items.reverse()
	var audible: Dictionary = {}
	for item: Variant in items:
		if item is Dictionary and _accept_system_message(item, false):
			if not bool(item.get("delivered", true)) and not _result_sound_was_played(item):
				audible = item
			_mark_result_sound_played(item)
	if not audible.is_empty():
		_play_result_sound(str(audible.system_metadata.outcome))


func _accept_system_message(data: Dictionary, audible: bool) -> bool:
	var value: Variant = data.get("system_metadata")
	if not value is Dictionary:
		return false
	var metadata: Dictionary = value
	var key: String = str(metadata.get("event_id", ""))
	if metadata.get("kind") != "battle_result" or key == "" or int(metadata.get("room_id", 0)) <= 0 or str(metadata.get("outcome", "")) not in ["victory", "defeat", "draw", "cancelled"]:
		return false
	if _system_seen.has(key):
		return false
	_system_seen[key] = true
	var message: Dictionary = data.duplicate(true)
	message["sender_id"] = 0
	message["type"] = "system"
	message["nickname"] = "System"
	_system_messages.append(message)
	if _system_messages.size() > 200:
		_system_messages.pop_front()
	battle_result_received.emit(message)
	if audible and not _result_sound_was_played(message):
		_play_result_sound(str(metadata.outcome))
		_mark_result_sound_played(message)
	return true


func _result_sound_key(message: Dictionary) -> String:
	return ServerConfig.base_url().sha256_text() + "|%d|" % AppState.user_id() + str(message.get("system_metadata", {}).get("event_id", ""))


func _result_sound_was_played(message: Dictionary) -> bool:
	if not _played_loaded:
		_played_results.load("user://result_sounds.cfg")
		_played_loaded = true
	return bool(_played_results.get_value("played", _result_sound_key(message), false))


func _mark_result_sound_played(message: Dictionary) -> void:
	_played_results.set_value("played", _result_sound_key(message), true)
	_played_results.save("user://result_sounds.cfg")


func _play_result_sound(outcome: String) -> void:
	if UIManager._current_scene_name in ["Arena", "CombatReplay"]:
		return
	if outcome not in ["victory", "defeat"] or not ClientSettings.result_sounds_enabled() or AudioServer.is_bus_mute(0):
		return
	if _result_audio == null:
		_result_audio = AudioStreamPlayer.new()
		_result_audio.volume_db = -16
		add_child(_result_audio)
	var pcm := PackedByteArray()
	pcm.resize(11024)
	var frequency: float = 880.0 if outcome == "victory" else 220.0
	for index: int in range(5512):
		var amplitude: int = int(9000 * sin(TAU * frequency * index / 22050.0) * (1.0 - float(index) / 5512.0))
		pcm.encode_s16(index * 2, amplitude)
	var stream := AudioStreamWAV.new()
	stream.format = AudioStreamWAV.FORMAT_16_BITS
	stream.mix_rate = 22050
	stream.data = pcm
	_result_audio.stream = stream
	_result_audio.play()


func open_result_replay(metadata: Dictionary) -> void:
	if _result_opening:
		return
	var known: Dictionary = {}
	for message: Dictionary in _system_messages:
		if message.get("system_metadata", {}).get("event_id") == metadata.get("event_id"):
			known = message
			break
	if known.is_empty() or not known.system_metadata.get("replay_available", false):
		result_load_failed.emit("Replay is unavailable for this result.")
		return
	_result_opening = true
	var epoch: int = AppState.session_epoch()
	var origin := ServerConfig.base_url()
	var page := UIManager._current_scene
	var room_id: int = int(known.system_metadata.room_id)
	var result: Dictionary = await NetworkManager.get_json(ApiRoutes.BATTLE_ROOM_RESULT % room_id)
	if epoch != AppState.session_epoch() or origin != ServerConfig.base_url() or page != UIManager._current_scene:
		_result_opening = false
		return
	if not result.get("ok", false):
		_result_opening = false
		result_load_failed.emit(str(result.get("error", "Unable to load result")))
		return
	var resolver := preload("res://scripts/combat_replay/CombatReplayLaunchResolver.gd").new()
	var launch: Dictionary = await resolver.resolve_launch_payload(room_id, result, {})
	_result_opening = false
	if epoch != AppState.session_epoch() or origin != ServerConfig.base_url() or page != UIManager._current_scene:
		return
	if str(launch.get("data_source", "")) != "backend.replay_endpoints" or not launch.has("replay_inputs") or str(launch.get("battle_uuid", "")) != str(known.system_metadata.get("battle_uuid", "")):
		result_load_failed.emit(str(launch.get("error", "Unable to load the matching recorded battle.")))
		return
	var battle_id := str(launch.battle_uuid)
	var notes := preload("res://scripts/arena/ArenaTacticMoments.gd").collect(launch.replay_inputs)
	preload("res://scripts/arena/ArenaText.gd").begin_view(room_id, battle_id, notes)
	launch["arena_autoplay"] = true
	launch["arena_return_result"] = true
	launch.erase("winner_team")
	launch.erase("result")
	AppState.set_replay_launch_payload(launch)
	NetworkManager.post_json("/chat/system-read", {"delivery_id": int(known.get("delivery_id", 0))})
	UIManager.navigate_to("CombatReplay")


func connect_room_channel(room_id: int) -> void:
	if room_id <= 0:
		return
	if _active_channel == "room" and _chat_room_id == room_id and _ws != null:
		return
	if _ws != null or _active_channel != "":
		disconnect_current()
	_active_channel = "room"
	_chat_room_id = room_id
	_open_socket()

func active_room_id() -> int:
	return _chat_room_id

static func room_chat_message(data: Dictionary) -> Dictionary:
	return {
		"id": int(data.get("id", data.get("message_id", 0))),
		"room_id": int(data.get("room_id", 0)),
		"sender_id": int(data.get("sender_user_id", data.get("sender_id", 0))),
		"nickname": str(data.get("sender_name", data.get("nickname", ""))),
		"text": str(data.get("text", "")),
		"created_at": str(data.get("created_at", "")),
	}

func _load_room_history(room_id: int) -> Array:
	if room_id <= 0:
		return []
	var revision: int = _session_revision
	var response: Dictionary = await _request_history((ApiRoutes.BATTLE_ROOM_CHAT_HISTORY % room_id) + "?limit=200")
	if revision != _session_revision or not response.get("ok", false):
		return []
	var total: int = int(response.get("total", 0))
	if total > 200:
		response = await _request_history((ApiRoutes.BATTLE_ROOM_CHAT_HISTORY % room_id) + "?limit=200&offset=%d" % (total - 200))
		if revision != _session_revision or not response.get("ok", false):
			return []
	var messages: Array = []
	for data: Variant in response.get("items", []):
		if data is Dictionary and int(data.get("room_id", room_id)) == room_id:
			messages.append(room_chat_message(data))
	return messages

func send_room_message(room_id: int, text: String) -> Dictionary:
	text = text.strip_edges()
	if room_id <= 0 or text.is_empty() or text.length() > MAX_MESSAGE_LENGTH:
		return {"ok": false, "error": "Invalid room message"}
	var revision: int = _session_revision
	var key: String = "%d:%d" % [revision, room_id]
	if _room_sends.has(key):
		return {"ok": false, "_busy": true}
	_room_sends[key] = true
	var response: Dictionary = await _post_room_message(room_id, text)
	_room_sends.erase(key)
	if revision != _session_revision:
		return {"ok": false, "_stale_session": true}
	return response

func _post_room_message(room_id: int, text: String) -> Dictionary:
	return await NetworkManager.post_json(ApiRoutes.BATTLE_ROOM_CHAT_MESSAGE % room_id, {"text": text})
