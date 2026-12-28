extends Node
## Global application state — token storage, user identity, hero selection.

var _access_token: String = ""
var _refresh_token: String = ""
var _user: Dictionary = {}
var _active_hero_id: int = 0
var _pending_replay_launch_payload: Dictionary = {}

signal session_changed(user_id: int)
signal tokens_changed()
signal account_changed()
var _session_epoch: int = 0
var _account_request: int = 0 # The newest account answer in use, by request number.


func store_tokens(access: String, refresh: String, same_session: bool = false) -> void:
	if not same_session:
		_session_epoch += 1
		var had_user := user_id() != 0
		_user = {}
		_active_hero_id = 0
		_pending_replay_launch_payload = {}
		if had_user:
			session_changed.emit(0)
	_access_token = access
	_refresh_token = refresh
	tokens_changed.emit()
	print("[AppState] Tokens stored (access len=%d)" % access.length())


func session_epoch() -> int:
	return _session_epoch


func clear_tokens() -> void:
	_session_epoch += 1
	_access_token = ""
	_refresh_token = ""
	_user = {}
	_active_hero_id = 0
	_pending_replay_launch_payload = {}
	session_changed.emit(0)
	tokens_changed.emit()
	print("[AppState] Tokens cleared")


func access_token() -> String:
	return _access_token


func refresh_token() -> String:
	return _refresh_token


func is_logged_in() -> bool:
	return _access_token != ""


func set_user(data: Dictionary) -> void:
	var previous_id: int = user_id()
	_user = data
	if previous_id != user_id():
		session_changed.emit(user_id())
	print("[AppState] User set: id=%s nickname=%s" % [
		str(data.get("id", "?")),
		str(data.get("nickname", data.get("email", "?"))),
	])
	account_changed.emit()


## Strips HTTP/meta keys from NetworkManager's parsed GET /auth/me payload and stores the profile.
## Contract: GET /auth/me returns UserWithBalance (flat fields on the JSON object).
func consume_authenticated_me_response(me: Dictionary) -> Dictionary:
	if not me.get("ok", false):
		return {}
	# Requests are numbered when sent. The answer to an older one may arrive after
	# a newer one; it must not bring the old balance back.
	var request: int = int(me.get("_request_id", 0))
	if request > 0:
		if request < _account_request:
			return _user.duplicate(true)
		_account_request = request
	var profile: Dictionary = me.duplicate(true)
	for meta_key: String in ["ok", "_status_code", "_raw", "error", "detail"]:
		profile.erase(meta_key)
	set_user(profile)
	return profile


func user_data() -> Dictionary:
	return _user


func display_name() -> String:
	# Legacy profiles may legitimately have a null nickname. Do not render
	# Variant's '<null>' string, or expose a private email as a public identity.
	for key: String in ["nickname", "username"]:
		var value: Variant = _user.get(key)
		if value is String and not value.strip_edges().is_empty():
			return value.strip_edges()
	return "Pilot"


func user_id() -> int:
	return int(_user.get("id", 0))


func balance() -> String:
	return str(_user.get("balance", "0"))


## Coins held by the server for open bets and bids. They are still part of balance().
func reserved() -> String:
	return str(_user.get("reserved", "0"))


func set_active_hero_id(hero_id: int) -> void:
	if _active_hero_id != hero_id:
		_active_hero_id = hero_id
		EventBus.active_hero_changed.emit(hero_id)
		print("[AppState] Active hero set: id=%d" % hero_id)


func active_hero_id() -> int:
	return _active_hero_id


func set_replay_launch_payload(payload: Dictionary) -> void:
	_pending_replay_launch_payload = payload.duplicate(true)
	print("[AppState] Replay launch payload stored room_id=%s source=%s" % [
		str(_pending_replay_launch_payload.get("room_id", "?")),
		str(_pending_replay_launch_payload.get("data_source", "unknown")),
	])


func has_pending_arena_view() -> bool:
	return _pending_replay_launch_payload.get("arena_return_result", false) == true


func consume_replay_launch_payload() -> Dictionary:
	var payload: Dictionary = _pending_replay_launch_payload.duplicate(true)
	_pending_replay_launch_payload = {}
	return payload
