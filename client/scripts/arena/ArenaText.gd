extends RefCounted
## Arena reads the existing locale catalogues. No server or gameplay state lives here.
const LOCALES := ["en", "uk", "pl"]
const SETTINGS := "user://arena_ui.cfg"
static var locale: String = ""
static var _catalogues: Dictionary = {}
static var _viewer: Dictionary = {}
static var _return_ticket: Dictionary = {}
const Operation := preload("res://scripts/generation/GenerationOperation.gd")

# A queue request may commit after its HTTP response times out. Persist only
# the opaque request identity, never an auth token, command or match outcome.
static func _search_scope() -> String:
	var scope := _scope()
	return Operation.scope_key(str(scope[2]), int(scope[0]))

static func pending_search() -> Dictionary:
	var config := ConfigFile.new()
	if config.load(SETTINGS) != OK:
		return {}
	var ticket: Variant = config.get_value("search", _search_scope(), {})
	if not ticket is Dictionary or not Operation.valid_operation_id(str(ticket.get("key",""))) or not ticket.get("hero_id") is int or ticket.hero_id <= 0:
		return {}
	return ticket

static func remember_search(key: String, hero_id: int) -> void:
	if not Operation.valid_operation_id(key) or hero_id <= 0:
		return
	var config := ConfigFile.new()
	config.load(SETTINGS)
	config.set_value("search", _search_scope(), {"key":key, "hero_id":hero_id})
	config.save(SETTINGS)

static func forget_search(key: String) -> void:
	var config := ConfigFile.new()
	if not key.is_empty() and config.load(SETTINGS) == OK and config.get_value("search", _search_scope(), {}).get("key") == key:
		config.erase_section_key("search", _search_scope())
		config.save(SETTINGS)

static func _scope() -> Array:
	var tree := Engine.get_main_loop() as SceneTree
	var account := tree.root.get_node("AppState")
	var server := tree.root.get_node("ServerConfig")
	return [account.user_id(), account.session_epoch(), server.base_url()]

# One-use navigation ticket. The server result is always fetched again.
static func begin_view(room_id: int, battle_uuid: String, notes: Array) -> void:
	_return_ticket = {}
	_viewer = {"scope": _scope(), "room_id": room_id, "battle_uuid": battle_uuid, "moments": notes.duplicate(true)}

static func request_result(room_id: int, battle_uuid: String) -> void:
	if _viewer.get("scope") == _scope() and _viewer.get("room_id") == room_id and _viewer.get("battle_uuid") == battle_uuid:
		_return_ticket = _viewer
	_viewer = {}

static func take_result() -> Dictionary:
	var pending := _return_ticket
	_return_ticket = {}
	return pending if pending.get("scope") == _scope() else {}

static func refusal(response: Dictionary, fallback: String) -> String:
	var detail: Variant = response.get("detail", {})
	var code := str(detail.get("code", "") if detail is Dictionary else detail).to_upper()
	if "STALE" in code or "CONSENT" in code or "PLAN_VERSION" in code:
		return "arena_change_plan"
	if "HERO" in code or "ACTIVITY" in code:
		return "arena_hero_busy"
	if int(response.get("_status_code", 0)) == 404:
		return "arena_room_busy"
	if int(response.get("_status_code", 0)) in [0, 500, 502, 503, 504]:
		return "arena_connection_retry"
	return fallback

# Why an own hero cannot be placed, in server terms. Empty means it can.
static func hero_block(hero: Dictionary, room_id: int) -> String:
	if hero.get("available_for_gameplay", true) == true:
		return ""
	if hero.get("is_dead", false) == true or hero.get("is_permadead", false) == true:
		return text("arena_busy_dead")
	var activity := str(hero.get("activity", ""))
	if activity == "room":
		var held := int(hero.get("activity_room_id", 0)) if hero.get("activity_room_id") != null else 0
		return "" if held > 0 and held == room_id else text("arena_busy_room", {"room": held}) if held > 0 else text("arena_hero_unavailable")
	if activity in ["queue", "raid", "healing", "listing", "practice"]:
		return text("arena_busy_" + activity)
	return text("arena_busy_listing") if hero.get("is_on_auction", false) == true else text("arena_hero_unavailable")

static func current_locale() -> String:
	if locale.is_empty():
		var config := ConfigFile.new()
		config.load(SETTINGS)
		var preferred := str(config.get_value("display", "locale", OS.get_locale_language()))
		locale = preferred if LOCALES.has(preferred) else "en"
	return locale

static func set_locale(value: String) -> void:
	if not LOCALES.has(value):
		return
	locale = value
	var config := ConfigFile.new()
	config.load(SETTINGS)
	config.set_value("display", "locale", value)
	config.save(SETTINGS)

static func text(key: String, values: Dictionary = {}) -> String:
	var selected := current_locale()
	for code in ["en", selected]:
		if not _catalogues.has(code):
			var parsed: Variant = JSON.parse_string(FileAccess.get_file_as_string("res://locales/%s.json" % code))
			_catalogues[code] = parsed if parsed is Dictionary else {}
	var message: String = str(_catalogues[selected].get(key, _catalogues.en.get(key, key)))
	return message.format(values)

static func remember_room(user_id: int, room_id: int) -> void:
	if user_id <= 0:
		return
	var config := ConfigFile.new()
	config.load(SETTINGS)
	config.set_value("rooms", str(_scope()[2]).sha256_text() + "_" + str(user_id), room_id)
	config.save(SETTINGS)

static func remembered_room(user_id: int) -> int:
	var config := ConfigFile.new()
	config.load(SETTINGS)
	return int(config.get_value("rooms", str(_scope()[2]).sha256_text() + "_" + str(user_id), 0)) if user_id > 0 else 0
