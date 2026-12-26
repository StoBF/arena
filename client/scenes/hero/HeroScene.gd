extends Control

const Hero3DScene := preload("res://scenes/presentation/Hero3D.tscn")
const _HERO_SLOT_MIN := 6
const _SLOT_TYPES := ["helmet", "chest", "gloves", "legs", "boots", "shoulders"]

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

# Action buttons
@onready var _delete_hero_btn: Button = %DeleteHeroBtn
@onready var _sell_hero_btn: Button = %SellHeroBtn
@onready var _deleted_heroes_btn: Button = %DeletedHeroesBtn
@onready var _back_btn: Button = %BackBtn

# Left panel
@onready var _hero_info_title: Label = %HeroInfoTitle
@onready var _hero_name_label: Label = %HeroNameLabel
@onready var _hero_role_label: Label = %HeroRoleLabel
@onready var _hero_condition_label: Label = %HeroConditionLabel
@onready var _hero_hp_label: Label = %HeroHPLabel
@onready var _hero_gen_label: Label = %HeroGenLabel
@onready var _hero_auction_label: Label = %HeroAuctionLabel
@onready var _hero_availability_label: Label = %HeroAvailabilityLabel

# Center preview + slots
@onready var _preview_camera: Camera3D = %PreviewCamera
@onready var _model_root: Node3D = %ModelRoot
@onready var _helmet_slot_btn: Button = %HelmetSlotBtn
@onready var _chest_slot_btn: Button = %ChestSlotBtn
@onready var _gloves_slot_btn: Button = %GlovesSlotBtn
@onready var _legs_slot_btn: Button = %LegsSlotBtn
@onready var _boots_slot_btn: Button = %BootsSlotBtn
@onready var _shoulders_slot_btn: Button = %ShouldersSlotBtn

# Right detail
@onready var _stats_title: Label = %StatsTitle
@onready var _detail_name_label: Label = %DetailNameLabel
@onready var _wins_loss_label: Label = %WinsLossLabel
@onready var _detail_gen_label: Label = %DetailGenLabel
@onready var _stats_summary_label: Label = %StatsSummaryLabel
@onready var _equip_summary_label: Label = %EquipSummaryLabel

# Chat
@onready var _general_tab_btn: Button = %GeneralTabBtn
@onready var _trade_tab_btn: Button = %TradeTabBtn
@onready var _private_tab_btn: Button = %PrivateTabBtn
@onready var _chat_messages: RichTextLabel = %ChatMessages
@onready var _chat_input: LineEdit = %ChatInput
@onready var _send_btn: Button = %SendBtn

# Bottom strip + dialogs
@onready var _hero_strip_row: HBoxContainer = %HeroStripRow
@onready var _empty_strip_label: Label = %EmptyStripLabel
@onready var _sell_dialog: Control = %SellDialog
@onready var _confirm_delete_dialog: ConfirmationDialog = %ConfirmDeleteDialog

var _current_chat_channel: String = "general"
var _hero_model_instance: Node3D = null
var _current_hero: Dictionary = {}
var _equipment_by_slot: Dictionary = {}
var _slot_buttons: Dictionary = {}


func _ready() -> void:
	print("[HeroScene] ready")
	_connect_top_bar_pressed_handlers()
	_connect_action_bar_pressed_handlers()
	_slot_buttons = {
		"helmet": _helmet_slot_btn,
		"chest": _chest_slot_btn,
		"gloves": _gloves_slot_btn,
		"legs": _legs_slot_btn,
		"boots": _boots_slot_btn,
		"shoulders": _shoulders_slot_btn,
	}

	_apply_theme()
	_setup_preview()
	_connect_data_signals()
	await _load_data()


func _apply_theme() -> void:
	theme = ThemeController.grid_theme

	_hero_info_title.add_theme_color_override("font_color", Palette.CYAN)
	_stats_title.add_theme_color_override("font_color", Palette.CYAN)
	_money_label.add_theme_color_override("font_color", Palette.GOLD)
	_money_label.add_theme_font_size_override("font_size", 14)

	_delete_hero_btn.add_theme_color_override("font_color", Palette.TEXT_DANGER)
	var danger_sb := StyleBoxFlat.new()
	danger_sb.bg_color = Color(0.14, 0.03, 0.04, 1.0)
	danger_sb.set_border_width_all(1)
	danger_sb.border_width_left = 2
	danger_sb.border_color = Palette.RED
	danger_sb.corner_radius_top_left = 0
	danger_sb.corner_radius_top_right = 4
	danger_sb.corner_radius_bottom_left = 4
	danger_sb.corner_radius_bottom_right = 0
	danger_sb.shadow_color = Palette.GLOW_RED
	danger_sb.shadow_size = 4
	_delete_hero_btn.add_theme_stylebox_override("normal", danger_sb)

	_hero_btn.add_theme_stylebox_override("normal", ThemeController.cta_btn_sb())
	_hero_btn.add_theme_color_override("font_color", Palette.GOLD)

	_empty_strip_label.add_theme_color_override("font_color", Palette.TEXT_MUTED)

	for panel: PanelContainer in [
		$MainLayout/TopBar,
		$MainLayout/ActionsBar,
		$MainLayout/ContentArea/LeftPanel,
		$MainLayout/ContentArea/CenterPanel,
		$MainLayout/ContentArea/RightArea/StatsPanel,
		$MainLayout/ContentArea/RightArea/ChatPanel,
		$MainLayout/BottomStrip,
	]:
		var sb := StyleBoxFlat.new()
		sb.bg_color = Palette.PANEL_BG
		sb.set_border_width_all(1)
		sb.border_color = Palette.BORDER_DIM
		sb.corner_radius_top_left = 0
		sb.corner_radius_top_right = 4
		sb.corner_radius_bottom_left = 4
		sb.corner_radius_bottom_right = 0
		panel.add_theme_stylebox_override("panel", sb)


