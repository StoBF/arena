extends Control
## Hero generation terminal scene.
## Contract-safe generation call: POST /heroes/generate with boost_amount only.

# Top bar
@onready var _settings_btn: Button = %SettingsBtn
@onready var _auction_btn: Button = %AuctionBtn
@onready var _generate_btn: Button = %GenerateBtn
@onready var _arena_btn: Button = %ArenaBtn
@onready var _hero_btn: Button = %HeroBtn
@onready var _warehouse_btn: Button = %WarehouseBtn
@onready var _money_label: Label = %MoneyLabel
@onready var _logout_btn: Button = %LogoutBtn
@onready var _exit_btn: Button = %ExitBtn

# Generation panel
@onready var _console_title: Label = %ConsoleTitle
@onready var _boost_display: LineEdit = %BoostDisplay
@onready var _clear_btn: Button = %ClearBtn
@onready var _all_btn: Button = %AllBtn
@onready var _generate_action_btn: Button = %GenerateActionBtn
@onready var _status_label: Label = %StatusLabel
@onready var _back_btn: Button = %BackBtn

# Chat
@onready var _general_tab_btn: Button = %GeneralTabBtn
@onready var _trade_tab_btn: Button = %TradeTabBtn
@onready var _private_tab_btn: Button = %PrivateTabBtn
@onready var _chat_messages: RichTextLabel = %ChatMessages
@onready var _chat_input: LineEdit = %ChatInput
@onready var _send_btn: Button = %SendBtn

# Hero strip
@onready var _hero_strip_row: HBoxContainer = %HeroStripRow
@onready var _empty_strip_label: Label = %EmptyStripLabel

const _HERO_SLOT_MIN := 6
const _MAX_INPUT_LEN := 9

var _current_chat_channel: String = "general"
var _display_guard: bool = false


func _ready() -> void:
	_apply_theme()
	_connect_signals()
	await _load_data()
	print("[HeroGeneration] Ready")


func _apply_theme() -> void:
	theme = ThemeController.grid_theme

	_style_panel($MainLayout/TopBar)
	_style_panel($MainLayout/ContentArea/CenterArea)
	_style_panel($MainLayout/ContentArea/RightArea/BackPanel)
	_style_panel($MainLayout/ContentArea/RightArea/ChatPanel)
	_style_panel($MainLayout/BottomStrip)

	_console_title.add_theme_color_override("font_color", Palette.CYAN)
	_console_title.add_theme_font_size_override("font_size", 14)

	_money_label.add_theme_color_override("font_color", Palette.GOLD)
	_money_label.add_theme_font_size_override("font_size", 14)

	_generate_btn.add_theme_stylebox_override("normal", ThemeController.cta_btn_sb())
	_generate_btn.add_theme_color_override("font_color", Palette.GOLD)

	_generate_action_btn.add_theme_stylebox_override("normal", ThemeController.cta_btn_sb())
	_generate_action_btn.add_theme_color_override("font_color", Palette.GOLD)
	_generate_action_btn.add_theme_font_size_override("font_size", 16)

	_status_label.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)
	_status_label.add_theme_font_size_override("font_size", 12)
	_empty_strip_label.add_theme_color_override("font_color", Palette.TEXT_MUTED)

	_boost_display.add_theme_font_size_override("font_size", 20)
	_boost_display.add_theme_color_override("font_color", Palette.TEXT_BRIGHT)


func _style_panel(panel: PanelContainer) -> void:
	var sb := StyleBoxFlat.new()
	sb.bg_color = Palette.PANEL_BG
	sb.set_border_width_all(1)
	sb.border_color = Palette.BORDER_DIM
	sb.corner_radius_top_left = 0
	sb.corner_radius_top_right = 4
	sb.corner_radius_bottom_left = 4
	sb.corner_radius_bottom_right = 0
	sb.set_content_margin_all(4)
	panel.add_theme_stylebox_override("panel", sb)


func _connect_signals() -> void:
	_connect_top_bar_pressed_handlers()
	HeroManager.heroes_loaded.connect(_on_heroes_loaded)
	HeroManager.hero_load_failed.connect(_on_hero_load_failed)
	ChatManager.message_received.connect(_on_chat_message)


