extends RefCounted
## Presentation-only auth copy; locale and persistence belong to ArenaText.
const ArenaText = preload("res://scripts/arena/ArenaText.gd")
const LOCALES := ["en", "uk", "pl"]
const NAMES := ["English · EN", "Українська · UK", "Polski · PL"]
const COPY := {
	"title": ["Hero Manager", "Менеджер героїв", "Menedżer bohaterów"],
	"login_subtitle": ["Authentication Required", "Увійдіть до свого акаунта", "Zaloguj się na swoje konto"],
	"login_label": ["EMAIL OR NICKNAME", "ПОШТА АБО НІКНЕЙМ", "E-MAIL LUB PSEUDONIM"],
	"login_placeholder": ["Email or nickname", "Пошта або нікнейм", "E-mail lub pseudonim"],
	"password_label": ["PASSWORD", "ПАРОЛЬ", "HASŁO"],
	"password_placeholder": ["Enter password…", "Введіть пароль…", "Wpisz hasło…"],
	"login": ["LOGIN", "УВІЙТИ", "ZALOGUJ SIĘ"],
	"authenticating": ["AUTHENTICATING…", "ВХІД…", "LOGOWANIE…"],
	"create": ["Create New Account", "Створити акаунт", "Utwórz konto"],
	"exit": ["Exit Game", "Вийти з гри", "Wyjdź z gry"],
	"register_title": ["CREATE ACCOUNT", "СТВОРИТИ АКАУНТ", "UTWÓRZ KONTO"],
	"register_subtitle": ["Register new operative", "Зареєструйте нового гравця", "Zarejestruj nowego gracza"],
	"email_label": ["EMAIL", "ЕЛЕКТРОННА ПОШТА", "ADRES E-MAIL"],
	"email_placeholder": ["your@email.com", "ваша@пошта.com", "twoj@email.com"],
	"nickname_label": ["NICKNAME", "НІКНЕЙМ", "PSEUDONIM"],
	"nickname_placeholder": ["3–32: Latin letters, digits, _ or -", "3–32: латиниця, цифри, _ або -", "3–32: litery łacińskie, cyfry, _ lub -"],
	"new_password_placeholder": ["Minimum 6 characters", "Щонайменше 6 символів", "Co najmniej 6 znaków"],
	"confirm_label": ["CONFIRM PASSWORD", "ПОВТОРІТЬ ПАРОЛЬ", "POWTÓRZ HASŁO"],
	"confirm_placeholder": ["Re-enter password", "Введіть пароль ще раз", "Wpisz hasło ponownie"],
	"register": ["REGISTER", "ЗАРЕЄСТРУВАТИСЯ", "ZAREJESTRUJ SIĘ"],
	"registering": ["REGISTERING…", "РЕЄСТРАЦІЯ…", "REJESTRACJA…"],
	"back": ["Back to Login", "Назад до входу", "Powrót do logowania"],
	"language": ["Language", "Мова", "Język"],
	"network_settings": ["Network settings", "Налаштування мережі", "Ustawienia sieci"],
	"unreachable": ["Server unreachable: %s", "Сервер недоступний: %s", "Serwer niedostępny: %s"],
	"no_response": ["No HTTP response from server (%s).", "Сервер не надав HTTP-відповіді (%s).", "Brak odpowiedzi HTTP serwera (%s)."],
	"before_send": ["Request failed before send (%s)", "Не вдалося надіслати запит (%s)", "Nie udało się wysłać żądania (%s)"],
}
const SESSION_ENDED := "Your login has ended. Sign in again: your rooms and battles are kept."
const MESSAGES := {
	SESSION_ENDED: [SESSION_ENDED, "Час входу закінчився. Увійдіть ще раз: ваші кімнати й бої збережено.", "Sesja wygasła. Zaloguj się ponownie: Twoje pokoje i bitwy zostały zachowane."],
	"Please enter email or nickname and password.": ["Please enter email or nickname and password.", "Введіть пошту або нікнейм і пароль.", "Wpisz e-mail lub pseudonim oraz hasło."],
	"Email, nickname, and password are required.": ["Email, nickname, and password are required.", "Потрібні пошта, нікнейм і пароль.", "Podaj e-mail, pseudonim i hasło."],
	"Invalid email": ["Invalid email", "Некоректна електронна пошта", "Nieprawidłowy adres e-mail"],
	"Nickname must be 3-32 chars: letters, digits, _ -": ["Nickname must be 3–32 chars: Latin letters, digits, _ -", "Нікнейм: 3–32 символи, латиниця, цифри, _ -", "Pseudonim: 3–32 znaki, litery łacińskie, cyfry, _ -"],
	"Password must be at least 6 characters.": ["Password must be at least 6 characters.", "Пароль має містити щонайменше 6 символів.", "Hasło musi mieć co najmniej 6 znaków."],
	"Passwords do not match.": ["Passwords do not match.", "Паролі не збігаються.", "Hasła nie są zgodne."],
	"Login failed. Check credentials.": ["Login failed. Check credentials.", "Не вдалося увійти. Перевірте дані.", "Logowanie nie powiodło się. Sprawdź dane."],
	"Invalid credentials": ["Invalid credentials", "Неправильні дані для входу", "Nieprawidłowe dane logowania"],
	"Logged in but failed to load profile.": ["Logged in but failed to load profile.", "Вхід успішний, але профіль не завантажено.", "Zalogowano, ale nie udało się pobrać profilu."],
	"Registration failed.": ["Registration failed.", "Не вдалося зареєструватися.", "Rejestracja nie powiodła się."],
	"Email is already registered": ["Email is already registered", "Цю пошту вже зареєстровано", "Ten adres e-mail jest już zarejestrowany"],
	"Nickname is already taken": ["Nickname is already taken", "Цей нікнейм уже зайнято", "Ten pseudonim jest już zajęty"],
	"Server unreachable.": ["Server unreachable.", "Сервер недоступний.", "Serwer niedostępny."],
	"Connection failed": ["Connection failed", "Не вдалося з’єднатися", "Nie udało się połączyć"],
	"Request timed out": ["Request timed out", "Час очікування вичерпано", "Upłynął limit czasu żądania"],
}