func _setup_preview() -> void:
	_set_preview_camera_current(true)
	_preview_camera.position = Vector3(0.0, 1.35, 3.1)
	_preview_camera.fov = 30.0
	_preview_camera.look_at(Vector3(0.0, 0.85, 0.0))


func _connect_top_bar_pressed_handlers() -> void:
	_settings_btn.pressed.connect(_on_settings_pressed)
	_auction_btn.pressed.connect(_on_auction_pressed)
	_generate_btn.pressed.connect(_on_generate_pressed)
	_arena_btn.pressed.connect(_on_arena_pressed)
	_hero_btn.pressed.connect(_on_hero_nav_pressed)
	_warehouse_btn.pressed.connect(_on_warehouse_pressed)
	_logout_btn.pressed.connect(_on_logout_pressed)
	_exit_btn.pressed.connect(_on_exit_pressed)


func _connect_action_bar_pressed_handlers() -> void:
	_delete_hero_btn.pressed.connect(_on_delete_hero_pressed)
	_sell_hero_btn.pressed.connect(_on_sell_hero_pressed)
	_deleted_heroes_btn.pressed.connect(_on_deleted_heroes_pressed)
	_back_btn.pressed.connect(_on_back_pressed)


func _connect_data_signals() -> void:
	HeroManager.heroes_loaded.connect(_on_heroes_loaded)
	HeroManager.hero_load_failed.connect(_on_hero_load_failed)
	ChatManager.message_received.connect(_on_chat_message)
	_sell_dialog.connect("listed_success", _on_sell_listed_success)


func _load_data() -> void:
	await _refresh_user_and_money()
	HeroManager.load_heroes()
	_switch_chat_channel("general")


func _refresh_user_and_money() -> void:
	var me: Dictionary = await NetworkManager.get_json(ApiRoutes.AUTH_ME)
	if me.get("ok", false):
		AppState.consume_authenticated_me_response(me)
	_money_label.text = "◈ %s" % AppState.balance()


func _on_heroes_loaded(heroes: Array) -> void:
	print("[HeroScene] heroes loaded: ", heroes.size())
	_build_hero_strip(heroes)
	_select_active_hero(heroes)


func _on_hero_load_failed(error: String) -> void:
	print("[HeroScene] Hero load failed: %s" % error)
	_build_hero_strip([])
	_current_hero = {}
	_apply_empty_hero_state()


func _build_hero_strip(heroes: Array) -> void:
	for child in _hero_strip_row.get_children():
		if child == _empty_strip_label:
			continue
		child.queue_free()

	if heroes.is_empty():
		_empty_strip_label.visible = true
		_empty_strip_label.text = "No heroes detected."
		return

	_empty_strip_label.visible = false

	for hero: Dictionary in heroes:
		var btn := Button.new()
		var hero_id := int(hero.get("id", 0))
		var hero_display_name: String = str(hero.get("name", "Hero"))
		btn.text = hero_display_name
		btn.custom_minimum_size = Vector2(110, 52)
		btn.pressed.connect(_on_hero_strip_clicked.bind(hero_id))
		_hero_strip_row.add_child(btn)

	var empty_count := maxi(0, _HERO_SLOT_MIN - heroes.size())
	for i in empty_count:
		var empty_btn := Button.new()
		empty_btn.text = "—"
		empty_btn.custom_minimum_size = Vector2(110, 52)
		empty_btn.disabled = true
		_hero_strip_row.add_child(empty_btn)


func _select_active_hero(heroes: Array) -> void:
	if heroes.is_empty():
		_current_hero = {}
		_apply_empty_hero_state()
		return

	var target_id := AppState.active_hero_id()
	var chosen: Dictionary = {}
	for hero: Dictionary in heroes:
		if int(hero.get("id", 0)) == target_id:
			chosen = hero
			break
	if chosen.is_empty():
		chosen = heroes[0]

	await _set_current_hero(int(chosen.get("id", 0)))


