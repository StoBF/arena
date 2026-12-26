extends RefCounted


static func select(heroes: Array, query: String, available_only: bool, sort_mode: int) -> Array:
	var result: Array = []
	var needle: String = query.strip_edges().to_lower()
	for raw in heroes:
		if not (raw is Dictionary):
			continue
		var hero: Dictionary = raw
		if available_only and not bool(hero.get("available_for_gameplay", true)):
			continue
		var searchable: String = "%s %s %s %s" % [hero.get("name", ""), hero.get("id", ""), hero.get("primary_role", ""), hero.get("secondary_role", "")]
		if needle != "" and not searchable.to_lower().contains(needle):
			continue
		result.append(hero)
	result.sort_custom(func(a: Dictionary, b: Dictionary) -> bool:
		if sort_mode == 1:
			var a_level: int = int(a.get("hero_generation_level", 1))
			var b_level: int = int(b.get("hero_generation_level", 1))
			if a_level != b_level:
				return a_level > b_level
		elif sort_mode == 2:
			var a_hp: int = int(a.get("current_hp", 0))
			var b_hp: int = int(b.get("current_hp", 0))
			if a_hp != b_hp:
				return a_hp > b_hp
		var a_name: String = str(a.get("name", "")).to_lower()
		var b_name: String = str(b.get("name", "")).to_lower()
		return int(a.get("id", 0)) < int(b.get("id", 0)) if a_name == b_name else a_name < b_name
	)
	return result