func _connect_top_bar_pressed_handlers() -> void:
	_settings_btn.pressed.connect(_on_settings_pressed)
	_auction_btn.pressed.connect(_on_auction_pressed)
	_generate_btn.pressed.connect(_on_generate_nav_pressed)
	_arena_btn.pressed.connect(_on_arena_pressed)
	_hero_btn.pressed.connect(_on_hero_pressed)
	_warehouse_btn.pressed.connect(_on_warehouse_pressed)
	_logout_btn.pressed.connect(_on_logout_pressed)
	_exit_btn.pressed.connect(_on_exit_pressed)


func _load_data() -> void:
	await _refresh_user_and_money()
	HeroManager.load_heroes()
	_switch_chat_channel("general")


func _refresh_user_and_money() -> void:
	var me: Dictionary = await NetworkManager.get_json(ApiRoutes.AUTH_ME)
	if me.get("ok", false):
		AppState.consume_authenticated_me_response(me)
	_money_label.text = "◈ %s" % AppState.balance()
	print("[HeroGeneration] Current user/money loaded: %s" % AppState.balance())


func _on_num_pressed(digit: int) -> void:
	print("[HeroGeneration] Number button pressed: %d" % digit)
	var current := _boost_display.text
	if current == "0":
		current = ""
	if current.length() >= _MAX_INPUT_LEN:
		return
	_boost_display.text = current + str(digit)
	_on_display_changed(_boost_display.text)


func _on_display_changed(new_text: String) -> void:
	if _display_guard:
		return
	_display_guard = true
	var digits_only := ""
	for i in new_text.length():
		var c := new_text[i]
		if c >= "0" and c <= "9":
			digits_only += c
	if digits_only == "":
		digits_only = "0"
	elif digits_only.length() > _MAX_INPUT_LEN:
		digits_only = digits_only.substr(0, _MAX_INPUT_LEN)
	if digits_only != new_text:
		_boost_display.text = digits_only
	_display_guard = false
	print("[HeroGeneration] Input changed: %s" % digits_only)


func _on_clear_pressed() -> void:
	_boost_display.text = "0"
	_status_label.text = ""
	print("[HeroGeneration] Clear pressed")


func _on_all_pressed() -> void:
	var balance_text := str(AppState.balance())
	var integral := balance_text.split(".")[0]
	var all_value := int(integral) if integral.is_valid_int() else 0
	if all_value < 0:
		all_value = 0
	_boost_display.text = str(all_value)
	_status_label.text = "Using max available boost from current balance."
	print("[HeroGeneration] All pressed: %d" % all_value)


func _on_generate_pressed() -> void:
	print("[HeroGeneration] Generate pressed")
	var boost_amount := int(_boost_display.text)
	if boost_amount < 0:
		_status_label.text = "Boost amount cannot be negative."
		_status_label.add_theme_color_override("font_color", Palette.TEXT_DANGER)
		return

	_set_generating(true)
	_status_label.text = "Generating hero..."
	_status_label.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)
	print("[HeroGeneration] Generation request started: boost_amount=%d" % boost_amount)

	var result: Dictionary = await NetworkManager.post_json(ApiRoutes.HERO_GENERATE, {
		"boost_amount": boost_amount
	})

	_set_generating(false)

	if result.get("ok", false):
		_status_label.text = "Hero generation complete."
		_status_label.add_theme_color_override("font_color", Palette.TEXT_SUCCESS)
		print("[HeroGeneration] Generation success")
		HeroManager.load_heroes()
		await _refresh_user_and_money()
	else:
		var err_msg := str(result.get("error", "Hero generation failed."))
		_status_label.text = err_msg
		_status_label.add_theme_color_override("font_color", Palette.TEXT_DANGER)
		print("[HeroGeneration] Generation failure: %s" % err_msg)


func _set_generating(generating: bool) -> void:
	_generate_action_btn.disabled = generating
	_generate_action_btn.text = "Generating..." if generating else "Generate"
	_boost_display.editable = not generating
	_clear_btn.disabled = generating
	_all_btn.disabled = generating


