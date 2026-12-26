extends RefCounted
## Shared display-only stat vocabulary. Never derives combat or adds equipment twice.
const Language := preload("res://scripts/arena/ArenaText.gd")
const PRIMARY := ["health", "stamina", "defense", "vision", "speed", "agility", "luck", "willpower"]
const DERIVED := ["accuracy", "evasion", "initiative", "critical_chance", "critical_resistance", "armor_efficiency", "recovery_speed", "trauma_resistance"]
const CODES := {
	"health": "HLT", "stamina": "STA", "defense": "DEF", "vision": "VIS",
	"speed": "SPD", "agility": "AGI", "luck": "LCK", "willpower": "WIL",
	"current_hp": "CHP", "max_hp": "MHP", "accuracy": "ACC", "evasion": "EVA",
	"initiative": "INI", "critical_chance": "CRT", "critical_resistance": "CRR",
	"armor_efficiency": "ARM", "recovery_speed": "REC", "trauma_resistance": "TRS",
	"attack_power": "ATK", "posture_current": "CPS", "posture_max": "MPS",
}
const NAMES := {
	"health": ["Health attribute", "Здоров’я (характеристика)", "Zdrowie (cecha)"],
	"stamina": ["Stamina", "Витривалість", "Wytrzymałość"],
	"defense": ["Defense", "Захист", "Obrona"],
	"vision": ["Vision", "Зір", "Wzrok"],
	"speed": ["Speed", "Швидкість", "Szybkość"],
	"agility": ["Agility", "Спритність", "Zręczność"],
	"luck": ["Luck", "Удача", "Szczęście"],
	"willpower": ["Willpower", "Сила волі", "Siła woli"],
	"current_hp": ["Current hit points", "Поточні очки життя", "Bieżące punkty życia"],
	"max_hp": ["Maximum hit points", "Максимальні очки життя", "Maksymalne punkty życia"],
	"accuracy": ["Accuracy", "Влучність", "Celność"],
	"evasion": ["Evasion", "Ухилення", "Unik"],
	"initiative": ["Initiative", "Ініціатива", "Inicjatywa"],
	"critical_chance": ["Critical chance", "Імовірність критичного удару", "Szansa trafienia krytycznego"],
	"critical_resistance": ["Critical resistance", "Стійкість до критичних ударів", "Odporność na trafienia krytyczne"],
	"armor_efficiency": ["Armor efficiency", "Ефективність броні", "Skuteczność pancerza"],
	"recovery_speed": ["Recovery speed", "Швидкість відновлення", "Szybkość regeneracji"],
	"trauma_resistance": ["Trauma resistance", "Стійкість до травм", "Odporność na urazy"],
	"attack_power": ["Attack power", "Сила атаки", "Siła ataku"],
	"posture_current": ["Current guard stability", "Поточна стійкість захисту", "Bieżąca stabilność gardy"],
	"posture_max": ["Maximum guard stability", "Максимальна стійкість захисту", "Maksymalna stabilność gardy"],
}
const ROLE_NAMES := {
	"VANGUARD": ["Vanguard", "Авангард", "Awangarda"],
	"STRIKER": ["Striker", "Штурмовик", "Szturmowiec"],
	"CONTROLLER": ["Controller", "Контролер", "Kontroler"],
	"SUPPORT": ["Support", "Підтримка", "Wsparcie"],
	"TRANSFER": ["Transfer", "Провідник", "Przewodnik"],
}
const CONDITION_NAMES := {
	"healthy": ["Healthy", "Здоровий", "Zdrowy"],
	"wounded": ["Wounded", "Поранений", "Ranny"],
	"severely_injured": ["Severely injured", "Тяжко травмований", "Ciężko ranny"],
	"crippled": ["Crippled", "Скалічений", "Okaleczony"],
	"dead": ["Dead", "Загиблий", "Martwy"],
}


static func localized(values: Array) -> String:
	return str(values[maxi(0, ["en", "uk", "pl"].find(Language.current_locale()))])


static func code(field: String) -> String:
	return str(CODES.get(field, ""))


static func full_name(field: String) -> String:
	return localized(NAMES[field]) if NAMES.has(field) else "—"


static func role(raw: Variant) -> String:
	var key := str(raw).to_upper()
	return localized(ROLE_NAMES[key]) if ROLE_NAMES.has(key) else "—"


static func condition(raw: Variant) -> String:
	var key := str(raw).to_lower()
	return localized(CONDITION_NAMES[key]) if CONDITION_NAMES.has(key) else "—"


static func dictionary(raw: Variant) -> Dictionary:
	return raw if raw is Dictionary else {}


static func number(raw: Variant) -> Variant:
	if (raw is int or raw is float) and is_finite(float(raw)):
		return raw
	return null


