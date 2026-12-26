extends Control
const Experience := preload("res://scripts/ui/experience/ExperienceStyle.gd")
const ExperienceWords := preload("res://scripts/ui/experience/ExperienceText.gd")
## Hero generation terminal scene.
## Server-owned generation with one durable idempotent intent across retries.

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

# Hero strip
@onready var _hero_strip_row: HBoxContainer = %HeroStripRow
@onready var _empty_strip_label: Label = %EmptyStripLabel

const _HERO_SLOT_MIN := 5
const _MAX_INPUT_LEN := 9
const GenerationOperation := preload("res://scripts/generation/GenerationOperation.gd")
const HeroDockScript := preload("res://scripts/ui/components/HeroDock.gd")
const Stats := preload("res://scripts/ui/components/StatPresentation.gd")
var _generation_store := GenerationOperation.new()
var _pending_generation: Dictionary = {}
var _generation_busy := false
var _generation_initial_loading := true
var _generation_storage_failed := false
var _generation_cost_label: Label
var _last_generated_hero: Dictionary = {}
var _generation_owned_count := 0
var _generation_result_name: Label
var _generation_result_body: Label
var _generation_placeholder: PanelContainer

var _display_guard: bool = false


func _ready() -> void:
	_apply_theme()
	Experience.install(self, "generation")
	_console_title.text = ExperienceWords.text("generation").to_upper()
	_clear_btn.text = ExperienceWords.text("clear")
	_all_btn.text = ExperienceWords.text("all")
	_empty_strip_label.text = ExperienceWords.text("no_heroes")
	_generate_action_btn.text = ExperienceWords.text("generate_action")
	var strip_title := find_child("StripTitle", true, false) as Label
	if strip_title != null:
		strip_title.text = ExperienceWords.text("roster")
	_setup_creation_result()
	_connect_signals()
	_generation_cost_label = Experience.label("", 14)
	_generation_cost_label.name = "GenerationCost"
	_generation_cost_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	var terminal: Node = _generate_action_btn.get_parent()
	terminal.add_child(_generation_cost_label)
	terminal.move_child(_generation_cost_label, _generate_action_btn.get_index())
	_update_generation_cost()
	await _load_data()
	print("[HeroGeneration] Ready")


func _copy(english: String, ukrainian: String, polish: String) -> String:
	return [english, ukrainian, polish][maxi(0, ["en", "uk", "pl"].find(ExperienceWords.Language.current_locale()))]


