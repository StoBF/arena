extends Node
## Global application state — token storage, user identity, hero selection.

var _access_token: String = ""
var _refresh_token: String = ""
var _user: Dictionary = {}
var _active_hero_id: int = 0
var _pending_replay_launch_payload: Dictionary = {}


func store_tokens(access: String, refresh: String) -> void:
	_access_token = access
	_refresh_token = refresh
	print("[AppState] Tokens stored (access len=%d)" % access.length())


func clear_tokens() -> void:
	_access_token = ""
	_refresh_token = ""
	_user = {}
	_active_hero_id = 0
	_pending_replay_launch_payload = {}
	print("[AppState] Tokens cleared")


func access_token() -> String:
	return _access_token


func refresh_token() -> String:
	return _refresh_token


func is_logged_in() -> bool:
	return _access_token != ""


func set_user(data: Dictionary) -> void:
	_user = data
	print("[AppState] User set: id=%s user=%s" % [
		str(data.get("id", "?")),
		str(data.get("username", data.get("email", "?"))),
	])


## Strips HTTP/meta keys from NetworkManager's parsed GET /auth/me payload and stores the profile.
## Contract: GET /auth/me returns UserWithBalance (flat fields on the JSON object).
func consume_authenticated_me_response(me: Dictionary) -> Dictionary:
	if not me.get("ok", false):
		return {}
	var profile: Dictionary = me.duplicate(true)
	for meta_key: String in ["ok", "_status_code", "_raw", "error", "detail"]:
		profile.erase(meta_key)
	set_user(profile)
	return profile


func user_data() -> Dictionary:
	return _user


func display_name() -> String:
	var uname: String = str(_user.get("username", "")).strip_edges()
	if uname != "":
		return uname
	return str(_user.get("email", "Pilot"))


func user_id() -> int:
	return int(_user.get("id", 0))


func balance() -> String:
	return str(_user.get("balance", "0"))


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


func consume_replay_launch_payload() -> Dictionary:
	var payload: Dictionary = _pending_replay_launch_payload.duplicate(true)
	_pending_replay_launch_payload = {}
	return payload
