class_name RaidClientFlow
extends RefCounted

## Product-facing adapter for the canonical Raid V2 lifecycle.
##
## This class is intentionally a projection client: every mutation contains
## only player intent, while winner/contribution/reward/seed/eligibility values
## are accepted only from the server result and replay contracts.

const ApiRoutesScript := preload("res://core/ApiRoutes.gd")
const ReplayLoaderScript := preload("res://scripts/combat_replay/CombatReplayLoader.gd")
const Identity := preload("res://scripts/generation/GenerationOperation.gd")

signal state_changed(state: String, snapshot: Dictionary)
signal flow_error(code: String, message: String)

enum RaidState {
	CATALOG,
	BOSS_DETAILS,
	ROOM_LIST,
	ROOM_LOBBY,
	LOCKED,
	STARTING,
	IN_COMBAT,
	PROCESSING_RESULT,
	RESULT,
	REPLAY_AVAILABLE,
	ERROR,
}

const STATE_NAMES := {
	RaidState.CATALOG: "CATALOG",
	RaidState.BOSS_DETAILS: "BOSS_DETAILS",
	RaidState.ROOM_LIST: "ROOM_LIST",
	RaidState.ROOM_LOBBY: "ROOM_LOBBY",
	RaidState.LOCKED: "LOCKED",
	RaidState.STARTING: "STARTING",
	RaidState.IN_COMBAT: "IN_COMBAT",
	RaidState.PROCESSING_RESULT: "PROCESSING_RESULT",
	RaidState.RESULT: "RESULT",
	RaidState.REPLAY_AVAILABLE: "REPLAY_AVAILABLE",
	RaidState.ERROR: "ERROR",
}

var state: RaidState = RaidState.CATALOG
var snapshot: Dictionary = {}
var catalog: Dictionary = {}
var calendar: Array[Dictionary] = []
var boss_details: Dictionary = {}
var room: Dictionary = {}
var result: Dictionary = {}
var contribution: Dictionary = {}
var rewards: Dictionary = {}
var replay_package: Dictionary = {}
var last_error: Dictionary = {}
var busy := false
var storage_path := "user://raid_client.cfg"
var _view_revision := 0
var _selected_boss := ""


func state_name() -> String:
	return str(STATE_NAMES.get(state, "ERROR"))


func load_catalog() -> Dictionary:
	_begin_view()
	var response := await _guarded_get(ApiRoutesScript.RAID_V2_CATALOG)
	if not _accept(response):
		return response
	if response.has("feature_enabled") and not bool(response.get("feature_enabled")):
		return _fail("RAID_FEATURE_DISABLED", "Raid is currently unavailable.", 503)
	catalog = response.duplicate(true)
	_set_state(RaidState.CATALOG, catalog)
	return catalog


func load_calendar() -> Dictionary:
	var response := await _guarded_get(ApiRoutesScript.RAID_V2_CALENDAR)
	if not _accept(response):
		return response
	calendar.clear()
	for item in _array(response.get("items", response)):
		if item is Dictionary:
			calendar.append((item as Dictionary).duplicate(true))
	var payload := {"items": calendar.duplicate(true)}
	_set_state(RaidState.CATALOG, payload)
	return payload


func select_boss(identity_id: String) -> Dictionary:
	_begin_view(identity_id)
	var response := await _guarded_get(ApiRoutesScript.RAID_V2_BOSS_DETAILS % identity_id)
	if not _accept(response):
		return response
	boss_details = response.duplicate(true)
	_set_state(RaidState.BOSS_DETAILS, boss_details)
	return boss_details


func load_incarnation(incarnation_id: String) -> Dictionary:
	var response := await _guarded_get(ApiRoutesScript.RAID_V2_INCARNATION % incarnation_id)
	if not _accept(response):
		return response
	_set_state(RaidState.BOSS_DETAILS, response)
	return response


func list_rooms(filters: Dictionary = {}) -> Dictionary:
	_begin_view(_selected_boss)
	var query := ""
	if filters.has("state"):
		query = "?state=" + str(filters.get("state"))
	var response := await _guarded_get(ApiRoutesScript.RAID_V2_ROOMS + query)
	if not _accept(response):
		return response
	_set_state(RaidState.ROOM_LIST, response)
	return response


