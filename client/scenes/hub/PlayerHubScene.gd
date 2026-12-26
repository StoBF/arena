extends Control
## Player Hub — main command room after login.
## Loads heroes, shows 3D preview, stats, chat, and navigation.
## Contract: GET /heroes/ → HeroesPaginatedResponse, GET /chat/history → ChatMessageOut[],
##           WS /ws/general, /ws/trade, /ws/private

# === Top Bar ===
@onready var _settings_btn: Button = %SettingsBtn
@onready var _auction_btn: Button = %AuctionBtn
@onready var _generate_btn: Button = %GenerateBtn
@onready var _arena_btn: Button = %ArenaBtn
@onready var _hero_btn: Button = %HeroBtn
@onready var _warehouse_btn: Button = %WarehouseBtn
@onready var _money_label: Label = %MoneyLabel
@onready var _logout_btn: Button = %LogoutBtn

# === Left Panel (Hero Info) ===
@onready var _hero_info_title: Label = %HeroInfoTitle
@onready var _hero_name_label: Label = %HeroNameLabel
@onready var _hero_role_label: Label = %HeroRoleLabel
@onready var _hero_condition_label: Label = %HeroConditionLabel
@onready var _hero_hp_label: Label = %HeroHPLabel
@onready var _hero_gen_label: Label = %HeroGenLabel
@onready var _hero_coherence_label: Label = %HeroCoherenceLabel
@onready var _hero_stability_label: Label = %HeroStabilityLabel
@onready var _empty_hero_label: Label = %EmptyHeroLabel

# === Center (3D Preview) ===
@onready var _preview_camera: Camera3D = %PreviewCamera
@onready var _model_root: Node3D = %ModelRoot

# === Right Panel (Stats) ===
@onready var _stats_title: Label = %StatsTitle
@onready var _detail_name_label: Label = %DetailNameLabel
@onready var _wins_losses_label: Label = %WinsLossesLabel
@onready var _gen_level_detail: Label = %GenLevelDetailLabel
@onready var _health_label: Label = %HealthLabel
@onready var _stamina_label: Label = %StaminaLabel
@onready var _defense_label: Label = %DefenseLabel
@onready var _speed_label: Label = %SpeedLabel
@onready var _agility_label: Label = %AgilityLabel
@onready var _vision_label: Label = %VisionLabel
@onready var _luck_label: Label = %LuckLabel
@onready var _willpower_label: Label = %WillpowerLabel
@onready var _empty_stats_label: Label = %EmptyStatsLabel

# === Chat ===
@onready var _general_tab_btn: Button = %GeneralTabBtn
@onready var _trade_tab_btn: Button = %TradeTabBtn
@onready var _private_tab_btn: Button = %PrivateTabBtn
@onready var _chat_messages: RichTextLabel = %ChatMessages
@onready var _chat_input: LineEdit = %ChatInput
@onready var _send_btn: Button = %SendBtn

# === Bottom Strip ===
@onready var _hero_strip_row: HBoxContainer = %HeroStripRow
@onready var _empty_strip_label: Label = %EmptyStripLabel

var _current_chat_channel: String = "general"
var _hero_model_instance: Node3D = null

const Hero3DScene := preload("res://scenes/presentation/Hero3D.tscn")
const _HERO_SLOT_MIN := 6


func _ready() -> void:
	_apply_theme()
	_setup_preview()
	_connect_data_signals()
	_connect_top_bar_pressed_handlers()
	_load_data()
	print("[PlayerHub] Ready")


# ─── Theme ───────────────────────────────────────────────────────────────