static func value(hero: Dictionary, field: String) -> Variant:
	var equipment := dictionary(hero.get("equipment_stats"))
	if PRIMARY.has(field):
		var effective := dictionary(equipment.get("effective"))
		return number(effective[field]) if effective.has(field) else number(dictionary(hero.get("stats")).get(field))
	if field in ["posture_current", "posture_max"]:
		return number(hero.get(field))
	if field == "current_hp":
		return number(hero.get("current_hp"))
	if field == "max_hp":
		# Management HP is a separate authoritative health reference. HLT is not MHP.
		var override: Variant = number(hero.get("max_hp_override"))
		if override != null:
			return override
		var supplied: Variant = number(hero.get("max_hp"))
		return supplied if supplied != null else number(dictionary(hero.get("derived_stats")).get(field))
	if field == "attack_power":
		var supplied: Variant = number(hero.get(field))
		if supplied != null:
			return supplied
		var derived := dictionary(hero.get("derived_stats"))
		return number(derived[field]) if derived.has(field) else number(dictionary(equipment.get("pvp")).get(field))
	var effective_derived := dictionary(equipment.get("derived"))
	return number(effective_derived[field]) if effective_derived.has(field) else number(dictionary(hero.get("derived_stats")).get(field))


static func format_number(raw: Variant) -> String:
	var parsed: Variant = number(raw)
	if parsed == null:
		return "—"
	if parsed is int or float(parsed) == floor(float(parsed)):
		return str(int(parsed))
	# Keep the supplied precision; do not round a coefficient into a fabricated zero.
	return str(parsed)


static func formatted_value(hero: Dictionary, field: String) -> String:
	var raw: Variant = value(hero, field)
	var rendered := format_number(raw)
	return rendered + "%" if raw != null and field in ["critical_chance", "critical_resistance", "trauma_resistance"] else rendered


static func unit(field: String) -> String:
	if field in ["critical_chance", "critical_resistance", "trauma_resistance"]:
		return localized(["percent", "відсотки", "procenty"])
	if field == "armor_efficiency":
		return localized(["coefficient (0–1)", "коефіцієнт (0–1)", "współczynnik (0–1)"])
	if field in ["current_hp", "max_hp"]:
		return localized(["hit points", "очки життя", "punkty życia"])
	return localized(["points", "бали", "punkty"])


static func tooltip(hero: Dictionary, field: String) -> String:
	var lines: Array[String] = ["%s — %s" % [code(field), full_name(field)], "%s: %s" % [formatted_value(hero, field), unit(field)]]
	if field == "health":
		lines.append(localized(["Primary attribute; maximum hit points are shown separately as MHP.", "Основна характеристика; максимум очок життя окремо позначено MHP.", "Cecha podstawowa; maksymalne punkty życia mają osobną etykietę MHP."]))
	elif field in ["accuracy", "evasion", "initiative", "recovery_speed"]:
		lines.append(localized(["A score, not a percentage.", "Оціночне значення, без відсотків.", "Wartość punktowa, bez procentów."]))
	var equipment := dictionary(hero.get("equipment_stats"))
	if PRIMARY.has(field) and not equipment.is_empty():
		lines.append(localized(["Base %s · Equipment %s · Effective %s", "Вроджене %s · Спорядження %s · Разом %s", "Wrodzone %s · Ekwipunek %s · Razem %s"]) % [format_number(dictionary(equipment.get("base")).get(field)), format_number(dictionary(equipment.get("equipment")).get(field)), format_number(dictionary(equipment.get("effective")).get(field))])
	elif DERIVED.has(field) and not dictionary(equipment.get("derived")).is_empty():
		lines.append(localized(["Without equipment %s · With equipment %s", "Без спорядження %s · Зі спорядженням %s", "Bez ekwipunku %s · Z ekwipunkiem %s"]) % [format_number(dictionary(hero.get("derived_stats")).get(field)), format_number(dictionary(equipment.get("derived")).get(field))])
	return "\n".join(lines)


static func fields(hero: Dictionary, include_derived: bool = true) -> Array[String]:
	var result: Array[String] = []
	result.assign(PRIMARY)
	if include_derived:
		result.append_array(DERIVED)
		if value(hero, "attack_power") != null:
			result.append("attack_power")
	return result


static func primary_text(hero: Dictionary) -> String:
	var parts: Array[String] = []
	for field: String in PRIMARY:
		parts.append("%s %s" % [code(field), formatted_value(hero, field)])
	return " · ".join(parts)


static func hp_text(hero: Dictionary) -> String:
	return "CHP %s / MHP %s" % [formatted_value(hero, "current_hp"), formatted_value(hero, "max_hp")]


static func replay_hp_text(snapshot: Dictionary) -> String:
	return "CHP %s / MHP %s · STA %s" % [format_number(snapshot.get("hp")), format_number(snapshot.get("max_hp")), format_number(snapshot.get("stamina"))]


static func replay_posture_text(snapshot: Dictionary) -> String:
	return "CPS %s / MPS %s" % [format_number(snapshot.get("posture_current")), format_number(snapshot.get("posture_max"))]


static func replay_tooltip(snapshot: Dictionary) -> String:
	var lines: Array[String] = []
	for field: String in ["current_hp", "max_hp", "stamina", "posture_current", "posture_max"]:
		var raw: Variant = snapshot.get("hp") if field == "current_hp" else snapshot.get(field)
		lines.append("%s — %s: %s (%s)" % [code(field), full_name(field), format_number(raw), unit(field)])
	return "\n".join(lines)