func create_room(incarnation_id: String, category: String, clan_id: int = 0) -> Dictionary:
	var body := {"incarnation_id": incarnation_id, "category": category}
	if clan_id > 0:
		body["clan_id"] = clan_id
	var response := await _post(ApiRoutesScript.RAID_V2_ROOMS, body)
	if not _accept(response):
		return response
	room = response.duplicate(true)
	_set_state(RaidState.ROOM_LOBBY, room)
	return await refresh_room(str(room.get("id", "")))


func retry_pending_create() -> Dictionary:
	var saved := _pending_create()
	if saved.is_empty() or saved.has("corrupt"):
		return _fail("RAID_CREATE_UNCONFIRMED", "There is no readable saved room request to retry.", 409)
	var body: Dictionary = saved.body
	# Retry is an explicit recovery of the original intent, never current-boss
	# discovery or a request to retarget the stored operation to a successor.
	return await create_room(str(body.get("incarnation_id", "")), str(body.get("category", "")), int(body.get("clan_id", 0)))


func join_room(room_id: String, hero_id: int, clan_id: int = 0, owner_epoch: int = 0) -> Dictionary:
	var body := {"hero_id": hero_id}
	if owner_epoch > 1:
		body["expected_owner_epoch"] = owner_epoch
	if clan_id > 0:
		body["clan_id"] = clan_id
	var response := await _post(ApiRoutesScript.RAID_V2_ROOM_JOIN % room_id, body)
	if not _accept(response):
		return response
	return await refresh_room(room_id)


func reserve_hero(room_id: String, hero_id: int, clan_id: int = 0, owner_epoch: int = 0) -> Dictionary:
	return await join_room(room_id, hero_id, clan_id, owner_epoch)


func leave_room(room_id: String, hero_id: int) -> Dictionary:
	var response := await _post(ApiRoutesScript.RAID_V2_ROOM_LEAVE % room_id, {"hero_id": hero_id})
	if _accept(response):
		await refresh_room(room_id)
	return response


func queue_room(room_id: String) -> Dictionary:
	return await _room_command(ApiRoutesScript.RAID_V2_ROOM_QUEUE % room_id, {}, room_id)


func set_ready(room_id: String, hero_id: int, ready: bool = true, seen_version: int = 0, seen_lock: String = "") -> Dictionary:
	# Only send what was shown when the player clicked. A stale snapshot
	# triggers a read and a new explicit decision, never an automatic retry.
	var version := 0
	var lock_id := str(room.get("lock_id", ""))
	var context := _context()
	if str(room.get("id", "")) != room_id:
		return {"ok": false, "_stale": true}
	for member: Dictionary in room.get("participants", []):
		if int(member.get("user_id", 0)) == int(context.user_id) and int(member.get("hero_id", 0)) == hero_id and str(member.get("participant_state", "")) == "ACTIVE":
			version = int(member.get("readiness_state_version", 0))
			break
	if version < 1 or lock_id.is_empty() or (seen_version > 0 and seen_version != version) or (not seen_lock.is_empty() and lock_id != seen_lock):
		await refresh_room(room_id)
		return {"ok": false, "code": "READINESS_STALE", "_status_code": 409}
	var response := await _post(ApiRoutesScript.RAID_V2_ROOM_READY % room_id, {
		"hero_id": hero_id, "ready": ready, "expected_readiness_version": version, "expected_lock_id": lock_id})
	if not _same_context(context) or response.get("_busy", false):
		return response
	if not _accept(response):
		await refresh_room(room_id)
		return response
	return await refresh_room(room_id)


func lock_room(room_id: String) -> Dictionary:
	return await _room_command(ApiRoutesScript.RAID_V2_ROOM_LOCK % room_id, {}, room_id)


func start_room(room_id: String, early: bool = false) -> Dictionary:
	return await _room_command(ApiRoutesScript.RAID_V2_ROOM_START % room_id, {"early": early}, room_id)


func cancel_room(room_id: String, reason: String = "player_cancel") -> Dictionary:
	return await _room_command(ApiRoutesScript.RAID_V2_ROOM_CANCEL % room_id, {"reason": reason}, room_id)


func _room_command(path: String, body: Dictionary, room_id: String) -> Dictionary:
	var response := await _post(path, body)
	if not _accept(response):
		return response
	return await refresh_room(room_id)