func _apply_theme() -> void:
	theme = ThemeController.grid_theme

	_hero_info_title.add_theme_color_override("font_color", Palette.CYAN)
	_hero_info_title.add_theme_font_size_override("font_size", 11)

	_stats_title.add_theme_color_override("font_color", Palette.CYAN)
	_stats_title.add_theme_font_size_override("font_size", 11)

	var strip_title: Label = $MainLayout/BottomStrip/BottomMargin/BottomContent/StripTitle
	strip_title.add_theme_color_override("font_color", Palette.CYAN)
	strip_title.add_theme_font_size_override("font_size", 11)

	_money_label.add_theme_color_override("font_color", Palette.GOLD)
	_money_label.add_theme_font_size_override("font_size", 14)

	_hero_name_label.add_theme_color_override("font_color", Palette.TEXT_BRIGHT)
	_hero_name_label.add_theme_font_size_override("font_size", 16)

	_detail_name_label.add_theme_color_override("font_color", Palette.TEXT_BRIGHT)
	_detail_name_label.add_theme_font_size_override("font_size", 14)

	_empty_hero_label.add_theme_color_override("font_color", Palette.TEXT_MUTED)
	_empty_strip_label.add_theme_color_override("font_color", Palette.TEXT_MUTED)
	_empty_stats_label.add_theme_color_override("font_color", Palette.TEXT_MUTED)

	for label: Label in [
		_hero_role_label, _hero_condition_label, _hero_hp_label,
		_hero_gen_label, _hero_coherence_label, _hero_stability_label,
	]:
		label.add_theme_font_size_override("font_size", 12)

	for label: Label in [
		_wins_losses_label, _gen_level_detail,
		_health_label, _stamina_label, _defense_label,
		_speed_label, _agility_label, _vision_label,
		_luck_label, _willpower_label,
	]:
		label.add_theme_font_size_override("font_size", 12)
		label.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)

	_style_panel($MainLayout/TopBar)
	_style_panel($MainLayout/ContentArea/LeftPanel)
	_style_panel($MainLayout/ContentArea/CenterPanel)
	_style_panel($MainLayout/ContentArea/RightArea/StatsPanel)
	_style_panel($MainLayout/ContentArea/RightArea/ChatPanel)
	_style_panel($MainLayout/BottomStrip)

	_chat_messages.add_theme_font_size_override("normal_font_size", 12)

	_general_tab_btn.add_theme_font_size_override("font_size", 11)
	_trade_tab_btn.add_theme_font_size_override("font_size", 11)
	_private_tab_btn.add_theme_font_size_override("font_size", 11)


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


# ─── 3D Preview ──────────────────────────────────────────────────────────

func _setup_preview() -> void:
	_set_preview_camera_current(true)
	_preview_camera.position = Vector3(0.0, 1.35, 3.1)
	_preview_camera.fov = 30.0
	_preview_camera.look_at(Vector3(0.0, 0.85, 0.0))


func _load_hero_model(hero: Dictionary = {}) -> void:
	if _hero_model_instance != null:
		_hero_model_instance.queue_free()
		_hero_model_instance = null

	_hero_model_instance = Hero3DScene.instantiate() as Node3D
	if _hero_model_instance == null:
		print("[PlayerHub] Failed to instantiate Hero3D prefab.")
		return
	_model_root.add_child(_hero_model_instance)
	if _hero_model_instance.has_method("configure_from_hero"):
		_hero_model_instance.call("configure_from_hero", hero)
	if _hero_model_instance.has_method("play_action"):
		_hero_model_instance.call("play_action", "idle")
	print("[PlayerHub] 3D preview updated")


# ─── Data Loading ────────────────────────────────────────────────────────

func _connect_data_signals() -> void:
	HeroManager.heroes_loaded.connect(_on_heroes_loaded)
	HeroManager.hero_load_failed.connect(_on_hero_load_failed)
	ChatManager.message_received.connect(_on_chat_message)


