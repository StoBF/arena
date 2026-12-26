extends Node
## Loads and caches the player's hero list from GET /heroes/.
## Contract: HeroesPaginatedResponse { items: HeroRead[], total, limit, offset }

var _heroes: Array = []
var _loading: bool = false

signal heroes_loaded(heroes: Array)
signal hero_load_failed(error: String)


func _ready() -> void:
	print("[HeroManager] Ready")


func load_heroes() -> void:
	if _loading:
		return
	_loading = true
	print("[HeroManager] Loading heroes...")

	var result: Dictionary = await NetworkManager.get_json(
		ApiRoutes.HEROES + "?limit=100&offset=0"
	)
	_loading = false

	if result.get("ok", false):
		var items: Variant = result.get("items", [])
		_heroes = items if items is Array else []
		print("[HeroManager] Heroes loaded: %d" % _heroes.size())
		heroes_loaded.emit(_heroes)
	else:
		var err := str(result.get("error", "Failed to load heroes"))
		print("[HeroManager] Hero load failed: %s" % err)
		hero_load_failed.emit(err)


func get_heroes() -> Array:
	return _heroes


func find_hero(hero_id: int) -> Dictionary:
	for hero in _heroes:
		if int(hero.get("id", 0)) == hero_id:
			return hero
	return {}