func refresh_room(room_id: String = "") -> Dictionary:
	var target := room_id
	if target == "":
		target = str(room.get("id", ""))
	if target == "":
		return _fail("RAID_ROOM_REQUIRED", "A canonical room id is required.", 422)
	_select_room(target)
	var response := await _guarded_get(ApiRoutesScript.RAID_V2_ROOM % target)
	if not _accept(response):
		return response
	if str(response.get("id", "")) != target or int(response.get("state_version", 0)) < int(room.get("state_version", 0)):
		return {"ok": false, "_stale": true}
	room = response.duplicate(true)
	_save_room_id(str(room.get("id", "")))
	var room_state := str(room.get("state", "PREPARING"))
	match room_state:
		"LOCKED": _set_state(RaidState.LOCKED, room)
		"READY_COUNTDOWN": _set_state(RaidState.STARTING, room)
		"STARTING", "IN_COMBAT", "FAILED_RETRYABLE": _set_state(RaidState.IN_COMBAT, room)
		"COMPLETED", "FAILED_TERMINAL":
			if str(result.get("room_id", "")) == target:
				_set_state(RaidState.RESULT, result)
			else:
				_set_state(RaidState.PROCESSING_RESULT, room)
		_: _set_state(RaidState.ROOM_LOBBY, room)
	return room


func load_result(room_id: String = "") -> Dictionary:
	var target := _room_id(room_id)
	if target == "":
		return _fail("RAID_ROOM_REQUIRED", "A canonical room id is required.", 422)
	_remember_room_id(target)
	_set_state(RaidState.PROCESSING_RESULT, room)
	var response := await _guarded_get(ApiRoutesScript.RAID_V2_ROOM_RESULT % target)
	if not _accept(response):
		return response
	result = response.duplicate(true)
	if str(room.get("state", "")) == "COMPLETED" and str(room.get("id", "")) == target and str(result.get("room_id", "")) == target:
		_remember_completed_room(target)
	_set_state(RaidState.RESULT, result)
	return result


func load_contribution(room_id: String = "") -> Dictionary:
	var target := _room_id(room_id)
	if target == "":
		return _fail("RAID_ROOM_REQUIRED", "A canonical room id is required.", 422)
	_remember_room_id(target)
	var response := await _guarded_get(ApiRoutesScript.RAID_V2_ROOM_CONTRIBUTION % target)
	if _accept(response):
		contribution = response.duplicate(true)
	return response


func load_rewards(room_id: String = "") -> Dictionary:
	var target := _room_id(room_id)
	if target == "":
		return _fail("RAID_ROOM_REQUIRED", "A canonical room id is required.", 422)
	_remember_room_id(target)
	var response := await _guarded_get(ApiRoutesScript.RAID_V2_ROOM_REWARDS % target)
	if _accept(response):
		rewards = response.duplicate(true)
	return response


func load_settlement(room_id: String = "") -> Dictionary:
	var target := _room_id(room_id)
	if target == "":
		return _fail("RAID_ROOM_REQUIRED", "A canonical room id is required.", 422)
	_remember_room_id(target)
	return await _guarded_get(ApiRoutesScript.RAID_V2_ROOM_SETTLEMENT % target)


func load_replay(room_id: String = "") -> Dictionary:
	var target := _room_id(room_id)
	if target == "":
		return _fail("RAID_ROOM_REQUIRED", "A canonical room id is required.", 422)
	_remember_room_id(target)
	var response := await _guarded_get(ApiRoutesScript.RAID_V2_ROOM_REPLAY % target)
	if not _accept(response):
		return response
	# History can also contain the canonical server's older Raid adapter.
	# Do not promote generic Arena packages or rewrite their persisted mode.
	var manifest: Variant = response.get("manifest")
	var initial: Variant = manifest.get("initial_state") if manifest is Dictionary else null
	var battle_uuid := str(response.get("battle_uuid", ""))
	if str(response.get("room_id", "")) != target or not Identity.valid_operation_id(battle_uuid) or not manifest is Dictionary or not initial is Dictionary or not _raid_history_contract(manifest, initial, target) or str(manifest.get("battle_uuid", "")) != battle_uuid or str(initial.get("battle_uuid", "")) != battle_uuid or (not result.is_empty() and str(result.get("battle_uuid", "")) != battle_uuid):
		return _fail("RAID_REPLAY_UNSUPPORTED", "Missing or mismatched canonical Raid replay identity.", 422)
	var loader := ReplayLoaderScript.new()
	var package := loader.load_replay_package(manifest, response.get("events", []), response.get("checkpoints", []))
	if not bool(package.get("ok", false)):
		return _fail("RAID_REPLAY_UNSUPPORTED", str(package.get("error", "Replay package is not supported.")), 422)
	replay_package = package
	_set_state(RaidState.REPLAY_AVAILABLE, package)
	return package