func _connect_top_bar_pressed_handlers() -> void:
	if not _settings_btn.pressed.is_connected(_on_settings_pressed):
		_settings_btn.pressed.connect(_on_settings_pressed)
	if not _auction_btn.pressed.is_connected(_on_auction_pressed):
		_auction_btn.pressed.connect(_on_auction_pressed)
	if not _generate_btn.pressed.is_connected(_on_generate_pressed):
		_generate_btn.pressed.connect(_on_generate_pressed)
	if not _arena_btn.pressed.is_connected(_on_arena_pressed):
		_arena_btn.pressed.connect(_on_arena_pressed)
	if not _hero_btn.pressed.is_connected(_on_hero_pressed):
		_hero_btn.pressed.connect(_on_hero_pressed)
	if not _warehouse_btn.pressed.is_connected(_on_warehouse_pressed):
		_warehouse_btn.pressed.connect(_on_warehouse_pressed)
	if not _logout_btn.pressed.is_connected(_on_logout_pressed):
		_logout_btn.pressed.connect(_on_logout_pressed)

	if not _general_tab_btn.pressed.is_connected(_on_general_tab):
		_general_tab_btn.pressed.connect(_on_general_tab)
	if not _trade_tab_btn.pressed.is_connected(_on_trade_tab):
		_trade_tab_btn.pressed.connect(_on_trade_tab)
	if not _private_tab_btn.pressed.is_connected(_on_private_tab):
		_private_tab_btn.pressed.connect(_on_private_tab)

	if not _send_btn.pressed.is_connected(_on_send_chat):
		_send_btn.pressed.connect(_on_send_chat)
	if not _chat_input.text_submitted.is_connected(_on_chat_submitted):
		_chat_input.text_submitted.connect(_on_chat_submitted)


func _load_data() -> void:
	_update_money_display()
	HeroManager.load_heroes()
	_switch_chat_channel("general")


func _update_money_display() -> void:
	_money_label.text = "◈ %s" % AppState.balance()
	print("[PlayerHub] Money loaded: %s" % AppState.balance())


# ─── Heroes ──────────────────────────────────────────────────────────────

func _on_heroes_loaded(heroes: Array) -> void:
	print("[PlayerHub] Heroes loaded: %d" % heroes.size())
	_build_hero_strip(heroes)
	_select_active_hero(heroes)


func _on_hero_load_failed(error: String) -> void:
	print("[PlayerHub] Hero load failed: %s" % error)
	_show_empty_hero_state()


func _build_hero_strip(heroes: Array) -> void:
	for child in _hero_strip_row.get_children():
		child.queue_free()

	if heroes.is_empty():
		var label := Label.new()
		label.text = "No heroes detected. Generate your first hero."
		label.add_theme_color_override("font_color", Palette.TEXT_MUTED)
		label.add_theme_font_size_override("font_size", 12)
		_hero_strip_row.add_child(label)
		return

	for hero: Dictionary in heroes:
		var btn := Button.new()
		var hero_name: String = str(hero.get("name", "Hero"))
		var hero_id: int = int(hero.get("id", 0))
		btn.text = hero_name
		btn.custom_minimum_size = Vector2(110, 56)
		btn.tooltip_text = "Select %s" % hero_name
		btn.set_meta("hero_id", hero_id)
		btn.pressed.connect(_on_hero_strip_clicked.bind(hero_id))
		_hero_strip_row.add_child(btn)

	var empty_count := maxi(0, _HERO_SLOT_MIN - heroes.size())
	for i in empty_count:
		var empty_btn := Button.new()
		empty_btn.text = "—"
		empty_btn.custom_minimum_size = Vector2(110, 56)
		empty_btn.disabled = true
		_hero_strip_row.add_child(empty_btn)


func _select_active_hero(heroes: Array) -> void:
	if heroes.is_empty():
		AppState.set_active_hero_id(0)
		_show_empty_hero_state()
		print("[PlayerHub] No heroes — empty state")
		return

	var current_id: int = AppState.active_hero_id()
	var found := false
	for hero: Dictionary in heroes:
		if int(hero.get("id", 0)) == current_id:
			found = true
			_update_hero_panels(hero)
			break

	if not found:
		var first_hero: Dictionary = heroes[0]
		_update_hero_panels(first_hero)
		print("[PlayerHub] Active hero chosen: id=%d (first available)" % int(first_hero.get("id", 0)))
	else:
		print("[PlayerHub] Active hero kept: id=%d" % current_id)