func _on_heroes_loaded(heroes: Array) -> void:
	for child in _hero_strip_row.get_children():
		child.queue_free()

	if heroes.is_empty():
		var label := Label.new()
		label.text = "No heroes detected. Generate your first hero."
		label.add_theme_color_override("font_color", Palette.TEXT_MUTED)
		_hero_strip_row.add_child(label)
		return

	for hero: Dictionary in heroes:
		var btn := Button.new()
		btn.text = str(hero.get("name", "Hero"))
		btn.custom_minimum_size = Vector2(110, 52)
		btn.disabled = true
		_hero_strip_row.add_child(btn)

	var empty_count := maxi(0, _HERO_SLOT_MIN - heroes.size())
	for i in empty_count:
		var empty_btn := Button.new()
		empty_btn.text = "—"
		empty_btn.custom_minimum_size = Vector2(110, 52)
		empty_btn.disabled = true
		_hero_strip_row.add_child(empty_btn)


func _on_hero_load_failed(_error: String) -> void:
	for child in _hero_strip_row.get_children():
		child.queue_free()
	var label := Label.new()
	label.text = "Failed to load heroes."
	label.add_theme_color_override("font_color", Palette.TEXT_DANGER)
	_hero_strip_row.add_child(label)


func _switch_chat_channel(channel: String) -> void:
	_current_chat_channel = channel
	_chat_messages.clear()
	_chat_messages.text = ""

	_general_tab_btn.set_pressed_no_signal(channel == "general")
	_trade_tab_btn.set_pressed_no_signal(channel == "trade")
	_private_tab_btn.set_pressed_no_signal(channel == "private")

	if channel == "private":
		_chat_messages.append_text("[color=#555555]Select a player to start private chat.[/color]\n")
		_chat_input.editable = false
		_send_btn.disabled = true
		ChatManager.disconnect_current()
		print("[HeroGeneration] Chat tab loaded: private (no target)")
		return

	_chat_input.editable = true
	_send_btn.disabled = false

	var history: Array = await ChatManager.load_history(channel)
	for msg: Dictionary in history:
		_append_chat_message(msg)

	ChatManager.connect_channel(channel)
	print("[HeroGeneration] Chat tab loaded: %s" % channel)


func _append_chat_message(data: Dictionary) -> void:
	var sender_name: String = str(data.get(
		"username",
		"User#%s" % str(data.get("sender_id", "?"))
	))
	_chat_messages.append_text("[color=#00d0ff]%s[/color]: %s\n" % [sender_name, str(data.get("text", ""))])


func _on_chat_message(channel: String, data: Dictionary) -> void:
	if channel == _current_chat_channel:
		_append_chat_message(data)


func _send_chat_message() -> void:
	var text := _chat_input.text.strip_edges()
	if text == "":
		return
	_chat_input.text = ""
	ChatManager.send_message(text)


func _on_general_tab() -> void:
	_switch_chat_channel("general")


func _on_trade_tab() -> void:
	_switch_chat_channel("trade")


func _on_private_tab() -> void:
	_switch_chat_channel("private")


func _on_send_chat() -> void:
	_send_chat_message()


func _on_chat_submitted(_text: String) -> void:
	_send_chat_message()


func _on_settings_pressed() -> void:
	print("[HeroGeneration] Settings (no UIManager scene yet)")


func _on_auction_pressed() -> void:
	UIManager.navigate_to("Auction")


func _on_generate_nav_pressed() -> void:
	print("[HeroGeneration] Generate nav pressed (already in scene)")


func _on_arena_pressed() -> void:
	UIManager.navigate_to("Arena")


func _on_hero_pressed() -> void:
	UIManager.navigate_to("PlayerHub")


func _on_warehouse_pressed() -> void:
	UIManager.navigate_to("Warehouse")


func _on_logout_pressed() -> void:
	ChatManager.disconnect_current()
	EventBus.logout_requested.emit()


func _on_exit_pressed() -> void:
	get_tree().quit()


func _on_back_pressed() -> void:
	print("[HeroGeneration] Back pressed")
	UIManager.navigate_to("PlayerHub")


func _exit_tree() -> void:
	ChatManager.disconnect_current()
	if HeroManager.heroes_loaded.is_connected(_on_heroes_loaded):
		HeroManager.heroes_loaded.disconnect(_on_heroes_loaded)
	if HeroManager.hero_load_failed.is_connected(_on_hero_load_failed):
		HeroManager.hero_load_failed.disconnect(_on_hero_load_failed)
	if ChatManager.message_received.is_connected(_on_chat_message):
		ChatManager.message_received.disconnect(_on_chat_message)