static func _raid_history_contract(manifest: Dictionary, initial: Dictionary, room_uuid: String = "") -> bool:
	if manifest.get("mode") != initial.get("mode"):
		return false
	if initial.get("mode") == "raid":
		# The normal Loader validates the exact capabilities and versions.
		return manifest.get("combat_profile") != null
	if initial.get("mode") not in ["one_v_one", "five_v_five"] or manifest.get("combat_profile") != null or initial.get("combat_profile") != null:
		return false
	if initial.get("sim_version") != "raid-combat-v2-adapter-1" or manifest.get("sim_version") != initial.sim_version:
		return false
	# The adapter's inner room_id is the optional numeric legacy_room_id.
	# Without one, the authorized outer Raid envelope must identify the room.
	if initial.get("room_id") != manifest.get("room_id"):
		return false
	var legacy_id: Variant = initial.get("room_id")
	if legacy_id == null:
		if not Identity.valid_operation_id(room_uuid):
			return false
	elif not (legacy_id is int or legacy_id is float) or legacy_id < 1 or floor(legacy_id) != legacy_id:
		return false
	for field: String in ["arena_id", "arena_version", "arena_checksum", "snapshot_checksum"]:
		if initial.get(field) == null or initial.get(field) != manifest.get(field):
			return false
	var sides: Variant = initial.get("team_directives")
	if not sides is Dictionary or not sides.get("b") is Dictionary or sides.b.get("actor_type") != "raid_boss":
		return false
	if not sides.get("a") is Dictionary or not sides.a.has("raid_category") or not initial.get("participants") is Array:
		return false
	var raiders := 0
	var bosses := 0
	for participant: Variant in initial.participants:
		if not participant is Dictionary:
			return false
		if participant.get("team_id") == "a":
			raiders += 1
		elif participant.get("team_id") == "b" and participant.get("snapshot_diagnostics") is Dictionary and participant.snapshot_diagnostics.get("actor_type") == "raid_boss" and str(participant.get("combatant_id", "")).begins_with("raid-boss:"):
			bosses += 1
		else:
			return false
	return bosses == 1 and raiders >= 1 and raiders <= 5 and initial.mode == ("one_v_one" if raiders == 1 else "five_v_five")


static func sponsorship_reference_valid(reference: Variant, package: Dictionary) -> bool:
	if not reference is Dictionary or reference.size() != 3 or not reference.has_all(["context", "raid_room_id", "battle_uuid"]) or reference.get("context") != "raid":
		return false
	for field: String in ["raid_room_id", "battle_uuid"]:
		var value: Variant = reference.get(field)
		if not value is String or value != value.to_lower() or not Identity.valid_operation_id(value):
			return false
	var manifest: Variant = package.get("manifest")
	var initial: Variant = manifest.get("initial_state") if manifest is Dictionary else null
	return package.get("ok", false) == true and manifest is Dictionary and initial is Dictionary and manifest.get("mode") == "raid" and initial.get("mode") == "raid" and manifest.get("battle_uuid") == reference.battle_uuid and initial.get("battle_uuid") == reference.battle_uuid


func replay_sponsorship_reference() -> Dictionary:
	# Presentation-only descriptor, constructed after the authorized canonical
	# envelope and saved result have agreed. The replay package stays untouched.
	var reference := {"context": "raid", "raid_room_id": str(room.get("id", "")), "battle_uuid": str(result.get("battle_uuid", ""))}
	if str(result.get("room_id", "")) != reference.raid_room_id or not sponsorship_reference_valid(reference, replay_package):
		return {}
	return reference


func reconnect(room_id: String = "") -> Dictionary:
	var room_response := await refresh_room(room_id)
	if not bool(room_response.get("ok", true)):
		return room_response
	var room_state := str(room.get("state", ""))
	if room_state in ["COMPLETED", "FAILED_TERMINAL"]:
		await load_result(_room_id(room_id))
		await load_contribution(_room_id(room_id))
		await load_rewards(_room_id(room_id))

	return {"ok": true, "room": room, "result": result, "rewards": rewards, "replay": replay_package}


