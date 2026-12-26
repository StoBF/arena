extends Node
## Chat system: REST history via GET /chat/history + WebSocket channels.
## Contract: ChatMessageOut { id, channel, sender_id, recipient_id, text, created_at, username }
## WS broadcast: { text, channel, sender_id, username }

var _ws: WebSocketPeer = null
var _active_channel: String = ""
var _connected: bool = false

signal message_received(channel: String, data: Dictionary)
signal connection_changed(connected: bool)


func _ready() -> void:
	print("[ChatManager] Ready")


func connect_channel(channel: String) -> void:
	disconnect_current()

	var ws_path: String
	match channel:
		"general": ws_path = ApiRoutes.WS_GENERAL
		"trade":   ws_path = ApiRoutes.WS_TRADE
		"private": ws_path = ApiRoutes.WS_PRIVATE
		_:
			push_error("[ChatManager] Unknown channel: %s" % channel)
			return

	_active_channel = channel
	var token := AppState.access_token()
	var url := ApiRoutes.WS_BASE_URL + ws_path + "?token=" + token

	_ws = WebSocketPeer.new()
	var err := _ws.connect_to_url(url)
	if err != OK:
		push_error("[ChatManager] WS connect failed: %d" % err)
		_ws = null
		return

	_connected = false
	print("[ChatManager] Connecting WS: %s" % channel)


func disconnect_current() -> void:
	if _ws != null:
		_ws.close()
		_ws = null
	if _connected:
		_connected = false
		connection_changed.emit(false)
	_active_channel = ""


func send_message(text: String) -> void:
	if _ws == null or not _connected:
		push_warning("[ChatManager] Cannot send — not connected")
		return
	_ws.send_text(text)


func load_history(channel: String) -> Array:
	if channel == "private":
		return []
	var path := ApiRoutes.CHAT_HISTORY + "?channel=" + channel + "&limit=50"
	var result: Dictionary = await NetworkManager.get_json(path)
	if result.get("ok", false):
		var items: Variant = result.get("items", [])
		return items if items is Array else []
	print("[ChatManager] History load failed: %s" % str(result.get("error", "")))
	return []


func active_channel() -> String:
	return _active_channel


func _process(_delta: float) -> void:
	if _ws == null:
		return

	_ws.poll()
	var state := _ws.get_ready_state()

	match state:
		WebSocketPeer.STATE_OPEN:
			if not _connected:
				_connected = true
				connection_changed.emit(true)
				print("[ChatManager] WS connected: %s" % _active_channel)
			while _ws.get_available_packet_count() > 0:
				var pkt := _ws.get_packet()
				var text := pkt.get_string_from_utf8()
				_handle_incoming(text)
		WebSocketPeer.STATE_CLOSED:
			if _connected:
				_connected = false
				connection_changed.emit(false)
				print("[ChatManager] WS disconnected: %s" % _active_channel)
			_ws = null


func _handle_incoming(raw: String) -> void:
	var json := JSON.new()
	if json.parse(raw) == OK and json.data is Dictionary:
		message_received.emit(_active_channel, json.data)
	else:
		message_received.emit(_active_channel, {"text": raw, "channel": _active_channel})
