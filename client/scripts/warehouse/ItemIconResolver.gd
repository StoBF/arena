extends RefCounted
## Stable IDs/codes only for the catalog registry; names remain localized UI text.
static var _registry: Dictionary = {}

func _catalog() -> Dictionary:
	if _registry.is_empty():
		var parsed: Variant = JSON.parse_string(FileAccess.get_file_as_string("res://assets/icons/catalog_registry.json"))
		if parsed is Dictionary: _registry = parsed
	return _registry

func _registered(kind: String, identifier: String) -> Dictionary:
	var path := str(_catalog().get(kind,{}).get(identifier,""))
	if not path.is_empty() and ResourceLoader.exists(path):
		return {"has_texture":true,"texture":load(path),"color":Color.WHITE,"initials":"","code":identifier,"path":path}
	return {}

func icon_info(category: String, code: String) -> Dictionary:
	var normalized_code: String = _normalize_code(code)
	var normalized_category: String = category.strip_edges().to_lower()
	var path: String = _icon_path(normalized_category, normalized_code)
	if path != "" and ResourceLoader.exists(path):
		var texture: Texture2D = ResourceLoader.load(path) as Texture2D
		if texture != null:
			return {
				"has_texture": true,
				"texture": texture,
				"color": Color.WHITE,
				"initials": "",
				"code": normalized_code,
			}

	return {
		"has_texture": false,
		"texture": null,
		"color": _color_for_code(normalized_code),
		"initials": _initials_for_code(normalized_code),
		"code": normalized_code,
	}


func item_icon_info(item: Dictionary) -> Dictionary:
	var template: Dictionary = item_template(item)
	var item_type: String = str(template.get("type", "item")).to_lower()
	if item_type in ["resource", "material"]:
		var registered := _registered("item_templates",str(template.get("id",item.get("template_item_id",item.get("item_id",0)))))
		if not registered.is_empty(): return registered
	var category: String = "items"
	if item_type in ["resource", "material"]:
		category = "resources"
	var code: String = _item_code(template)
	return icon_info(category, code)


func recipe_icon_info(recipe: Dictionary) -> Dictionary:
	var registered := _registered("recipes",str(recipe.get("id",recipe.get("recipe_id",0))))
	if not registered.is_empty(): return registered
	var code: String = _recipe_code(recipe)
	return icon_info("recipes", code)


func item_template(item: Dictionary) -> Dictionary:
	var template_candidate: Variant = item.get("template", {})
	if template_candidate is Dictionary:
		return template_candidate as Dictionary
	return {}


func resource_code(requirement: Dictionary) -> String:
	var resource: Dictionary = {}
	var resource_candidate: Variant = requirement.get("resource", {})
	if resource_candidate is Dictionary:
		resource = resource_candidate as Dictionary
	var item_template_candidate: Variant = requirement.get("item_template", {})
	var template_id := int(requirement.get("item_template_id",0))
	if item_template_candidate is Dictionary: template_id = int(item_template_candidate.get("id",template_id))
	if _catalog().get("item_templates",{}).has(str(template_id)): return "item_template_%d"%template_id
	if item_template_candidate is Dictionary:
		var item_template: Dictionary = item_template_candidate as Dictionary
		var item_name: String = str(item_template.get("name", "")).strip_edges()
		if item_name != "":
			return _normalize_code(item_name)
	var resource_code_value: String = str(resource.get("code", "")).strip_edges()
	if resource_code_value != "":
		return _normalize_code(resource_code_value)
	var resource_name: String = str(resource.get("name", "")).strip_edges()
	if resource_name != "":
		return _normalize_code(resource_name)
	var item_template_id: int = int(requirement.get("item_template_id", 0))
	if item_template_id > 0:
		return "item_%d" % item_template_id
	return "resource_%d" % int(requirement.get("resource_id", 0))


func _icon_path(category: String, code: String) -> String:
	if code == "":
		return ""
	if category == "resources":
		if code.begins_with("item_template_"):
			return str(_catalog().get("item_templates",{}).get(code.trim_prefix("item_template_"),""))
		var registered := str(_catalog().get("resources",{}).get(code,""))
		if not registered.is_empty(): return registered
	match category:
		"resources":
			return "res://assets/icons/resources/%s.png" % code
		"recipes":
			return "res://assets/icons/recipes/%s.png" % code
		_:
			return "res://assets/icons/items/%s.png" % code


func _item_code(template: Dictionary) -> String:
	var explicit_code: String = str(template.get("code", "")).strip_edges()
	if explicit_code != "":
		return _normalize_code(explicit_code)
	var name: String = str(template.get("name", "")).strip_edges()
	if name != "":
		return _normalize_code(name)
	var item_id: int = int(template.get("id", 0))
	return "item_%d" % item_id if item_id > 0 else "item"


func _recipe_code(recipe: Dictionary) -> String:
	var explicit_code: String = str(recipe.get("code", "")).strip_edges()
	if explicit_code != "":
		return _normalize_code(explicit_code)
	var name: String = str(recipe.get("name", "")).strip_edges()
	if name != "":
		return _normalize_code(name)
	var recipe_id: int = int(recipe.get("id", 0))
	return "recipe_%d" % recipe_id if recipe_id > 0 else "recipe"


func _normalize_code(value: String) -> String:
	var text: String = value.strip_edges().to_lower()
	text = text.replace(" ", "_").replace("-", "_").replace("/", "_")
	var out: String = ""
	for i: int in range(text.length()):
		var ch: String = text.substr(i, 1)
		if ch.is_valid_identifier() or ch.is_valid_int() or ch == "_":
			out += ch
	return out if out != "" else "item"


func _initials_for_code(code: String) -> String:
	var parts: PackedStringArray = code.split("_", false)
	var initials: String = ""
	for part: String in parts:
		if part.length() > 0:
			initials += part.substr(0, 1).to_upper()
		if initials.length() >= 3:
			break
	if initials == "":
		return "?"
	return initials


func _color_for_code(code: String) -> Color:
	var hash_value: int = abs(hash(code))
	var hue: float = float(hash_value % 360) / 360.0
	var sat: float = 0.48 + float((hash_value / 13) % 32) / 100.0
	var val: float = 0.46 + float((hash_value / 29) % 34) / 100.0
	return Color.from_hsv(hue, clamp(sat, 0.42, 0.82), clamp(val, 0.44, 0.82), 1.0)