func _room_id(explicit: String) -> String:
	return explicit if explicit != "" else str(room.get("id", ""))


func _remember_room_id(room_id: String) -> void:
	if room_id != "":
		_select_room(room_id)


func _request_get(path: String) -> Dictionary:
	var network := _network_manager()
	if network == null:
		return {"ok": false, "error": "NetworkManager is unavailable.", "_status_code": 0}
	return await network.get_json(path)


func _guarded_get(path: String) -> Dictionary:
	var context := _context()
	var response := await _request_get(path)
	return response if _same_context(context) else {"ok": false, "_stale": true}


func _post(path: String, body: Dictionary) -> Dictionary:
	if busy:
		return {"ok": false, "_busy": true}
	var context := _context()
	var key := Identity.new_operation_id()
	var creating := path == ApiRoutesScript.RAID_V2_ROOMS
	if creating:
		var saved := _pending_create()
		if saved.has("corrupt") or (not saved.is_empty() and saved.get("body") != body):
			return _fail("RAID_CREATE_UNCONFIRMED", "Check or retry the saved room creation first.", 409)
		if not saved.is_empty():
			key = str(saved.key)
		elif not _write_create({"key": key, "body": body.duplicate(true)}):
			return _fail("RAID_STORAGE_ERROR", "The room request could not be saved.", 0)
	busy = true
	var response := await _request_post(path, body, PackedStringArray(["Idempotency-Key: " + key]))
	if not _same_context(context):
		busy = false
		return {"ok": false, "_stale": true}
	if creating:
		if not response.get("ok", false):
			# A lost create response can follow a commit. This lookup never writes.
			var listed := await _guarded_get(ApiRoutesScript.RAID_V2_ROOMS)
			if not _same_context(context):
				busy = false
				return {"ok": false, "_stale": true}
			if listed.get("ok", false) and listed.get("items") is Array:
				for raw: Variant in listed.items:
					if raw is Dictionary and str(raw.get("room_idempotency_key", "")) == key and int(raw.get("creator_user_id", 0)) == int(context.user_id) and str(raw.get("incarnation_id", "")) == str(body.get("incarnation_id", "")):
						response = raw.duplicate(true)
						response.ok = true
				if not response.get("ok", false) and int(response.get("_status_code", 0)) in [400, 403, 404, 422]:
					_write_create({})
		if response.get("ok", false):
			if not _write_create({}, str(response.get("id", ""))):
				busy = false
				return _fail("RAID_STORAGE_ERROR", "The accepted room could not be saved; retry uses the original request.", 0)
	busy = false
	return response


func _request_post(path: String, body: Dictionary, headers: PackedStringArray) -> Dictionary:
	var network := _network_manager()
	if network == null:
		return {"ok": false, "error": "NetworkManager is unavailable.", "_status_code": 0}
	if path.ends_with("/ready") and not network.protected_session_available():
		return {"ok": false, "_stale": true}
	return await network.post_json(path, body, headers)


func _context() -> Dictionary:
	var tree := Engine.get_main_loop() as SceneTree
	var app: Node = tree.root.get_node_or_null("AppState") if tree != null else null
	var config: Node = tree.root.get_node_or_null("ServerConfig") if tree != null else null
	return {"user_id": app.user_id() if app != null else 0, "token": app.access_token() if app != null else "", "origin": config.base_url() if config != null else "", "revision": _view_revision}


func _same_context(context: Dictionary) -> bool:
	return context == _context()


func _begin_view(boss_id := "") -> void:
	_view_revision += 1
	_selected_boss = boss_id
	room.clear()
	result.clear()
	contribution.clear()
	rewards.clear()
	replay_package.clear()


func _select_room(room_id: String) -> void:
	if str(room.get("id", "")) != room_id:
		_begin_view(_selected_boss)
		room = {"id": room_id}


func _scope() -> String:
	var context := _context()
	return Identity.scope_key(str(context.origin), int(context.user_id))


func saved_room_id() -> String:
	var config := ConfigFile.new()
	if config.load(storage_path) != OK:
		return ""
	var value := str(config.get_value("rooms", _scope(), ""))
	return value if Identity.valid_operation_id(value) else ""


