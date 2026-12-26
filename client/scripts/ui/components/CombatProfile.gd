extends RefCounted
## Owner-only advisory/locked projection. This client never reconstructs a missing profile.
const Stats := preload("res://scripts/ui/components/StatPresentation.gd")
const Language := preload("res://scripts/arena/ArenaText.gd")
const MODES := ["one_v_one", "five_v_five", "raid"]
const WORDS := {
	"open": ["Combat profile", "Бойовий профіль", "Profil walki"],
	"locked": ["Battle snapshot", "Знімок бою", "Zapis walki"],
	"preview": ["Preview · checked again at admission", "Прогноз · сервер перевірить перед допуском", "Podgląd · serwer sprawdzi ponownie przed walką"],
	"frozen": ["Locked at battle start · historical values", "Зафіксовано на початку бою · історичні значення", "Zapis z początku walki · wartości historyczne"],
	"loading": ["Checking with the server…", "Перевіряємо на сервері…", "Sprawdzanie na serwerze…"],
	"missing": ["No archived profile available for this battle. Current stats are not substituted.", "Профіль цього бою недоступний. Поточні показники не підставляються.", "Brak profilu archiwalnego tej walki. Bieżące wartości nie zastępują danych historycznych."],
	"failed": ["Profile unavailable. Refresh your hero and try again.", "Профіль недоступний. Оновіть героя й повторіть спробу.", "Profil niedostępny. Odśwież bohatera i spróbuj ponownie."],
	"stale": ["The hero or equipment changed. Refresh the roster before comparing.", "Герой або спорядження змінилися. Оновіть список перед порівнянням.", "Bohater lub ekwipunek uległ zmianie. Odśwież skład przed porównaniem."],
	"one_v_one": ["Arena 1v1", "Арена 1×1", "Arena 1 na 1"],
	"five_v_five": ["Arena 5v5", "Арена 5×5", "Arena 5 na 5"],
	"raid": ["Raid", "Рейд", "Rajd"],
	"current": ["Current HP", "Поточні HP", "Bieżące HP"],
	"start": ["Start / maximum", "Старт / максимум", "Start / maksimum"],
	"attack": ["Base attack", "Базова атака", "Atak bazowy"],
	"attribute": ["Attribute", "Показник", "Cecha"],
	"base": ["Base", "База", "Baza"],
	"equipment": ["Gear", "Речі", "Sprzęt"],
	"perks": ["Perks", "Перки", "Atuty"],
	"effective": ["Effective", "Підсумок", "Łącznie"],
	"derived": ["Combat values", "Бойові показники", "Wartości bojowe"],
	"actions": ["Actions", "Дії", "Akcje"],
	"no_actions": ["No actions reported", "Немає даних про дії", "Brak informacji o akcjach"],
	"sources": ["Sources", "Джерела", "Źródła"],
	"item": ["Item", "Предмет", "Przedmiot"],
	"perk": ["Perk", "Перк", "Atut"],
	"skill": ["Skill", "Уміння", "Umiejętność"],
	"core": ["Basic action", "Базова дія", "Akcja podstawowa"],
	"excluded": ["not counted", "не враховано", "nie uwzględniono"],
	"SELF": ["Self", "На себе", "Na siebie"],
	"SINGLE": ["Single target", "Одна ціль", "Jeden cel"],
	"AOE": ["Area", "Область", "Obszar"],
	"living_target_in_range": ["Living target in range", "Жива ціль у радіусі дії", "Żywy cel w zasięgu"],
	"observed_threat": ["Visible threat", "Видима загроза", "Widoczne zagrożenie"],
	"posture": ["Stable stance", "Стійка позиція", "Stabilna postawa"],
	"reaction_window": ["Reaction window", "Час для реакції", "Okno reakcji"],
	"valid_target": ["Valid target", "Доступна ціль", "Prawidłowy cel"],
	"line_of_sight": ["Line of sight", "Пряма видимість", "Linia wzroku"],
	"stamina_note": ["Effective STA is an attribute, not the starting pool for this mode.", "Підсумкова STA — характеристика, а не стартовий запас у цьому режимі.", "Łączna STA to cecha, a nie pula startowa w tym trybie."],
	"legacy": ["No gear, perks or saved skills in this raid.", "У цьому рейді без спорядження, перків і збережених умінь.", "Ten rajd pomija ekwipunek, atuty i zapisane umiejętności."],
	"executable": ["Available", "Доступно", "Dostępna"],
	"blocked": ["Blocked now", "Тимчасово недоступно", "Chwilowo zablokowana"],
	"unsupported": ["Unsupported", "Не підтримується", "Nieobsługiwana"],
	"unavailable": ["Not in this mode", "Не в цьому режимі", "Nie w tym trybie"],
	"mode_excluded": ["Excluded by mode", "Виключено правилами режиму", "Wykluczona przez zasady trybu"],
	"insufficient_stamina": ["Insufficient STA", "Бракує STA", "Za mało STA"],
	"no_handler": ["No combat handler", "Немає бойового виконавця", "Brak obsługi w walce"],
	"no_source": ["Required source missing", "Немає потрібного джерела", "Brak wymaganego źródła"],
	"condition_required": ["Condition not met", "Умову не виконано", "Warunek niespełniony"],
	"not_healthy": ["Full health required", "Потрібне повне здоров’я", "Wymagane pełne zdrowie"],
	"cooldown": ["Cooldown: %s ticks", "Відновлення: %s тактів", "Czas odnowienia: %s taktów"],
	"threshold": ["Minimum: %s STA", "Потрібно: %s STA", "Minimum: %s STA"],
	"jab": ["Jab", "Джеб", "Prosty"],
	"cross": ["Cross", "Крос", "Krzyżowy"],
	"hook": ["Hook", "Хук", "Sierpowy"],
	"heavy": ["Heavy strike", "Важкий удар", "Ciężki cios"],
	"tired_light": ["Fatigued strike", "Удар утомленого героя", "Cios przy zmęczeniu"],
	"other": ["See server status", "Див. стан на сервері", "Sprawdź stan na serwerze"],
	"refresh": ["Refresh", "Оновити", "Odśwież"],
	"close": ["Close", "Закрити", "Zamknij"],
	"version": ["Rules", "Правила", "Zasady"],
	"content": ["Content", "Контент", "Treść"],
	"fingerprint": ["Profile ID", "Код профілю", "ID profilu"],
}


