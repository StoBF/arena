extends Node
## Loads and caches the player's hero list from GET /heroes/.
## Contract: HeroesPaginatedResponse { items: HeroRead[], total, limit, offset }

var _heroes_by_id: Dictionary = {}
var _heroes: Array = []:
	set(value):
		_heroes = value
		_heroes_by_id.clear()
		for hero in value:
			if hero is Dictionary and int(hero.get("id", 0)) > 0:
				_heroes_by_id[int(hero["id"])] = hero
var _loading: bool = false
var _request_revision: int = 0

const PAGE_SIZE: int = 100

signal heroes_loaded(heroes: Array)
signal hero_load_failed(error: String)


func _ready() -> void:
	AppState.session_changed.connect(_clear_cache)
	print("[HeroManager] Ready")


func load_heroes() -> void:
	if _loading:
		return
	var owner_id: int = AppState.user_id()
	if owner_id <= 0:
		return
	var origin := ServerConfig.base_url()
	var epoch := AppState.session_epoch()
	_loading = true
	var revision: int = _request_revision
	var loaded: Array = []
	var indexed: Dictionary = {}
	var offset: int = 0
	print("[HeroManager] Loading heroes...")
	while true:
		var result: Dictionary = await _request_page(offset)
		# A slow scene transition can exhaust the first HTTP read. Keep the
		# load coalesced and retry only a transport failure, never an HTTP
		# rejection or a request belonging to a different session.
		if not result.get("ok", false) and result.get("_status_code", -1) == 0:
			if revision != _request_revision or owner_id != AppState.user_id():
				return
			if epoch == AppState.session_epoch() and origin == ServerConfig.base_url():
				result = await _request_page(offset)
		if revision != _request_revision or owner_id != AppState.user_id():
			return
		if epoch != AppState.session_epoch() or origin != ServerConfig.base_url():
			_loading = false
			return
		if not result.get("ok", false):
			_loading = false
			hero_load_failed.emit(str(result.get("error", "Failed to load heroes")))
			return
		var items: Variant = result.get("items", [])
		var total: int = int(result.get("total", offset + (items.size() if items is Array else 0)))
		if not (items is Array) or (items.is_empty() and offset < total):
			_loading = false
			hero_load_failed.emit("Incomplete hero list. Please retry.")
			return
		for item in items:
			if not (item is Dictionary) or int(item.get("id", 0)) <= 0:
				_loading = false
				hero_load_failed.emit("Invalid hero data. Please retry.")
				return
			if item.has("owner_id") and int(item["owner_id"]) != owner_id:
				_loading = false
				hero_load_failed.emit("Hero ownership changed. Please reload.")
				return
			# GET /heroes/ filters by the authenticated owner; HeroRead omits owner_id.
			# Bind a copy to this request's account, leaving the network response intact.
			var hero: Dictionary = item.duplicate(true)
			if not hero.has("owner_id"):
				hero["owner_id"] = owner_id
			var hero_id: int = int(item["id"])
			if not indexed.has(hero_id):
				loaded.append(hero)
				indexed[hero_id] = hero
		offset += items.size()
		if offset >= total:
			break
	_heroes = loaded
	_loading = false
	print("[HeroManager] Heroes loaded: %d" % _heroes.size())
	heroes_loaded.emit(_heroes)


func _request_page(offset: int) -> Dictionary:
	return await NetworkManager.get_json(ApiRoutes.HEROES + "?limit=%d&offset=%d" % [PAGE_SIZE, offset])


func _clear_cache(_user_id: int) -> void:
	_request_revision += 1
	_loading = false
	_heroes = []
	_heroes_by_id = {}


func get_heroes() -> Array:
	return _heroes


func find_hero(hero_id: int) -> Dictionary:
	return _heroes_by_id.get(hero_id, {})

func apply_deleted_hero(hero_id: int) -> void:
	_request_revision += 1
	_loading = false
	var remaining: Array = []
	for hero: Dictionary in _heroes:
		if int(hero.get("id", 0)) != hero_id:
			remaining.append(hero)
	remaining.sort_custom(func(a: Dictionary, b: Dictionary) -> bool: return int(a.id) < int(b.id))
	_heroes = remaining
	if AppState.active_hero_id() == hero_id:
		AppState.set_active_hero_id(int(_heroes[0].id) if not _heroes.is_empty() else 0)
	heroes_loaded.emit(_heroes)


func apply_restored_hero(data: Dictionary) -> void:
	var hero: Dictionary = data.duplicate(true)
	var hero_id: int = int(hero.get("id", 0))
	if hero_id <= 0:
		return
	_request_revision += 1
	_loading = false
	hero["owner_id"] = AppState.user_id()
	var next: Array = _heroes.filter(func(row: Dictionary) -> bool: return int(row.get("id", 0)) != hero_id)
	next.append(hero)
	next.sort_custom(func(a: Dictionary, b: Dictionary) -> bool: return int(a.id) < int(b.id))
	_heroes = next
	if AppState.active_hero_id() <= 0:
		AppState.set_active_hero_id(hero_id)
	heroes_loaded.emit(_heroes)