static func _index() -> int:
	return maxi(0, LOCALES.find(ArenaText.current_locale()))


static func align_form(page: Control, container: CenterContainer) -> void:
	# The authored wallpaper leaves its left side quiet. At narrow sizes keep
	# the original full-width centering so the minimum form width remains usable.
	container.anchor_right = 0.56 if page.size.x >= 900.0 else 1.0
	container.offset_right = 0.0


static func text(key: String) -> String:
	return str(COPY[key][_index()]) if COPY.has(key) else key


static func message(value: String) -> String:
	if MESSAGES.has(value):
		return str(MESSAGES[value][_index()])
	const PREFIX := "Server unreachable: "
	if value.begins_with(PREFIX):
		return text("unreachable") % message(value.trim_prefix(PREFIX))
	const RESPONSE_PREFIX := "No HTTP response from server ("
	if value.begins_with(RESPONSE_PREFIX) and value.ends_with(")."):
		return text("no_response") % value.trim_prefix(RESPONSE_PREFIX).trim_suffix(").")
	const SEND_PREFIX := "Request failed before send ("
	if value.begins_with(SEND_PREFIX) and value.ends_with(")"):
		return text("before_send") % value.trim_prefix(SEND_PREFIX).trim_suffix(")")
	# NetworkManager retains the canonical server detail object as display text.
	# Translate these two known codes without changing the response or events.
	if value.begins_with("{"):
		if value.contains("EMAIL_ALREADY_EXISTS"):
			return message("Email is already registered")
		if value.contains("NICKNAME_ALREADY_EXISTS"):
			return message("Nickname is already taken")
	return value


static func add_language_picker(form: VBoxContainer, selected: Callable) -> OptionButton:
	var row := HBoxContainer.new()
	row.name = "AuthLanguageRow"
	row.add_theme_constant_override("separation", 12)
	var label := Label.new()
	label.name = "LanguageLabel"
	label.text = text("language")
	label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	label.add_theme_font_size_override("font_size", 11)
	label.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)
	row.add_child(label)
	var picker := OptionButton.new()
	picker.name = "AuthLanguagePicker"
	picker.custom_minimum_size = Vector2(182, 28)
	picker.add_theme_font_size_override("font_size", 11)
	for name: String in NAMES:
		picker.add_item(name)
	picker.select(_index())
	picker.item_selected.connect(selected)
	row.add_child(picker)
	form.add_child(row)
	form.move_child(row, 2)
	return picker