func _update_hero_panels(hero: Dictionary) -> void:
	var hero_id: int = int(hero.get("id", 0))
	AppState.set_active_hero_id(hero_id)

	# --- Left panel ---
	_hero_name_label.text = str(hero.get("name", "Unknown"))
	_hero_role_label.text = "Role: %s" % str(hero.get("primary_role", "—"))

	var condition: String = str(hero.get("condition", "HEALTHY"))
	_hero_condition_label.text = "Condition: %s" % condition
	match condition:
		"HEALTHY":
			_hero_condition_label.add_theme_color_override("font_color", Palette.GREEN)
		"WOUNDED", "SEVERELY_INJURED", "CRIPPLED":
			_hero_condition_label.add_theme_color_override("font_color", Palette.GOLD)
		"DEAD":
			_hero_condition_label.add_theme_color_override("font_color", Palette.RED)
		_:
			_hero_condition_label.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)

	var current_hp: int = int(hero.get("current_hp", 0))
	var max_hp: int = current_hp
	var derived: Variant = hero.get("derived_stats", null)
	if derived is Dictionary and int(derived.get("max_hp", 0)) > 0:
		max_hp = int(derived["max_hp"])
	elif hero.get("max_hp_override") != null:
		max_hp = int(hero["max_hp_override"])
	_hero_hp_label.text = "HP: %d / %d" % [current_hp, max_hp]

	_hero_gen_label.text = "Gen Level: %d" % int(hero.get("hero_generation_level", 1))
	_hero_coherence_label.text = "Coherence: %.2f" % float(hero.get("hero_coherence", 1.0))
	_hero_stability_label.text = "Stability: %.2f" % float(hero.get("stability", 1.0))

	_empty_hero_label.visible = false
	for label: Label in [
		_hero_name_label, _hero_role_label, _hero_condition_label,
		_hero_hp_label, _hero_gen_label, _hero_coherence_label, _hero_stability_label,
	]:
		label.visible = true

	# --- Right panel ---
	_detail_name_label.text = str(hero.get("name", "Unknown"))

	var kills: int = int(hero.get("total_kills", 0))
	var deaths: int = int(hero.get("total_deaths", 0))
	_wins_losses_label.text = "W: %d / L: %d" % [kills, deaths]
	_gen_level_detail.text = "Gen Level: %d" % int(hero.get("hero_generation_level", 1))

	var stats: Variant = hero.get("stats", null)
	if stats is Dictionary and not stats.is_empty():
		_health_label.text = "HP: %d" % int(stats.get("health", 0))
		_stamina_label.text = "STA: %d" % int(stats.get("stamina", 0))
		_defense_label.text = "DEF: %d" % int(stats.get("defense", 0))
		_speed_label.text = "SPD: %d" % int(stats.get("speed", 0))
		_agility_label.text = "AGI: %d" % int(stats.get("agility", 0))
		_vision_label.text = "VIS: %d" % int(stats.get("vision", 0))
		_luck_label.text = "LCK: %d" % int(stats.get("luck", 0))
		_willpower_label.text = "WIL: %d" % int(stats.get("willpower", 0))
	else:
		for label: Label in [
			_health_label, _stamina_label, _defense_label, _speed_label,
			_agility_label, _vision_label, _luck_label, _willpower_label,
		]:
			label.text = label.text.split(":")[0] + ": —"

	_empty_stats_label.visible = false

	_load_hero_model(hero)
	_highlight_strip_button(hero_id)
	print("[PlayerHub] Hero panels updated: %s (id=%d)" % [str(hero.get("name", "")), hero_id])
	EventBus.hero_selected.emit(hero)


func _show_empty_hero_state() -> void:
	for label: Label in [
		_hero_name_label, _hero_role_label, _hero_condition_label,
		_hero_hp_label, _hero_gen_label, _hero_coherence_label, _hero_stability_label,
	]:
		label.visible = false

	_empty_hero_label.visible = true
	_empty_hero_label.text = "No hero selected"

	_detail_name_label.text = "—"
	_wins_losses_label.text = "W: — / L: —"
	_gen_level_detail.text = "Gen Level: —"

	for label: Label in [
		_health_label, _stamina_label, _defense_label, _speed_label,
		_agility_label, _vision_label, _luck_label, _willpower_label,
	]:
		label.text = label.text.split(":")[0] + ": —"

	_empty_stats_label.visible = true
	_empty_stats_label.text = "No combat data available"