func _setup_creation_result() -> void:
	var area: HBoxContainer = $MainLayout/ContentArea
	area.add_theme_constant_override("separation", 12)
	var terminal: VBoxContainer = $MainLayout/ContentArea/CenterArea/CenterMargin/CenterVBox
	terminal.size_flags_horizontal = Control.SIZE_SHRINK_CENTER
	terminal.custom_minimum_size.x = 480
	terminal.add_theme_constant_override("separation", 6)
	var field := Experience.label(_copy("CREATION BOOST", "ВНЕСОК У СТВОРЕННЯ", "WZMOCNIENIE TWORZENIA"), 13, Palette.CYAN)
	terminal.add_child(field)
	terminal.move_child(field, _boost_display.get_index())
	var pad: GridContainer = terminal.get_node("PadGrid")
	pad.add_theme_constant_override("v_separation", 6)
	for node: Node in pad.get_children():
		if node is Button:
			node.custom_minimum_size = Vector2(140, 44)
			node.size_flags_horizontal = Control.SIZE_EXPAND_FILL
			node.add_theme_font_size_override("font_size", 15)
	var right: VBoxContainer = $MainLayout/ContentArea/RightArea
	right.custom_minimum_size.x = 320
	$MainLayout/ContentArea/RightArea/BackPanel.hide()
	var card := PanelContainer.new()
	card.name = "GenerationResultCard"
	card.size_flags_vertical = Control.SIZE_EXPAND_FILL
	card.add_theme_stylebox_override("panel", Experience.panel(Palette.CYAN_DIM))
	right.add_child(card)
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 8)
	card.add_child(box)
	box.add_child(Experience.label("RECRUITMENT // GRID", 12, Palette.CYAN))
	box.add_child(Experience.label(_copy("NEW FIGHTER", "НОВИЙ БОЄЦЬ", "NOWY WOJOWNIK"), 22, Palette.TEXT_BRIGHT))
	box.add_child(Experience.label(_copy("Choose a boost on the left. Your new fighter appears here after creation.", "Оберіть внесок ліворуч. Після створення тут з’явиться новий боєць.", "Wybierz wzmocnienie po lewej. Po utworzeniu pojawi się tu nowy wojownik."), 14))
	_generation_placeholder = PanelContainer.new()
	_generation_placeholder.custom_minimum_size.y = 72
	_generation_placeholder.add_theme_stylebox_override("panel", Experience.panel(Palette.BORDER_FAINT))
	box.add_child(_generation_placeholder)
	var glyph := Experience.label("◇", 48, Palette.CYAN)
	glyph.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_generation_placeholder.add_child(glyph)
	_generation_result_name = Experience.label("", 19, Palette.TEXT_BRIGHT)
	box.add_child(_generation_result_name)
	_generation_result_body = Experience.label("", 14)
	box.add_child(_generation_result_body)
	box.add_child(Experience.label(ExperienceWords.text("generation_quality_note"), 12))
	var spacer := Control.new()
	spacer.size_flags_vertical = Control.SIZE_EXPAND_FILL
	box.add_child(spacer)
	_back_btn.reparent(box)
	_back_btn.text = _copy("Return to command", "До штабу", "Do centrum")
	_back_btn.size_flags_horizontal = Control.SIZE_FILL
	_back_btn.custom_minimum_size.y = 44
	_refresh_creation_result()


func _refresh_creation_result() -> void:
	if _generation_result_body == null:
		return
	var complete := not _last_generated_hero.is_empty()
	_generation_placeholder.visible = not complete
	_generation_result_name.visible = complete
	_generation_result_name.text = str(_last_generated_hero.get("name", "")) if complete else ""
	var lines: Array[String] = []
	if complete:
		lines.append(Stats.role(_last_generated_hero.get("primary_role")) + " · " + Stats.hp_text(_last_generated_hero))
	if _generation_owned_count >= _HERO_SLOT_MIN:
		lines.append(_copy("Squad full: %d / 5. Manage your heroes before adding another fighter.", "Загін заповнений: %d / 5. Керуйте наявними героями, перш ніж додавати нового бійця.", "Drużyna pełna: %d / 5. Zarządzaj bohaterami przed dodaniem kolejnego wojownika.") % _generation_owned_count)
	else:
		lines.append(_copy("Squad: %d / 5. A boost of 0 creates a fighter for free.", "Бійців у загоні: %d / 5. Внесок 0 означає безкоштовне створення.", "Drużyna: %d / 5. Wzmocnienie 0 oznacza bezpłatne utworzenie.") % _generation_owned_count)
	_generation_result_body.text = "\n\n".join(lines)


func _apply_theme() -> void:
	theme = ThemeController.grid_theme

	_style_panel($MainLayout/TopBar)
	_style_panel($MainLayout/ContentArea/CenterArea)
	_style_panel($MainLayout/ContentArea/RightArea/BackPanel)
	_style_panel($MainLayout/BottomStrip)

	_console_title.add_theme_color_override("font_color", Palette.CYAN)
	_console_title.add_theme_font_size_override("font_size", 18)

	_money_label.add_theme_color_override("font_color", Palette.GOLD)
	_money_label.add_theme_font_size_override("font_size", 14)

	_generate_btn.add_theme_stylebox_override("normal", ThemeController.cta_btn_sb())
	_generate_btn.add_theme_color_override("font_color", Palette.GOLD)

	_generate_action_btn.add_theme_stylebox_override("normal", ThemeController.cta_btn_sb())
	_generate_action_btn.add_theme_color_override("font_color", Palette.GOLD)
	_generate_action_btn.add_theme_font_size_override("font_size", 16)
	_generate_action_btn.theme_type_variation = "NeonPrimaryButton"
	_generate_action_btn.custom_minimum_size.y = 48

	_status_label.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)
	_status_label.add_theme_font_size_override("font_size", 14)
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
	_generation_initial_loading = true
	_set_generating(false)
	var context := _generation_context()
	await _refresh_user_and_money()
	if not _same_generation_context(context):
		return
	await _load_generation_roster()
	if not _same_generation_context(context):
		return
	_generation_initial_loading = false
	_set_generating(false)
	await _recover_generation()