func _set_current_hero(hero_id: int) -> void:
	if hero_id <= 0:
		return
	print("[HeroScene] hero selected: ", hero_id)
	AppState.set_active_hero_id(hero_id)

	var hero_result: Dictionary = await NetworkManager.get_json(ApiRoutes.HEROES_BY_ID % hero_id)
	if not hero_result.get("ok", false):
		print("[HeroScene] Failed to load hero id=%d" % hero_id)
		return
	_current_hero = hero_result
	print("[HeroScene] Hero loaded id=%d name=%s" % [hero_id, str(_current_hero.get("name", ""))])

	await _load_equipment(hero_id)
	_update_hero_panels()
	_load_hero_model()
	if not _current_hero.is_empty():
		EventBus.hero_selected.emit(_current_hero)


func _apply_empty_hero_state() -> void:
	_hero_name_label.text = "—"
	_hero_role_label.text = "Role: —"
	_hero_condition_label.text = "Condition: —"
	_hero_hp_label.text = "HP: —"
	_hero_gen_label.text = "Gen Level: —"
	_hero_auction_label.text = "On Auction: —"
	_hero_availability_label.text = "Available: —"
	_detail_name_label.text = "—"
	_wins_loss_label.text = "W: — / L: —"
	_detail_gen_label.text = "Gen Level: —"
	_stats_summary_label.text = "Stats: —"
	_equip_summary_label.text = "Equipment: —"
	for equip_slot_key in _SLOT_TYPES:
		var b: Button = _slot_buttons[equip_slot_key]
		b.text = equip_slot_key + "\n(empty)"


func _update_hero_panels() -> void:
	var hero_dict := _current_hero
	_hero_name_label.text = str(hero_dict.get("name", "—"))
	_hero_role_label.text = "Role: %s" % str(hero_dict.get("primary_role", "—"))
	_hero_condition_label.text = "Condition: %s" % str(hero_dict.get("condition", "—"))
	_hero_hp_label.text = "HP: %s" % str(hero_dict.get("current_hp", "—"))
	_hero_gen_label.text = "Gen Level: %s" % str(hero_dict.get("hero_generation_level", "—"))
	_hero_auction_label.text = "On Auction: %s" % ("Yes" if bool(hero_dict.get("is_on_auction", false)) else "No")
	_hero_availability_label.text = "Available: %s" % ("Yes" if bool(hero_dict.get("available_for_gameplay", false)) else "No")

	_detail_name_label.text = str(hero_dict.get("name", "—"))
	_wins_loss_label.text = "W: %d / L: %d" % [int(hero_dict.get("total_kills", 0)), int(hero_dict.get("total_deaths", 0))]
	_detail_gen_label.text = "Gen Level: %d" % int(hero_dict.get("hero_generation_level", 1))

	var stats: Variant = hero_dict.get("stats", null)
	if stats is Dictionary and not stats.is_empty():
		_stats_summary_label.text = "Stats: HP %s | DEF %s | SPD %s | AGI %s" % [
			str(stats.get("health", "—")),
			str(stats.get("defense", "—")),
			str(stats.get("speed", "—")),
			str(stats.get("agility", "—")),
		]
	else:
		_stats_summary_label.text = "Stats: —"

	_update_equipment_slot_ui()


func _load_hero_model() -> void:
	if _hero_model_instance != null:
		_hero_model_instance.queue_free()
		_hero_model_instance = null

	_hero_model_instance = Hero3DScene.instantiate() as Node3D
	if _hero_model_instance == null:
		push_warning("[HeroScene] Hero3D prefab failed to instantiate.")
		return
	_model_root.add_child(_hero_model_instance)
	if _hero_model_instance.has_method("configure_from_hero"):
		_hero_model_instance.call("configure_from_hero", _current_hero)
	if _hero_model_instance.has_method("play_action"):
		_hero_model_instance.call("play_action", "idle")
	print("[HeroScene] 3D preview updated")


func _load_equipment(hero_id: int) -> void:
	_equipment_by_slot.clear()
	var result: Dictionary = await NetworkManager.get_json(ApiRoutes.EQUIPMENT_HERO % hero_id)
	if result.get("ok", false):
		var rows: Array = result.get("items", [])
		for row: Dictionary in rows:
			var slot := str(row.get("slot", "")).to_lower()
			# Strict six-slot mapping based on armor_slot contract evidence.
			if slot in _SLOT_TYPES:
				_equipment_by_slot[slot] = row
		print("[HeroScene] Equipment loaded for hero=%d count=%d" % [hero_id, _equipment_by_slot.size()])
	else:
		print("[HeroScene] Equipment load failed for hero=%d error=%s" % [hero_id, str(result.get("error", ""))])
	_update_equipment_slot_ui()