func _highlight_strip_button(active_id: int) -> void:
	for child in _hero_strip_row.get_children():
		if child is Button and not child.disabled:
			var is_active := child.has_meta("hero_id") and int(child.get_meta("hero_id")) == active_id
			if is_active:
				child.add_theme_stylebox_override("normal", ThemeController.cta_btn_sb())
				child.add_theme_color_override("font_color", Palette.GOLD)
			else:
				child.remove_theme_stylebox_override("normal")
				child.remove_theme_color_override("font_color")


func _on_hero_strip_clicked(hero_id: int) -> void:
	print("[PlayerHub] Hero button clicked: id=%d" % hero_id)
	var hero := HeroManager.find_hero(hero_id)
	if not hero.is_empty():
		_update_hero_panels(hero)


# ─── Chat ────────────────────────────────────────────────────────────────

func _switch_chat_channel(channel: String) -> void:
	_current_chat_channel = channel
	_chat_messages.clear()
	_chat_messages.text = ""

	_general_tab_btn.set_pressed_no_signal(channel == "general")
	_trade_tab_btn.set_pressed_no_signal(channel == "trade")
	_private_tab_btn.set_pressed_no_signal(channel == "private")

	if channel == "private":
		_chat_messages.append_text(
			"[color=#555555]Select a player to start private chat.[/color]\n"
		)
		_chat_input.editable = false
		_send_btn.disabled = true
		ChatManager.disconnect_current()
		print("[PlayerHub] Chat tab loaded: private (no target)")
		return

	_chat_input.editable = true
	_send_btn.disabled = false

	var history: Array = await ChatManager.load_history(channel)
	_chat_messages.clear()
	for msg: Dictionary in history:
		_append_chat_message(msg)

	ChatManager.connect_channel(channel)
	print("[PlayerHub] Chat tab loaded: %s (%d history messages)" % [channel, history.size()])


func _append_chat_message(data: Dictionary) -> void:
	var sender_name: String = str(data.get(
		"username",
		"User#%s" % str(data.get("sender_id", "?"))
	))
	var text: String = str(data.get("text", ""))
	_chat_messages.append_text(
		"[color=#00d0ff]%s[/color]: %s\n" % [sender_name, text]
	)


func _on_chat_message(channel: String, data: Dictionary) -> void:
	if channel == _current_chat_channel:
		_append_chat_message(data)


func _send_chat_message() -> void:
	var text := _chat_input.text.strip_edges()
	if text == "":
		return
	_chat_input.text = ""
	ChatManager.send_message(text)


# ─── Navigation ──────────────────────────────────────────────────────────

func _on_settings_pressed() -> void:
	print("[PlayerHub] Navigation: Settings (no UIManager scene yet)")


func _on_auction_pressed() -> void:
	print("[PlayerHub] Navigation: Auction")
	UIManager.navigate_to("Auction")


func _on_generate_pressed() -> void:
	print("[PlayerHub] Navigation: Generate")
	UIManager.navigate_to("Generate")


func _on_arena_pressed() -> void:
	print("[PlayerHub] Navigation: Arena")
	UIManager.navigate_to("Arena")


func _on_hero_pressed() -> void:
	print("[PlayerHub] Navigation: Hero")
	UIManager.navigate_to("HeroDetail")


func _on_warehouse_pressed() -> void:
	print("[PlayerHub] Navigation: Warehouse")
	UIManager.navigate_to("Warehouse")


func _on_logout_pressed() -> void:
	print("[PlayerHub] Logout requested")
	ChatManager.disconnect_current()
	EventBus.logout_requested.emit()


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


func _exit_tree() -> void:
	_set_preview_camera_current(false)
	ChatManager.disconnect_current()
	if HeroManager.heroes_loaded.is_connected(_on_heroes_loaded):
		HeroManager.heroes_loaded.disconnect(_on_heroes_loaded)
	if HeroManager.hero_load_failed.is_connected(_on_hero_load_failed):
		HeroManager.hero_load_failed.disconnect(_on_hero_load_failed)
	if ChatManager.message_received.is_connected(_on_chat_message):
		ChatManager.message_received.disconnect(_on_chat_message)


func _set_preview_camera_current(enabled: bool) -> void:
	if _preview_camera != null and is_instance_valid(_preview_camera):
		_preview_camera.current = enabled