func _load_generation_roster() -> void:
	await HeroManager.load_heroes()
	# A Hub read may already be in flight; do not create against that old view.
	while is_inside_tree() and HeroManager._loading:
		await get_tree().process_frame


func _refresh_user_and_money() -> void:
	var request_user := AppState.user_id()
	var request_token := AppState.access_token()
	var me: Dictionary = await NetworkManager.get_json(ApiRoutes.AUTH_ME)
	if not is_inside_tree() or request_user != AppState.user_id() or request_token != AppState.access_token():
		return
	if me.get("ok", false):
		AppState.consume_authenticated_me_response(me)
	_money_label.text = "◈ %s" % AppState.balance()
	print("[HeroGeneration] Current user/money loaded: %s" % AppState.balance())


func _on_num_pressed(digit: int) -> void:
	if _generation_busy or not _pending_generation.is_empty() or _generation_storage_failed:
		return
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
	if not _pending_generation.is_empty():
		_display_guard = true
		_boost_display.text = str(_pending_generation.boost_amount)
		_display_guard = false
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
	_update_generation_cost()
	print("[HeroGeneration] Input changed: %s" % digits_only)


func _on_clear_pressed() -> void:
	if _generation_busy or not _pending_generation.is_empty() or _generation_storage_failed:
		return
	_boost_display.text = "0"
	_status_label.text = ""
	_update_generation_cost()
	print("[HeroGeneration] Clear pressed")


func _on_all_pressed() -> void:
	if _generation_busy or not _pending_generation.is_empty() or _generation_storage_failed:
		return
	var balance_text := str(AppState.balance())
	var integral := balance_text.split(".")[0]
	var all_value := (GenerationOperation.MAX_BOOST_AMOUNT if integral.length() > 5 else int(integral)) if integral.is_valid_int() else 0
	if all_value < 0:
		all_value = 0
	_boost_display.text = str(mini(GenerationOperation.MAX_BOOST_AMOUNT, all_value))
	_status_label.text = ExperienceWords.text("max_boost")
	_update_generation_cost()
	print("[HeroGeneration] All pressed: %d" % all_value)


func _generation_context() -> Dictionary:
	return {"user_id": AppState.user_id(), "origin": ServerConfig.base_url()}


func _same_generation_context(context: Dictionary) -> bool:
	return is_inside_tree() and context.user_id == AppState.user_id() and context.origin == ServerConfig.base_url()


func _update_generation_cost() -> void:
	if _generation_cost_label == null:
		return
	var spend := int(_pending_generation.get("boost_amount", int(_boost_display.text)))
	_generation_cost_label.text = ExperienceWords.text("generation_cost") % [spend, GenerationOperation.MAX_BOOST_AMOUNT, AppState.balance()]
	_generation_cost_label.tooltip_text = ExperienceWords.text("generation_quality_note")
	_refresh_creation_result()


func _load_generation_pending(context: Dictionary) -> bool:
	var saved: Dictionary = _generation_store.load_pending(str(context.origin), int(context.user_id))
	_generation_storage_failed = not saved.get("ok", false)
	if _generation_storage_failed:
		_status_label.text = ExperienceWords.text("generation_storage_failed")
		_set_generating(false)
		return false
	_pending_generation = saved.pending
	if not _pending_generation.is_empty():
		_boost_display.text = str(_pending_generation.boost_amount)
	_set_generating(false)
	return true


