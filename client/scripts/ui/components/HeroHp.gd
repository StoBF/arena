extends RefCounted
## HP that heroes keep after battles. The server sends hp_recovery only while that
## rule is on; without it every text here is empty and all screens stay as they were.
const Stats := preload("res://scripts/ui/components/StatPresentation.gd")
const WORDS := {
	"value": ["HP %d%%", "Здоров’я %d%%", "PŻ %d%%"],
	"warning": [
		"Not at full HP: %s. A hero starts the battle with the HP he has now. It returns with time or for gold in the Medical Centre.",
		"Неповне здоров’я: %s. Герой починає бій із тим здоров’ям, яке має зараз. Воно відновлюється з часом або за золото в Медичному центрі.",
		"Niepełne PŻ: %s. Bohater zaczyna walkę z obecnymi PŻ. Wracają z czasem albo za złoto w Centrum medycznym."],
	"warning_fixed": [
		"Not at full HP: %s. The roster is locked: the battle starts with exactly this HP.",
		"Неповне здоров’я: %s. Склад зафіксовано: бій почнеться саме з таким здоров’ям.",
		"Niepełne PŻ: %s. Skład jest zablokowany: walka zacznie się dokładnie z takimi PŻ."],
	"full_in": ["full in %s", "повне через %s", "pełne za %s"],
	"minutes": ["%d min", "%d хв", "%d min"],
	"seconds": ["%d s", "%d с", "%d s"],
	"restore": ["Restore full HP · %d gold", "Відновити все здоров’я · %d золота", "Przywróć pełne PŻ · %d złota"],
	"restore_full": ["HP is full", "Здоров’я повне", "PŻ są pełne"],
	"restore_note": [
		"Restore HP to 100%% now for up to %d gold. If some HP returns by itself first, the price is lower. Injuries are not healed.",
		"Відновити здоров’я до 100%% зараз, не дорожче ніж %d золота. Якщо частина відновиться сама, ціна буде меншою. Травми це не лікує.",
		"Przywróć PŻ do 100%% teraz, najwyżej za %d złota. Jeśli część wróci sama, cena będzie niższa. Urazów to nie leczy."],
	"restored": ["HP restored for %d gold.", "Здоров’я відновлено за %d золота.", "Przywrócono PŻ za %d złota."],
	"medical_note": [
		"HP lost in battle returns by itself within an hour, also while you are away, or at once for gold. Injuries need separate treatment.",
		"Втрачене в бою здоров’я повертається саме протягом години, також коли вас немає в грі, або одразу за золото. Травми лікують окремо.",
		"PŻ stracone w walce wracają same w ciągu godziny, także gdy nie grasz, albo od razu za złoto. Urazy leczy się osobno."],
	"bets_closed": [
		"Bets are closed: a hero in this battle starts with less than 100% HP.",
		"Ставки закрито: у цьому бою є герой, який починає не зі 100% здоров’я.",
		"Zakłady zamknięte: w tej walce jest bohater, który zaczyna z mniej niż 100% PŻ."],
	"HERO_HP_ALREADY_FULL": ["HP is already full. No gold was taken.", "Здоров’я вже повне. Золото не списано.", "PŻ są już pełne. Złoto nie zostało pobrane."],
	"HERO_HP_PRICE_CHANGED": ["The price has changed. No gold was taken. Check the new price.", "Ціна змінилася. Золото не списано. Перевірте нову ціну.", "Cena się zmieniła. Złoto nie zostało pobrane. Sprawdź nową cenę."],
	"INSUFFICIENT_AVAILABLE_COINS": ["Not enough available gold.", "Недостатньо доступного золота.", "Za mało dostępnego złota."],
	"HERO_ACTIVITY_CONFLICT": ["The hero is busy: in a queue, a room or another activity.", "Герой зайнятий: у черзі, кімнаті чи іншій справі.", "Bohater jest zajęty: w kolejce, pokoju lub czymś innym."],
	"HERO_HP_RESTORE_PAID": ["Restoring HP now costs gold. Refresh the page.", "Відновлення здоров’я тепер платне. Оновіть сторінку.", "Przywracanie PŻ jest teraz płatne. Odśwież stronę."],
	"HERO_HP_RESTORE_DISABLED": ["Paid restoring is off now. Refresh the page.", "Платне відновлення зараз вимкнене. Оновіть сторінку.", "Płatne przywracanie jest teraz wyłączone. Odśwież stronę."],
}


static func text(key: String) -> String:
	return Stats.localized(WORDS[key])


## The server's record, or empty while HP does not persist.
static func of(hero: Variant) -> Dictionary:
	var value: Variant = hero.get("hp_recovery") if hero is Dictionary else null
	return value if value is Dictionary else {}


static func partial(hero: Variant) -> bool:
	var hp := of(hero)
	return not hp.is_empty() and hp.get("full") != true


static func percent(hero: Variant) -> int:
	return clampi(int(of(hero).get("percent", 100)), 0, 100)


static func badge(hero: Variant) -> String:
	return "" if of(hero).is_empty() else text("value") % percent(hero)


static func color(hero: Variant) -> Color:
	return Palette.GOLD if partial(hero) else Palette.CYAN


static func duration(seconds: int) -> String:
	return text("seconds") % maxi(1, seconds) if seconds < 60 else text("minutes") % ceili(seconds / 60.0)


## "63%, full in 23 min"; the time is known only for the player's own hero.
static func detail(hero: Variant) -> String:
	var line := badge(hero)
	var left: Variant = of(hero).get("seconds_to_full")
	return line if left == null or not partial(hero) else line + ", " + text("full_in") % duration(int(left))


## One warning for every hero who would start the battle without full HP.
static func warning(heroes: Array) -> String:
	var names := PackedStringArray()
	var fixed := true
	for hero: Variant in heroes:
		if partial(hero):
			var left: Variant = of(hero).get("seconds_to_full")
			fixed = fixed and left == null
			names.append("%s — %d%%%s" % [str(hero.get("name", "")), percent(hero),
				"" if left == null else " (" + text("full_in") % duration(int(left)) + ")"])
	return "" if names.is_empty() else text("warning_fixed" if fixed else "warning") % ", ".join(names)


## A refusal in the player's language; "" when the server's reason is not about HP.
static func refusal(response: Dictionary) -> String:
	var raw: Variant = response.get("detail")
	var code := str(raw.get("code", "")) if raw is Dictionary else str(raw)
	return text(code) if code == code.to_upper() and WORDS.has(code) else ""


static func warning_label(node_name: String) -> Label:
	var label := Label.new()
	label.name = node_name
	label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	label.add_theme_font_size_override("font_size", 13)
	label.add_theme_color_override("font_color", Palette.GOLD)
	label.hide()
	return label


static func show_warning(label: Label, heroes: Array) -> void:
	label.text = warning(heroes)
	label.visible = not label.text.is_empty()
