extends RefCounted
## English, Ukrainian, Polish. Unknown server text is never used as rich text.
const Stats := preload("res://scripts/ui/components/StatPresentation.gd")
const WORDS := {
	"open": ["Dodge lesson", "Урок ухилення", "Lekcja uniku"],
	"progress_only": ["Dodge progress", "Прогрес ухилення", "Postępy uniku"],
	"disabled": ["New lessons are disabled", "Нові уроки вимкнено", "Nowe lekcje są wyłączone"],
	"title": ["1v1  /  Dodge a visible strike", "1×1  /  Ухилення від видимого удару", "1×1  /  Unik widocznego ciosu"],
	"terms": [
		"One free lesson against a bot per account. Cancel only before the start. Practice does not award combat XP. The current tactic stays unless the new one proves better.",
		"Один безкоштовний урок проти бота на акаунт. Скасувати можна лише до початку. Бойовий досвід не нараховується. Тактика зміниться лише за доведеної переваги.",
		"Jedna bezpłatna lekcja z botem na konto. Anuluj tylko przed startem. Trening nie daje bojowego XP. Obecna taktyka pozostanie, jeśli nowa nie okaże się lepsza."],
	"offer": ["%d blocks · Offer expires %s", "%d блоків · Пропозиція до %s", "Bloki: %d · Oferta ważna do %s"],
	"accept": ["Start free lesson", "Почати безкоштовно", "Rozpocznij bezpłatnie"],
	"cancel": ["Cancel lesson", "Скасувати урок", "Anuluj lekcję"],
	"refresh": ["Refresh", "Оновити", "Odśwież"],
	"close": ["Close", "Закрити", "Zamknij"],
	"retry": ["Retry original request", "Повторити той самий запит", "Ponów to samo żądanie"],
	"lost": ["No confirmed reply. Refresh or retry the original request.", "Немає підтвердження. Оновіть стан або повторіть той самий запит.", "Brak potwierdzenia. Odśwież lub ponów to samo żądanie."],
	"changed": ["The offer or hero changed. Refresh and confirm again.", "Герой або пропозиція змінилися. Оновіть і підтвердьте знову.", "Bohater lub oferta zmieniły się. Odśwież i potwierdź ponownie."],
	"loading": ["Checking with the server…", "Перевірка на сервері…", "Sprawdzanie na serwerze…"],
	"gear": ["Current gear", "Поточне спорядження", "Obecny ekwipunek"],
	"none": ["No gear", "Без спорядження", "Bez ekwipunku"],
	"AVAILABLE": ["Free lesson: 1 remaining", "Безкоштовних уроків: 1", "Bezpłatne lekcje: pozostała 1"],
	"CONSUMED": ["Free lesson: 0 remaining", "Безкоштовних уроків: 0", "Bezpłatne lekcje: pozostało 0"],
	"HELD": ["Free lesson: reserved", "Безкоштовний урок зарезервовано", "Bezpłatna lekcja zarezerwowana"],
	"available": ["Ready to practise", "Можна тренуватися", "Można trenować"],
	"busy": ["The hero is busy", "Герой зайнятий", "Bohater jest zajęty"],
	"not_healthy": ["Full health required", "Потрібне повне здоров’я", "Wymagane pełne zdrowie"],
	"source_invalid": ["Check equipment validity", "Перевірте строк дії спорядження", "Sprawdź ważność ekwipunku"],
	"queue_full": ["The queue is full. Check again later.", "Черга заповнена. Спробуйте пізніше.", "Kolejka jest pełna. Spróbuj później."],
	"consumed": ["The account's free lesson was used", "Акаунт уже використав безкоштовний урок", "Bezpłatna lekcja na tym koncie została wykorzystana"],
	"held": ["A lesson is already reserved on this account", "На цьому акаунті вже зарезервовано урок", "Na tym koncie jest już zarezerwowana lekcja"],
	"unavailable": ["Unavailable", "Недоступно", "Niedostępne"],
	"QUEUED": ["Queued", "У черзі", "W kolejce"],
	"LEASED": ["Preparing", "Підготовка", "Przygotowanie"],
	"RUNNING": ["In progress", "Триває", "W toku"],
	"COMPLETED": ["Lesson complete", "Урок завершено", "Lekcja zakończona"],
	"FAILED": ["Lesson not delivered", "Урок не надано", "Lekcja nie została zrealizowana"],
	"CANCELLED": ["Cancelled", "Скасовано", "Anulowano"],
	"failed_few": [
		"The hero had too few chances to dodge. The free lesson was not used. Start again, the exercises will be different, or choose another hero.",
		"Герой мав замало нагод ухилитися. Безкоштовний урок не витрачено. Почніть ще раз, вправи будуть іншими, або оберіть іншого героя.",
		"Bohater miał za mało okazji do uniku. Bezpłatna lekcja nie została wykorzystana. Zacznij jeszcze raz, ćwiczenia będą inne, albo wybierz innego bohatera."],
	"failed_other": [
		"The lesson could not be finished. The free lesson was not used. You can start again.",
		"Урок не вдалося завершити. Безкоштовний урок не витрачено. Можна почати ще раз.",
		"Nie udało się ukończyć lekcji. Bezpłatna lekcja nie została wykorzystana. Możesz zacząć ponownie."],
	"wait": ["Waiting for a free worker", "Очікування вільного виконавця", "Oczekiwanie na wykonawcę"],
	"battle": ["Waiting for a battle to finish", "Очікування завершення бою", "Oczekiwanie na koniec walki"],
	"pending": ["Start estimate pending", "Час старту уточнюється", "Czas rozpoczęcia do ustalenia"],
	"started": ["Started", "Початок", "Początek"],
	"completed": ["Finished", "Завершення", "Koniec"],
	"blocks": ["Blocks", "Блоки", "Bloki"],
	"details": ["Lesson report", "Звіт про урок", "Raport z lekcji"],
	"before": ["Before", "До уроку", "Przed lekcją"],
	"after": ["After", "Після уроку", "Po lekcji"],
	"opportunities": ["Opportunities", "Нагоди", "Okazje"],
	"attempts": ["Attempts", "Спроби", "Próby"],
	"successes": ["Confirmed dodges", "Підтверджені ухилення", "Potwierdzone uniki"],
	"false_reactions": ["False reactions", "Хибні реакції", "Błędne reakcje"],
	"late": ["Late reactions", "Запізнення", "Spóźnienia"],
	"insufficient_stamina": ["Insufficient STA", "Брак STA", "Brak STA"],
	"mastery": ["Dodge mastery", "Майстерність ухилення", "Biegłość uniku"],
	"gain": ["Dodge mastery from this lesson: +%s", "Майстерність ухилення за урок: +%s", "Biegłość uniku z tej lekcji: +%s"],
	"xp": ["Combat XP", "Бойовий XP", "Bojowe XP"],
	"earned": ["Combat XP · Hero #%d: +%d · Total: %d", "Бойовий XP · Герой №%d: +%d · Разом: %d", "Bojowe XP · Bohater #%d: +%d · Łącznie: %d"],
	"samples": ["Observations", "Спостереження", "Obserwacje"],
	"revision": ["Tactic", "Тактика", "Taktyka"],
	"original": ["Original", "Початкова", "Początkowa"],
	"restore": ["Restore tactic", "Повернути тактику", "Przywróć taktykę"],
	"no_award": ["Restoring a tactic grants no XP and does not reset the free lesson.", "Зміна тактики не дає XP й не повертає безкоштовний урок.", "Zmiana taktyki nie daje XP ani nie przywraca bezpłatnej lekcji."],
	"accepted": ["A better tactic was verified and applied.", "Кращу тактику перевірено й застосовано.", "Lepsza taktyka została sprawdzona i zastosowana."],
	"no_benefit": ["No proven gain. Prior tactic retained.", "Перевагу не доведено. Тактику збережено.", "Nie wykazano poprawy. Zachowano taktykę."],
	"regression": ["Risk of worse results. Prior tactic retained.", "Ризик погіршення. Тактику збережено.", "Ryzyko pogorszenia. Zachowano taktykę."],
	"insufficient_evidence": ["Insufficient evidence. Prior tactic retained.", "Замало даних. Тактику збережено.", "Za mało danych. Zachowano taktykę."],
}


static func word(key: String) -> String:
	return Stats.localized(WORDS.get(key, WORDS.unavailable))


static func auction_text(summary: Dictionary) -> String:
	for key: String in ["mastery", "samples", "battle_xp"]:
		if Stats.number(summary.get(key)) == null:
			return ""
	return "%s: %d · %s: %d · %s: %d" % [word("mastery"), summary.mastery, word("samples"), summary.samples, word("xp"), summary.battle_xp]


static func combat_receipt(receipt: Variant) -> String:
	if not receipt is Dictionary:
		return ""
	for key: String in ["hero_id", "earned", "total"]:
		var number: Variant = Stats.number(receipt.get(key))
		if number == null or number < 0 or number != floor(number):
			return ""
	if receipt.hero_id < 1 or receipt.earned > receipt.total:
		return ""
	return word("earned") % [receipt.hero_id, receipt.earned, receipt.total]