func _recover_generation() -> void:
	if _generation_busy:
		return
	var context := _generation_context()
	if not _same_generation_context(context) or int(context.user_id) <= 0 or not _load_generation_pending(context) or _pending_generation.is_empty():
		return
	_set_generating(true)
	_status_label.text = ExperienceWords.text("generation_reconciling")
	await _reconcile_generation(context)
	if _same_generation_context(context):
		_set_generating(false)


func _on_generate_pressed() -> void:
	if _generation_initial_loading or _generation_busy or _generate_action_btn.disabled or _generation_storage_failed:
		return
	var context := _generation_context()
	if int(context.user_id) <= 0 or not _load_generation_pending(context):
		return
	var first_send := false
	if _pending_generation.is_empty():
		var boost_amount := int(_boost_display.text)
		if boost_amount < 0 or boost_amount > GenerationOperation.MAX_BOOST_AMOUNT:
			_status_label.text = ExperienceWords.text("boost_limit")
			return
		if HeroManager.get_heroes().size() >= 5:
			_status_label.text = ExperienceWords.text("generation_capacity")
			return
		var begun: Dictionary = _generation_store.begin(str(context.origin), int(context.user_id), ExperienceWords.Language.current_locale(), boost_amount)
		if not begun.get("ok", false):
			_generation_storage_failed = true
			_status_label.text = ExperienceWords.text("generation_storage_failed")
			_set_generating(false)
			return
		_pending_generation = begun.pending
		first_send = bool(begun.created)
	_set_generating(true)
	_status_label.text = ExperienceWords.text("generating" if first_send else "generation_reconciling")
	_status_label.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)
	if not first_send:
		var reconciled: String = await _reconcile_generation(context)
		if not _same_generation_context(context):
			return
		if reconciled != "UNKNOWN":
			_set_generating(false)
			return
	var result: Dictionary = await _generation_post(_pending_generation.duplicate(true))
	if not _same_generation_context(context):
		return
	if result.get("ok", false) and int(result.get("id", 0)) > 0:
		await _complete_generation(context, result)
	else:
		# A missing/failed response is not proof that the server did not commit.
		var reconciled: String = await _reconcile_generation(context)
		if not _same_generation_context(context):
			return
		if reconciled == "UNKNOWN" and int(result.get("_status_code", 0)) in [400, 403, 422]:
			if _generation_store.acknowledge(str(context.origin), int(context.user_id), str(_pending_generation.operation_id)):
				_pending_generation.clear()
				_status_label.text = _generation_error_message(result)
				_status_label.add_theme_color_override("font_color", Palette.TEXT_DANGER)
			await _refresh_generation_state()
	if _same_generation_context(context):
		_set_generating(false)


func _generation_error_message(result: Dictionary) -> String:
	var message := str(result.get("error", ""))
	match message:
		"Maximum heroes limit reached":
			return ExperienceWords.text("generation_capacity")
		"Insufficient available balance for generation":
			return ExperienceWords.text("generation_insufficient")
	return message if not message.is_empty() else ExperienceWords.text("generation_failed")


func _generation_post(pending: Dictionary) -> Dictionary:
	return await NetworkManager.post_json(ApiRoutes.HERO_GENERATE,
		{"locale": pending.locale, "boost_amount": pending.boost_amount},
		PackedStringArray(["Idempotency-Key: %s" % str(pending.operation_id)]))


func _generation_lookup(operation_id: String) -> Dictionary:
	return await NetworkManager.get_json(ApiRoutes.HERO_GENERATION_OPERATION % operation_id)


