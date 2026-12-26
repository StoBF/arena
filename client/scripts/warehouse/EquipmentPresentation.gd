extends RefCounted
## Item columns retain legacy names; display the canonical attribute mapping.
const Stats := preload("res://scripts/ui/components/StatPresentation.gd")
const Words := preload("res://scripts/ui/experience/ExperienceText.gd")
const BONUS_STATS := {
	"bonus_strength": "stamina", "bonus_endurance": "stamina",
	"bonus_intelligence": "willpower", "bonus_agility": "agility",
	"bonus_speed": "speed", "bonus_health": "health",
	"bonus_defense": "defense", "bonus_luck": "luck",
}


static func modifiers(template: Dictionary) -> String:
	var totals := {}
	for field: String in BONUS_STATS:
		var value: Variant = template.get(field, 0)
		if not (value is int or value is float) or not is_finite(float(value)):
			return Words.text("equipment_unknown_modifiers")
		var stat: String = BONUS_STATS[field]
		totals[stat] = int(totals.get(stat, 0)) + int(value)
	var lines: Array[String] = []
	for stat: String in totals:
		if int(totals[stat]) != 0:
			lines.append(Words.text("equipment_modifier") % [Stats.code(stat), int(totals[stat])])
	return ", ".join(lines) if not lines.is_empty() else Words.text("no_bonuses")


static func modifier_tooltip(template_data: Dictionary) -> String:
	var text := modifiers(template_data)
	var names: Array[String] = []
	for field: String in BONUS_STATS:
		if template_data.get(field, 0) != 0:
			var stat: String = BONUS_STATS[field]
			var name := "%s — %s" % [Stats.code(stat), Stats.full_name(stat)]
			if not names.has(name):
				names.append(name)
	return text + ("\n" + "\n".join(names) if not names.is_empty() else "")


static func template(equipment: Dictionary) -> Dictionary:
	var direct: Variant = equipment.get("item")
	if direct is Dictionary and not direct.is_empty():
		return direct
	var instance: Variant = equipment.get("item_instance", {})
	if instance is Dictionary and instance.get("template") is Dictionary:
		return instance.template
	return {}


static func instance_id(equipment: Dictionary) -> int:
	var instance: Variant = equipment.get("item_instance", {})
	return int(equipment.get("item_instance_id", instance.get("id", 0) if instance is Dictionary else 0))


static func name(template_data: Dictionary) -> String:
	return str(template_data.get("name", "—"))
