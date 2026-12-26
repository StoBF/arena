extends SceneTree
func _initialize() -> void:
	call_deferred("run")
func run() -> void:
	var registry: Dictionary = JSON.parse_string(FileAccess.get_file_as_string("res://assets/icons/catalog_registry.json"))
	var resolver = load("res://scripts/warehouse/ItemIconResolver.gd").new()
	assert(registry.resources.size()==37)
	assert(registry.recipes.size()==7)
	assert(registry.item_templates.size()==7)
	var paths: Dictionary = {}
	for code: String in registry.resources:
		var info: Dictionary = resolver.icon_info("resources",code)
		assert(info.has_texture and info.texture != null,code)
		assert(info.texture.get_width()==256 and info.texture.get_height()==256)
		paths[registry.resources[code]]=true
	for id: String in registry.recipes:
		var info: Dictionary = resolver.recipe_icon_info({"id":int(id),"name":"Localized name must not define identity"})
		assert(info.has_texture and info.texture != null,id)
		paths[registry.recipes[id]]=true
	for id: String in registry.item_templates:
		assert(resolver.item_icon_info({"template":{"id":int(id),"type":"material","name":"Локалізована назва"}}).has_texture)
	assert(paths.size()==44)
	print("[ClosedUpgradeIcons] 37 resources + 7 recipes + 7 physical template aliases / 44 distinct textures PASS")
	quit(0)