func _reconcile_generation(context: Dictionary) -> String:
	var receipt: Dictionary = await _generation_lookup(str(_pending_generation.operation_id))
	if not _same_generation_context(context):
		return "UNCONFIRMED"
	if receipt.get("ok", false) and GenerationOperation.receipt_matches(receipt, _pending_generation):
		await _complete_generation(context, receipt.hero)
		return "COMPLETED"
	_status_label.text = ExperienceWords.text("generation_unconfirmed")
	_status_label.add_theme_color_override("font_color", Palette.TEXT_DANGER)
	return "UNKNOWN" if int(receipt.get("_status_code", 0)) == 404 else "UNCONFIRMED"


func _complete_generation(context: Dictionary, hero: Dictionary) -> void:
	if not _generation_store.acknowledge(str(context.origin), int(context.user_id), str(_pending_generation.operation_id)):
		_generation_storage_failed = true
		_status_label.text = ExperienceWords.text("generation_storage_failed")
		return
	_pending_generation.clear()
	_last_generated_hero = hero.duplicate(true)
	AppState.set_active_hero_id(int(hero.id))
	_status_label.text = "%s %s" % [ExperienceWords.text("generation_complete"), str(hero.get("name", ""))]
	_status_label.add_theme_color_override("font_color", Palette.TEXT_SUCCESS)
	await _refresh_generation_state()


func _refresh_generation_state() -> void:
	await _load_generation_roster()
	await _refresh_user_and_money()


func _set_generating(generating: bool) -> void:
	_generation_busy = generating
	var locked := _generation_initial_loading or generating or not _pending_generation.is_empty() or _generation_storage_failed
	var squad_full := _generation_owned_count >= _HERO_SLOT_MIN and _pending_generation.is_empty()
	_generate_action_btn.disabled = _generation_initial_loading or generating or _generation_storage_failed or squad_full
	_generate_action_btn.text = ExperienceWords.text("generating" if generating else ("generation_retry" if not _pending_generation.is_empty() else "generate_action"))
	_boost_display.editable = not locked
	_clear_btn.disabled = locked
	_all_btn.disabled = locked
	for digit in range(10):
		var number := find_child("Num%dBtn" % digit, true, false) as Button
		if number != null:
			number.disabled = locked
	_update_generation_cost()


func _on_heroes_loaded(heroes: Array) -> void:
	_generation_owned_count = heroes.size()
	HeroDockScript.render_into(_hero_strip_row, heroes, AppState.active_hero_id(), "HeroGeneration", Callable(), _HERO_SLOT_MIN, false, ExperienceWords.text("no_heroes"))
	_set_generating(_generation_busy)


func _on_hero_load_failed(_error: String) -> void:
	for child in _hero_strip_row.get_children():
		child.queue_free()
	var label := Label.new()
	label.text = ExperienceWords.text("network_error")
	label.add_theme_color_override("font_color", Palette.TEXT_DANGER)
	_hero_strip_row.add_child(label)


func _on_settings_pressed() -> void:
	print("[HeroGeneration] Navigation: Settings")
	UIManager.navigate_to("Settings")


func _on_auction_pressed() -> void:
	UIManager.navigate_to("Auction")


func _on_generate_nav_pressed() -> void:
	print("[HeroGeneration] Generate nav pressed (already in scene)")


func _on_arena_pressed() -> void:
	UIManager.navigate_to("Arena")


func _on_hero_pressed() -> void:
	UIManager.navigate_to("Hero")


func _on_warehouse_pressed() -> void:
	UIManager.navigate_to("Warehouse")


func _on_logout_pressed() -> void:
	ChatManager.disconnect_current()
	EventBus.logout_requested.emit()


func _on_exit_pressed() -> void:
	UIManager.request_quit()


func _on_back_pressed() -> void:
	print("[HeroGeneration] Back pressed")
	UIManager.navigate_to("PlayerHub")


func _exit_tree() -> void:
	if HeroManager.heroes_loaded.is_connected(_on_heroes_loaded):
		HeroManager.heroes_loaded.disconnect(_on_heroes_loaded)
	if HeroManager.hero_load_failed.is_connected(_on_hero_load_failed):
		HeroManager.hero_load_failed.disconnect(_on_hero_load_failed)
