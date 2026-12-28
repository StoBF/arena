extends PanelContainer
## One command deck shared by every authenticated page.
const Language := preload("res://scripts/arena/ArenaText.gd")
const ROUTES := ["PlayerHub", "Arena", "Hero", "Generate", "Warehouse", "Auction"]
const CAPTIONS := {
	"PlayerHub": ["Command", "Штаб", "Centrum"],
	"Arena": ["Enter arena", "На Арену", "Na Arenę"],
	"Hero": ["Heroes", "Герої", "Bohaterowie"],
	"Generate": ["Create hero", "Створити героя", "Stwórz bohatera"],
	"Warehouse": ["Warehouse", "Склад / Кузня", "Magazyn"],
	"Auction": ["Market", "Ринок", "Rynek"],
	"Settings": ["Settings", "Налаштування", "Ustawienia"],
	"Medical": ["Recovery", "Відновлення", "Leczenie"],
	"DeletedHeroes": ["Hero archive", "Архів героїв", "Archiwum"],
	"CombatReplay": ["Battle replay", "Повтор бою", "Powtórka bitwy"],
	"back": ["‹ Back", "‹ Назад", "‹ Wstecz"],
	"logout": ["Sign out", "Вийти", "Wyloguj"],
}
var _title: Label
var _balance: Label
var _back: Button
var _logout: Button
var _settings: Button
var _locale: OptionButton
var _buttons: Dictionary = {}
var _route := "PlayerHub"
var _last_snapshot := ""
var _refresh_in := 0.0

func _ready() -> void:
	name = "CommandNavigation"
	theme = ThemeController.grid_theme
	var style := StyleBoxFlat.new()
	style.bg_color = Color("091624")
	style.border_color = Color("24758a")
	style.set_border_width_all(1)
	style.border_width_bottom = 2
	style.set_content_margin_all(8)
	style.set_corner_radius_all(6)
	add_theme_stylebox_override("panel", style)
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 8)
	add_child(box)
	var head := HBoxContainer.new()
	head.add_theme_constant_override("separation", 10)
	box.add_child(head)
	_back = Button.new()
	_back.name = "CommandBack"
	_back.theme_type_variation = "CompactButton"
	_back.custom_minimum_size = Vector2(88, 32)
	_back.pressed.connect(func() -> void: UIManager.navigate_back("PlayerHub"))
	head.add_child(_back)
	var brand := Label.new()
	brand.text = "GRID // ARENA"
	brand.add_theme_font_size_override("font_size", 20)
	brand.add_theme_color_override("font_color", Color("39e7ff"))
	head.add_child(brand)
	_title = Label.new()
	_title.name = "CommandPageTitle"
	_title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_title.clip_text = true
	_title.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_title.add_theme_font_size_override("font_size", 14)
	head.add_child(_title)
	_balance = Label.new()
	_balance.name = "CommandBalance"
	_balance.add_theme_color_override("font_color", Color("ffb46a"))
	_balance.add_theme_font_size_override("font_size", 15)
	head.add_child(_balance)
	var settings := Button.new()
	_settings = settings
	settings.name = "CommandSettings"
	settings.text = "⚙"
	settings.theme_type_variation = "CompactButton"
	settings.custom_minimum_size = Vector2(38, 32)
	settings.pressed.connect(func() -> void: UIManager.navigate_to("Settings"))
	head.add_child(settings)
	_locale = OptionButton.new()
	_locale.name = "CommandLanguage"
	_locale.theme_type_variation = "CompactOptionButton"
	for value: String in ["English", "Українська", "Polski"]:
		_locale.add_item(value)
	_locale.item_selected.connect(func(index: int) -> void:
		Language.set_locale(["en", "uk", "pl"][index])
		UIManager.navigate_to(UIManager._current_scene_name)
	)
	head.add_child(_locale)
	_logout = Button.new()
	_logout.name = "CommandLogout"
	_logout.theme_type_variation = "CompactButton"
	_logout.custom_minimum_size.y = 32
	_logout.pressed.connect(func() -> void: EventBus.logout_requested.emit())
	head.add_child(_logout)
	var nav := HBoxContainer.new()
	nav.name = "CommandRoutes"
	nav.add_theme_constant_override("separation", 8)
	box.add_child(nav)
	var group := ButtonGroup.new()
	for route: String in ROUTES:
		var button := Button.new()
		button.name = "CommandRoute" + route
		button.toggle_mode = true
		button.button_group = group
		button.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		button.custom_minimum_size = Vector2(0, 44)
		button.add_theme_font_size_override("font_size", 15)
		if route == "Arena":
			button.theme_type_variation = "NeonPrimaryButton"
		button.pressed.connect(func() -> void: UIManager.navigate_to(route))
		nav.add_child(button)
		_buttons[route] = button
	EventBus.scene_change_requested.connect(set_route)
	AppState.account_changed.connect(_show_balance)
	set_route(UIManager._current_scene_name)

func _process(delta: float) -> void:
	_refresh_in -= delta
	if _refresh_in > 0.0:
		return
	_refresh_in = 0.5
	var snapshot := Language.current_locale() + ":" + AppState.balance() + ":" + _route
	if snapshot == _last_snapshot:
		return
	_last_snapshot = snapshot
	_refresh_captions()

func set_route(route: String) -> void:
	_route = route
	_refresh_captions()

func _text(key: String) -> String:
	var index := maxi(0, ["en", "uk", "pl"].find(Language.current_locale()))
	return str(CAPTIONS.get(key, [key, key, key])[index])

func _show_balance() -> void:
	_balance.text = "◈ " + AppState.balance()

func _refresh_captions() -> void:
	if _title == null:
		return
	_title.text = _text(_route)
	_back.text = _text("back")
	_back.visible = _route != "PlayerHub"
	_logout.text = _text("logout")
	_settings.tooltip_text = _text("Settings")
	_show_balance()
	_locale.select(maxi(0, ["en", "uk", "pl"].find(Language.current_locale())))
	for route: String in _buttons:
		var button: Button = _buttons[route]
		button.text = _text(route)
		button.tooltip_text = button.text
		button.set_pressed_no_signal(_route == route or (route == "Hero" and _route in ["HeroDetail", "DeletedHeroes", "Medical"]))