static func word(key: String) -> String:
	return Stats.localized(WORDS.get(key, WORDS.other))


static func _integer(value: Variant) -> bool:
	return Stats.number(value) != null and value > 0 and value <= 9007199254740991 and value == floor(value)


static func expected_copies(equipment: Dictionary) -> Dictionary:
	var copies := {}
	for row: Variant in equipment.values():
		if not row is Dictionary:
			return {"invalid": true}
		var instance := Stats.dictionary(row.get("item_instance"))
		var id: Variant = row.get("item_instance_id", instance.get("id"))
		var version: Variant = instance.get("version")
		if not _integer(id) or not _integer(version) or copies.has(int(id)):
			return {"invalid": true}
		# Compare the raw slot, not the presentation alias used as the UI key.
		# Old equipment DTOs may omit revisions. Never invent revision 1.
		var proof := {"ownership_version": int(version)}
		var template := Stats.dictionary(instance.get("template"))
		if instance.get("id", id) != id:
			return {"invalid": true}
		var template_id: Variant = instance.get("template_item_id", template.get("id"))
		if template.get("id", template_id) != template_id:
			return {"invalid": true}
		var optional := {"template_item_id":template_id, "property_revision":instance.get("property_revision"),
			"template_revision":template.get("property_revision")}
		for key: String in optional:
			if optional[key] == null:
				continue
			if not _integer(optional[key]):
				return {"invalid": true}
			proof[key] = int(optional[key])
		if row.has("slot"):
			if not row.slot is String or row.slot.is_empty():
				return {"invalid": true}
			proof["slot"] = row.slot
		copies[int(id)] = proof
	return copies