func _update_equipment_slot_ui() -> void:
	var equipped_names: Array[String] = []
	for equip_slot_key in _SLOT_TYPES:
		var b: Button = _slot_buttons[equip_slot_key]
		if _equipment_by_slot.has(equip_slot_key):
			var eq: Dictionary = _equipment_by_slot[equip_slot_key]
			var item_id := int(eq.get("item_id", 0))
			b.text = "%s\nitem #%d" % [equip_slot_key, item_id]
			b.add_theme_color_override("font_color", Palette.TEXT_SUCCESS)
			equipped_names.append(equip_slot_key)
		else:
			b.text = "%s\n(empty)" % equip_slot_key
			b.add_theme_color_override("font_color", Palette.TEXT_MUTED)
	print("[HeroScene] Equipment slot state updated")
	_equip_summary_label.text = "Equipment: %s" % (", ".join(equipped_names) if not equipped_names.is_empty() else "none")


func _on_slot_pressed(slot_name: String) -> void:
	# Contract note: write-slot enum is legacy-mixed in equipment schemas.
	# We keep strict six-slot authoritative display from runtime armor_slot evidence.
	print("[HeroScene] Slot pressed: %s" % slot_name)


func _on_hero_strip_clicked(hero_id: int) -> void:
	await _set_current_hero(hero_id)


func _on_delete_hero_pressed() -> void:
	if _current_hero.is_empty():
		return
	print("[HeroScene] Delete requested hero_id=%d" % int(_current_hero.get("id", 0)))
	_confirm_delete_dialog.dialog_text = "Delete hero '%s'?" % str(_current_hero.get("name", "this hero"))
	_confirm_delete_dialog.popup_centered()


func _on_delete_confirmed() -> void:
	if _current_hero.is_empty():
		return
	var hero_id := int(_current_hero.get("id", 0))
	print("[HeroScene] Delete confirmed hero_id=%d" % hero_id)
	var result := await NetworkManager.delete_json(ApiRoutes.HEROES_BY_ID % hero_id)
	if result.get("ok", false):
		HeroManager.load_heroes()
		await _refresh_user_and_money()
	else:
		print("[HeroScene] Delete failed: %s" % str(result.get("error", "")))


func _on_sell_hero_pressed() -> void:
	if _current_hero.is_empty():
		return
	print("[HeroScene] Sell flow opened hero_id=%d" % int(_current_hero.get("id", 0)))
	if bool(_current_hero.get("is_on_auction", false)):
		print("[HeroScene] Hero already on auction")
		return
	_sell_dialog.call("open_for_hero", int(_current_hero.get("id", 0)), str(_current_hero.get("name", "Hero")))


func _on_sell_listed_success() -> void:
	HeroManager.load_heroes()
	if not _current_hero.is_empty():
		await _set_current_hero(int(_current_hero.get("id", 0)))


func _on_deleted_heroes_pressed() -> void:
	print("[HeroScene] Deleted heroes opened")
	UIManager.navigate_to("DeletedHeroes")


func _on_back_pressed() -> void:
	UIManager.navigate_back("PlayerHub")


func _switch_chat_channel(channel: String) -> void:
	_current_chat_channel = channel
	_chat_messages.clear()
	_general_tab_btn.set_pressed_no_signal(channel == "general")
	_trade_tab_btn.set_pressed_no_signal(channel == "trade")
	_private_tab_btn.set_pressed_no_signal(channel == "private")

	if channel == "private":
		_chat_messages.append_text("[color=#555555]Select a player to start private chat.[/color]\n")
		_chat_input.editable = false
		_send_btn.disabled = true
		ChatManager.disconnect_current()
		print("[HeroScene] Chat tab loaded: private (no target)")
		return

	_chat_input.editable = true
	_send_btn.disabled = false
	var history: Array = await ChatManager.load_history(channel)
	for msg: Dictionary in history:
		_append_chat_message(msg)
	ChatManager.connect_channel(channel)
	print("[HeroScene] Chat tab loaded: %s" % channel)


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
	print("[HeroScene] Settings (no UIManager scene yet)")


func _on_auction_pressed() -> void:
	UIManager.navigate_to("Auction")


func _on_generate_pressed() -> void:
	UIManager.navigate_to("Generate")


func _on_arena_pressed() -> void:
	UIManager.navigate_to("Arena")


func _on_hero_nav_pressed() -> void:
	print("[HeroScene] Navigation: Hero (current)")


func _on_warehouse_pressed() -> void:
	UIManager.navigate_to("Warehouse")


func _on_logout_pressed() -> void:
	ChatManager.disconnect_current()
	EventBus.logout_requested.emit()


func _on_exit_pressed() -> void:
	UIManager.navigate_back("PlayerHub")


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