func other_completed_room_id() -> String:
	var config := ConfigFile.new()
	if config.load(storage_path) != OK:
		return ""
	var value := str(config.get_value("previous_completed", _scope(), ""))
	return value if value != saved_room_id() and Identity.valid_operation_id(value) else ""


func _retain_completed_room(config: ConfigFile, next_room: String) -> void:
	var previous := str(config.get_value("rooms", _scope(), ""))
	if previous != next_room and Identity.valid_operation_id(previous) and previous == str(config.get_value("completed", _scope(), "")):
		config.set_value("previous_completed", _scope(), previous)


func _remember_completed_room(room_id: String) -> void:
	var config := ConfigFile.new()
	if config.load(storage_path) != OK:
		return
	# Reading the other verified result must not replace the current saved room.
	if room_id == str(config.get_value("previous_completed", _scope(), "")) and room_id != str(config.get_value("rooms", _scope(), "")):
		return
	if str(config.get_value("completed", _scope(), "")) != room_id:
		config.set_value("completed", _scope(), room_id)
		config.save(storage_path)


func _save_room_id(room_id: String) -> bool:
	if not Identity.valid_operation_id(room_id):
		return false
	var config := ConfigFile.new()
	var error := config.load(storage_path)
	if error != OK and error != ERR_FILE_NOT_FOUND:
		return false
	if str(config.get_value("rooms", _scope(), "")) == room_id:
		return true
	if str(room.get("state", "")) == "COMPLETED" and room_id == str(config.get_value("previous_completed", _scope(), "")):
		return true
	_retain_completed_room(config, room_id)
	config.set_value("rooms", _scope(), room_id)
	return config.save(storage_path) == OK


func _pending_create() -> Dictionary:
	var config := ConfigFile.new()
	var error := config.load(storage_path)
	if error == ERR_FILE_NOT_FOUND:
		return {}
	if error != OK:
		return {"corrupt": true}
	var value: Variant = config.get_value("create", _scope(), {})
	if not value is Dictionary or (not value.is_empty() and (not Identity.valid_operation_id(str(value.get("key", ""))) or not value.get("body") is Dictionary)):
		return {"corrupt": true}
	return value.duplicate(true)


func _write_create(value: Dictionary, room_id := "") -> bool:
	var config := ConfigFile.new()
	var error := config.load(storage_path)
	if error != OK and error != ERR_FILE_NOT_FOUND:
		return false
	config.set_value("create", _scope(), value)
	if not room_id.is_empty():
		if not Identity.valid_operation_id(room_id):
			return false
		_retain_completed_room(config, room_id)
		config.set_value("rooms", _scope(), room_id)
	return config.save(storage_path) == OK


func _network_manager() -> Node:
	var main_loop: MainLoop = Engine.get_main_loop()
	if main_loop is SceneTree:
		return (main_loop as SceneTree).root.get_node_or_null("NetworkManager")
	return null


func _accept(response: Dictionary) -> bool:
	if response.get("_stale", false) or response.get("_busy", false):
		return false
	if bool(response.get("ok", false)):
		last_error.clear()
		return true
	var detail: Variant = response.get("detail", {})
	var code: String = str(detail.get("code", "HTTP_%d" % int(response.get("_status_code", 0)))) if detail is Dictionary else "HTTP_%d" % int(response.get("_status_code", 0))
	var message: String = str(response.get("error", code))
	last_error = {"code": code, "message": message, "status": int(response.get("_status_code", 0))}
	_set_state(RaidState.ERROR, last_error)
	flow_error.emit(code, message)
	return false


func _fail(code: String, message: String, status_code: int) -> Dictionary:
	var response := {"ok": false, "error": message, "code": code, "_status_code": status_code}
	last_error = response.duplicate(true)
	_set_state(RaidState.ERROR, last_error)
	flow_error.emit(code, message)
	return response


func _set_state(next_state: RaidState, value: Dictionary) -> void:
	if state == next_state and snapshot == value:
		return
	state = next_state
	snapshot = value.duplicate(true)
	state_changed.emit(state_name(), snapshot)


func _array(value: Variant) -> Array:
	if value is Array:
		return value as Array
	if value is Dictionary:
		return [value]
	return []