static func validate(payload: Dictionary, request: Dictionary) -> String:
	var frozen: bool = not request.battle_uuid.is_empty()
	var unavailable := "missing" if frozen else "failed"
	if payload.get("ok") != true or payload.get("schema") != "hero_combat_profile_v1":
		return unavailable
	if not _integer(payload.get("hero_id")) or int(payload.hero_id) != request.hero_id:
		return unavailable
	if payload.get("advisory") != (not frozen) or payload.get("mode") not in MODES:
		return unavailable
	if frozen:
		if payload.get("battle_uuid") != request.battle_uuid:
			return unavailable
	elif payload.mode != request.mode:
		return unavailable
	for key: String in ["fingerprint", "ruleset", "content_revision"]:
		if not payload.get(key) is String or payload[key].is_empty():
			return unavailable
	if not frozen:
		for key: String in ["owner_epoch", "state_version"]:
			if not _integer(payload.get(key)) or (request[key] > 0 and request[key] != payload[key]):
				return "stale"
		if request.copies != null:
			if not payload.get("sources") is Array:
				return unavailable
			var actual := {}
			for item: Variant in payload.sources:
				if not item is Dictionary or not _integer(item.get("item_instance_id")) or not _integer(item.get("ownership_version")):
					return unavailable
				var id := int(item.item_instance_id)
				if actual.has(id) or not request.copies.has(id):
					return "stale"
				var proof: Dictionary = request.copies[id]
				for key: String in proof:
					if item.get(key) != proof[key]:
						return "stale"
				actual[id] = true
			if actual.size() != request.copies.size():
				return "stale"
	var stats := Stats.dictionary(payload.get("stats"))
	for attribute: String in Stats.PRIMARY:
		var record := Stats.dictionary(stats.get(attribute))
		for key: String in ["base", "equipment", "perks", "effective"]:
			if Stats.number(record.get(key)) == null:
				return unavailable
	var resources := Stats.dictionary(payload.get("resources"))
	for name: String in ["hp", "stamina"]:
		var resource := Stats.dictionary(resources.get(name))
		for key: String in ["starting", "maximum"]:
			if Stats.number(resource.get(key)) == null:
				return unavailable
		if name == "hp" and Stats.number(resource.get("current")) == null:
			return unavailable
	if not payload.get("derived") is Dictionary or not payload.get("actions") is Array or not payload.get("contributions") is Array:
		return unavailable
	for row: Variant in payload.actions:
		if not row is Dictionary or row.get("status") not in ["executable", "unsupported", "blocked", "unavailable"]:
			return unavailable
		if not row.get("key") is String or not row.get("labels") is Dictionary:
			return unavailable
	return ""


static func action_text(row: Dictionary) -> String:
	var parts := PackedStringArray([word(row.status)])
	if row.get("reason", "ready") != "ready":
		parts.append(word(str(row.reason)))
	if row.get("cost_by_variant") is Dictionary and not row.cost_by_variant.is_empty():
		for variant: String in row.cost_by_variant:
			if WORDS.has(variant):
				parts.append("%s: %s STA" % [word(variant), Stats.format_number(row.cost_by_variant[variant])])
	elif Stats.number(row.get("cost")) != null:
		parts.append("%s STA" % Stats.format_number(row.cost))
	if Stats.number(row.get("minimum_stamina")) != null and row.minimum_stamina != row.get("cost"):
		parts.append(word("threshold") % Stats.format_number(row.minimum_stamina))
	if Stats.number(row.get("cooldown_ticks")) != null:
		parts.append(word("cooldown") % Stats.format_number(row.cooldown_ticks))
	return " · ".join(parts)


static func resource_text(row: Dictionary) -> String:
	return "%s / %s" % [Stats.format_number(row.starting), Stats.format_number(row.maximum)]
