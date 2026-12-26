extends Control

const Stats := preload("res://scripts/ui/components/StatPresentation.gd")

var _deleting_hero := false
var _hero_action_status: Label

const Hero3DScene := preload("res://scenes/presentation/Hero3D.tscn")
const HeroDockScript := preload("res://scripts/ui/components/HeroDock.gd")
const HeroInfoPanelScript := preload("res://scripts/ui/components/HeroInfoPanel.gd")
const _HERO_SLOT_MIN := 5
const _SLOT_TYPES := ["helmet", "shoulders", "chest", "gloves", "legs", "boots"]
const Experience := preload("res://scripts/ui/experience/ExperienceStyle.gd")
const ExperienceWords := preload("res://scripts/ui/experience/ExperienceText.gd")
const Comparison := preload("res://scripts/ui/experience/HeroComparison.gd")
const Lesson := preload("res://scripts/ui/components/HeroLesson.gd")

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
@onready var _hero_coherence_label: Label = %HeroCoherenceLabel
@onready var _hero_stability_label: Label = %HeroStabilityLabel
@onready var _hero_record_label: Label = %HeroRecordLabel
@onready var _combat_stats_title: Label = %CombatStatsTitle
@onready var _combat_stats_label: Label = %CombatStatsLabel
@onready var _equipment_title: Label = %EquipmentTitle
@onready var _hero_equipment_summary_label: Label = %HeroEquipmentSummaryLabel
@onready var _hero_equipment_slots_label: Label = %HeroEquipmentSlotsLabel
@onready var _auction_title: Label = %AuctionTitle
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

# Bottom strip + dialogs
@onready var _hero_strip_row: HBoxContainer = %HeroStripRow
@onready var _empty_strip_label: Label = %EmptyStripLabel
@onready var _sell_dialog: Control = %SellDialog
@onready var _confirm_delete_dialog: ConfirmationDialog = %ConfirmDeleteDialog

var _hero_model_instance: Node3D = null
var _current_hero: Dictionary = {}
var _equipment_by_slot: Dictionary = {}
var _slot_buttons: Dictionary = {}
var _selected_slot_name: String = ""
var _hero_info_panel: HeroInfoPanel = null
var _hero_request_revision := 0
var _hero_loading := true
var _hero_data_ready := false
var _equipment_loaded := false
var _lesson: Lesson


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
	Experience.install(self, "heroes")
	_setup_experience_actions()
	_setup_canonical_hero_info_panel()
	_setup_preview()
	_connect_data_signals()
	_set_hero_loading(true)
	await _load_data()


func _setup_experience_actions() -> void:
	var row: Container = $MainLayout/ActionsBar/ActionsRow
	_delete_hero_btn.text = ExperienceWords.text("delete_hero")
	_sell_hero_btn.text = ExperienceWords.text("sell_hero")
	_deleted_heroes_btn.text = ExperienceWords.text("deleted_heroes")
	var compare := Experience.button(ExperienceWords.text("compare"), _open_comparison)
	compare.name = "CompareHeroesButton"
	compare.add_theme_font_size_override("font_size", 14)
	row.add_child(compare)
	row.move_child(compare, 3)
	var medical := Experience.button(ExperienceWords.text("medical"), func() -> void: UIManager.navigate_to("Medical"))
	medical.name = "MedicalCenterButton"
	medical.add_theme_font_size_override("font_size", 14)
	row.add_child(medical)
	row.move_child(medical, 4)
	_lesson = Lesson.new()
	row.add_child(_lesson)
	row.move_child(_lesson, 5)
	for control: Node in row.get_children():
		if control is Button:
			control.add_theme_font_size_override("font_size", 14)
			control.custom_minimum_size.y = 44
			control.clip_text = false
	_delete_hero_btn.theme_type_variation = "NeonDangerButton"
	_sell_hero_btn.theme_type_variation = "NeonPrimaryButton"
	$MainLayout/BottomStrip/BottomMargin/BottomVBox/StripTitle.text = ExperienceWords.text("roster")
	$MainLayout/ContentArea/LeftPanel.custom_minimum_size.x = 255
	var slots: Control = $MainLayout/ContentArea/CenterPanel/CenterOverlay/SlotsLayer
	slots.resized.connect(_layout_equipment_slots)
	_layout_equipment_slots.call_deferred()


func _layout_equipment_slots() -> void:
	var layer: Control = $MainLayout/ContentArea/CenterPanel/CenterOverlay/SlotsLayer
	var width := minf(160.0, maxf(96.0, (layer.size.x - 30.0) / 2.0))
	var slot_order := ["helmet", "chest", "legs", "shoulders", "gloves", "boots"]
	for index: int in slot_order.size():
		var button: Button = _slot_buttons[slot_order[index]]
		button.theme_type_variation = "CompactButton"
		button.add_theme_font_size_override("font_size", 13)
		button.clip_text = true
		button.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
		button.custom_minimum_size = Vector2(width, 52)
		button.size = Vector2(width, 52)
		var x := 10.0 if index < 3 else layer.size.x - width - 10.0
		var y := 10.0 + maxf(0.0, layer.size.y - button.size.y - 20.0) * float(index % 3) / 2.0
		button.position = Vector2(maxf(0.0, x), y)


func _open_comparison() -> void:
	var dialog := Comparison.new()
	add_child(dialog)
	dialog.configure(HeroManager.get_heroes())
	dialog.popup_centered()
	dialog.close_requested.connect(dialog.queue_free)
	dialog.confirmed.connect(dialog.queue_free)


func _apply_theme() -> void:
	theme = ThemeController.grid_theme

	_hero_info_title.add_theme_color_override("font_color", Palette.CYAN)
	_combat_stats_title.add_theme_color_override("font_color", Palette.CYAN)
	_equipment_title.add_theme_color_override("font_color", Palette.CYAN)
	_auction_title.add_theme_color_override("font_color", Palette.CYAN)
	_stats_title.add_theme_color_override("font_color", Palette.CYAN)
	_money_label.add_theme_color_override("font_color", Palette.GOLD)
	_money_label.add_theme_font_size_override("font_size", 14)

	for title_label: Label in [_hero_info_title, _combat_stats_title, _equipment_title, _auction_title]:
		title_label.add_theme_font_size_override("font_size", 11)
	for info_label: Label in [
		_hero_name_label, _hero_role_label, _hero_condition_label, _hero_hp_label,
		_hero_gen_label, _hero_coherence_label, _hero_stability_label,
		_hero_record_label, _combat_stats_label, _hero_equipment_summary_label,
		_hero_equipment_slots_label, _hero_auction_label, _hero_availability_label,
	]:
		info_label.add_theme_font_size_override("font_size", 12)
		info_label.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)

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
	_render_right_context_empty()


func _setup_preview() -> void:
	_set_preview_camera_current(true)
	_preview_camera.fov = 30.0
	_preview_camera.look_at_from_position(Vector3(0.0, 1.4, 4.0), Vector3(0.0, 1.1, 0.0), Vector3.UP)


func _setup_canonical_hero_info_panel() -> void:
	var left_box: VBoxContainer = $MainLayout/ContentArea/LeftPanel/LeftMargin/LeftVBox as VBoxContainer
	if left_box == null:
		return
	for child in left_box.get_children():
		child.visible = false
	_hero_info_panel = HeroInfoPanelScript.new() as HeroInfoPanel
	_hero_info_panel.name = "CanonicalHeroInfoPanel"
	_hero_info_panel.source_scene = "HeroScene"
	_hero_info_panel.size_flags_vertical = Control.SIZE_EXPAND_FILL
	left_box.add_child(_hero_info_panel)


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
	_hero_action_status = Label.new()
	_hero_action_status.name = "HeroActionStatus"
	_hero_action_status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	$MainLayout.add_child(_hero_action_status)
	_delete_hero_btn.pressed.connect(_on_delete_hero_pressed)
	_sell_hero_btn.pressed.connect(_on_sell_hero_pressed)
	_deleted_heroes_btn.pressed.connect(_on_deleted_heroes_pressed)
	_back_btn.pressed.connect(_on_back_pressed)


func _connect_data_signals() -> void:
	HeroManager.heroes_loaded.connect(_on_heroes_loaded)
	HeroManager.hero_load_failed.connect(_on_hero_load_failed)
	_sell_dialog.connect("listed_success", _on_sell_listed_success)


func _load_data() -> void:
	var cached := HeroManager.get_heroes()
	if not cached.is_empty():
		_on_heroes_loaded(cached)
	await _refresh_user_and_money()
	HeroManager.load_heroes()


func _set_hero_loading(loading: bool) -> void:
	_hero_loading = loading
	if loading:
		_hero_data_ready = false
	_delete_hero_btn.disabled = loading or _current_hero.is_empty() or _deleting_hero
	_sell_hero_btn.disabled = loading or _current_hero.is_empty() or not _equipment_loaded
	for button: Button in _slot_buttons.values():
		button.disabled = loading or _current_hero.is_empty()
	if _hero_action_status != null:
		_hero_action_status.text = ExperienceWords.text("loading") if loading else ""
		_hero_action_status.add_theme_color_override("font_color", Palette.CYAN if loading else Palette.TEXT_SECONDARY)


func _refresh_user_and_money() -> void:
	var request_user := AppState.user_id()
	var request_token := AppState.session_epoch()
	var me: Dictionary = await NetworkManager.get_json(ApiRoutes.AUTH_ME)
	if not is_inside_tree() or request_user != AppState.user_id() or request_token != AppState.session_epoch():
		return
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
	_set_hero_loading(false)
	_hero_action_status.text = ExperienceWords.text("network_error")


func _build_hero_strip(heroes: Array) -> void:
	HeroDockScript.render_into(
		_hero_strip_row,
		heroes,
		AppState.active_hero_id(),
		"HeroScene",
		Callable(self, "_on_hero_strip_clicked"),
		_HERO_SLOT_MIN,
		true,
		"No heroes detected."
	)
	return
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
		var hero_id := _safe_int_value(hero.get("id", 0), 0)
		var hero_display_name: String = str(hero.get("name", "Hero"))
		btn.text = hero_display_name
		btn.custom_minimum_size = Vector2(110, 52)
		btn.theme_type_variation = "CompactButton"
		btn.add_theme_font_size_override("font_size", 13)
		btn.pressed.connect(_on_hero_strip_clicked.bind(hero_id))
		_hero_strip_row.add_child(btn)

	var empty_count := maxi(0, _HERO_SLOT_MIN - heroes.size())
	for i in empty_count:
		var empty_btn := Button.new()
		empty_btn.text = "—"
		empty_btn.custom_minimum_size = Vector2(110, 52)
		empty_btn.theme_type_variation = "CompactButton"
		empty_btn.disabled = true
		_hero_strip_row.add_child(empty_btn)


func _select_active_hero(heroes: Array) -> void:
	if heroes.is_empty():
		_current_hero = {}
		_apply_empty_hero_state()
		_set_hero_loading(false)
		return

	var target_id := AppState.active_hero_id()
	var chosen: Dictionary = {}
	for hero: Dictionary in heroes:
		if _safe_int_value(hero.get("id", 0), 0) == target_id:
			chosen = hero
			break
	if chosen.is_empty():
		chosen = heroes[0]

	await _set_current_hero(_safe_int_value(chosen.get("id", 0), 0))


func _set_current_hero(hero_id: int) -> void:
	if hero_id <= 0:
		return
	print("[HeroScene] hero selected: ", hero_id)
	_set_hero_loading(true)
	_lesson.clear()
	if _hero_info_panel != null:
		_hero_info_panel.clear()
	AppState.set_active_hero_id(hero_id)
	_hero_request_revision += 1
	var revision := _hero_request_revision
	var request_user := AppState.user_id()
	var request_token := AppState.session_epoch()
	var request_origin := _hero_request_origin()
	HeroDockScript.refresh_active(_hero_strip_row, hero_id)

	var hero_result: Dictionary = await _hero_detail_get(ApiRoutes.HEROES_BY_ID % hero_id)
	if not is_inside_tree() or revision != _hero_request_revision or AppState.active_hero_id() != hero_id or request_user != AppState.user_id() or request_token != AppState.session_epoch() or request_origin != _hero_request_origin():
		return
	if not hero_result.get("ok", false):
		print("[HeroScene] Failed to load hero id=%d" % hero_id)
		_current_hero.clear()
		_apply_empty_hero_state()
		_set_hero_loading(false)
		_hero_action_status.text = ExperienceWords.text("network_error")
		return
	_current_hero = hero_result
	_lesson.bind_hero(_current_hero)
	if _hero_info_panel != null:
		_hero_info_panel.render(_current_hero, {}, [], false)
	print("[HeroScene] Hero loaded id=%d name=%s" % [hero_id, str(_current_hero.get("name", ""))])

	_selected_slot_name = ""
	await _load_equipment(hero_id)
	if not is_inside_tree() or revision != _hero_request_revision or AppState.active_hero_id() != hero_id or request_user != AppState.user_id() or request_token != AppState.session_epoch() or request_origin != _hero_request_origin():
		return
	print("[HeroScene] Render selected hero id=%d name=%s" % [
		hero_id,
		_safe_string_value(_current_hero.get("name", ""), ""),
	])
	_update_hero_panels()
	_load_hero_model()
	_set_hero_loading(false)
	_hero_data_ready = _equipment_loaded and not _current_hero.is_empty()
	if not _equipment_loaded:
		_hero_action_status.text = ExperienceWords.text("network_error")
	if not _current_hero.is_empty():
		EventBus.hero_selected.emit(_current_hero)


func _apply_empty_hero_state() -> void:
	_lesson.clear()
	_selected_slot_name = ""
	_equipment_by_slot.clear()
	_render_left_hero_info({})
	_render_right_context_empty()
	for equip_slot_key in _SLOT_TYPES:
		var b: Button = _slot_buttons[equip_slot_key]
		b.text = "%s\n—" % ExperienceWords.equipment_slot(equip_slot_key)
		b.add_theme_color_override("font_color", Palette.TEXT_MUTED)


func _update_hero_panels() -> void:
	_render_left_hero_info(_current_hero)
	_update_equipment_slot_ui()
	_render_right_context_empty()


func _render_left_hero_info(hero: Dictionary) -> void:
	if _hero_info_panel != null:
		if hero.is_empty():
			_hero_info_panel.clear()
			print("[HeroScene] Left hero info updated id=0")
		else:
			_hero_info_panel.render(hero, _equipment_by_slot, [], _equipment_loaded)
			print("[HeroScene] Left hero info updated id=%d" % _safe_int_value(hero.get("id", hero.get("hero_id", 0)), 0))
		return
	if hero.is_empty():
		_hero_name_label.text = "Name: --"
		_hero_role_label.text = "Role: --"
		_hero_condition_label.text = "Condition: --"
		_hero_hp_label.text = "HP: --"
		_hero_gen_label.text = "Generation: --"
		_hero_coherence_label.text = "Coherence: --"
		_hero_stability_label.text = "Stability: --"
		_hero_record_label.text = "W / L: -- / --"
		_combat_stats_label.text = "No stats available."
		_hero_equipment_summary_label.text = "Summary: none"
		_hero_equipment_slots_label.text = _render_equipment_slots_text()
		_hero_auction_label.text = "On auction: --"
		_hero_availability_label.text = "Available: --"
		print("[HeroScene] Left hero info updated id=0")
		return

	var hero_id: int = _safe_int_value(hero.get("id", hero.get("hero_id", 0)), 0)
	_hero_name_label.text = "Name: %s" % _display_text(_first_existing_value(hero, ["name", "display_name"]), "--")
	_hero_role_label.text = "Role: %s" % Stats.role(_first_existing_value(hero, ["primary_role", "role"]))
	_hero_condition_label.text = "Condition: %s" % Stats.condition(_first_existing_value(hero, ["condition", "status"]))
	_hero_hp_label.text = _hero_hp_text(hero)
	_hero_gen_label.text = "Generation: %s" % _display_text(_first_existing_value(hero, ["hero_generation_level", "generation_level"]), "--")
	_hero_coherence_label.text = "Coherence: %s" % _display_text(_first_existing_value(hero, ["hero_coherence", "coherence"]), "--")
	_hero_stability_label.text = "Stability: %s" % _display_text(_first_existing_value(hero, ["stability", "hero_stability"]), "--")
	_hero_record_label.text = "W / L: %d / %d" % [
		_safe_int_value(_first_existing_value(hero, ["arena_wins", "wins", "total_wins"]), 0),
		_safe_int_value(_first_existing_value(hero, ["arena_losses", "losses", "total_losses", "total_deaths"]), 0),
	]
	_combat_stats_label.text = _render_combat_stats(hero)
	_hero_equipment_summary_label.text = "Summary: %s" % _render_equipment_summary()
	_hero_equipment_slots_label.text = _render_equipment_slots_text()
	_hero_auction_label.text = "On auction: %s" % _bool_text(_first_existing_value(hero, ["is_on_auction", "on_auction"]), false)
	_hero_availability_label.text = "Available: %s" % _bool_text(_first_existing_value(hero, ["available_for_gameplay", "available"]), false)
	print("[HeroScene] Left hero info updated id=%d" % hero_id)


func _load_hero_model() -> void:
	if not is_instance_valid(_hero_model_instance):
		_hero_model_instance = Hero3DScene.instantiate() as Node3D
		if _hero_model_instance == null:
			push_warning("[HeroScene] Hero3D prefab failed to instantiate.")
			return
		_hero_model_instance.set("install_action_animation_library", false)
		_model_root.add_child(_hero_model_instance)
	if _hero_model_instance.has_method("configure_from_hero"):
		_hero_model_instance.call("configure_from_hero", _current_hero)
	if _hero_model_instance.has_method("set_preview_pose"):
		_hero_model_instance.call("set_preview_pose")
	print("[HeroScene] 3D preview updated")


func _load_equipment(hero_id: int) -> void:
	_equipment_by_slot.clear()
	_equipment_loaded = false
	var request_user := AppState.user_id()
	var request_token := AppState.session_epoch()
	var revision := _hero_request_revision
	var request_origin := _hero_request_origin()
	var result: Dictionary = await _hero_detail_get(ApiRoutes.EQUIPMENT_HERO % hero_id)
	if not is_inside_tree() or revision != _hero_request_revision or AppState.active_hero_id() != hero_id or request_user != AppState.user_id() or request_token != AppState.session_epoch() or request_origin != _hero_request_origin():
		return
	if result.get("ok", false):
		_equipment_loaded = true
		var rows: Array = result.get("items", [])
		for row: Dictionary in rows:
			var slot := str(row.get("slot", "")).to_lower()
			# Display aliases do not change the authoritative item slot.
			slot = {"spacesuit": "chest", "gadget": "gloves", "implant": "legs"}.get(slot, slot)
			if slot in _SLOT_TYPES or slot in ["artifact", "utility_belt", "shield"]:
				_equipment_by_slot[slot] = row
		print("[HeroScene] Equipment loaded for hero=%d count=%d" % [hero_id, _equipment_by_slot.size()])
	else:
		print("[HeroScene] Equipment load failed for hero=%d error=%s" % [hero_id, str(result.get("error", ""))])
	_update_equipment_slot_ui()


func _hero_request_origin() -> String:
	return ServerConfig.base_url()


func _hero_detail_get(endpoint: String) -> Dictionary:
	return await NetworkManager.get_json(endpoint)


func _update_equipment_slot_ui() -> void:
	for equip_slot_key in _SLOT_TYPES:
		var b: Button = _slot_buttons[equip_slot_key]
		if _equipment_by_slot.has(equip_slot_key):
			var eq: Dictionary = _as_dictionary(_equipment_by_slot.get(equip_slot_key, {}))
			b.text = "%s\n%s" % [ExperienceWords.equipment_slot(equip_slot_key), _equipment_display_name(eq)]
		else:
			b.text = "%s\n(%s)" % [ExperienceWords.equipment_slot(equip_slot_key), ExperienceWords.text("empty")]
		b.tooltip_text = b.text
		if equip_slot_key == _selected_slot_name:
			b.add_theme_color_override("font_color", Palette.GOLD)
		elif _equipment_by_slot.has(equip_slot_key):
			b.add_theme_color_override("font_color", Palette.TEXT_SUCCESS)
		else:
			b.add_theme_color_override("font_color", Palette.TEXT_MUTED)
	print("[HeroScene] Equipment slot state updated")
	if _hero_info_panel != null and not _current_hero.is_empty():
		_hero_info_panel.render(_current_hero, _equipment_by_slot, [], _equipment_loaded)
		return
	_hero_equipment_summary_label.text = "Summary: %s" % _render_equipment_summary()
	_hero_equipment_slots_label.text = _render_equipment_slots_text()


func _on_slot_pressed(slot_name: String) -> void:
	# Contract note: write-slot enum is legacy-mixed in equipment schemas.
	# We keep strict six-slot authoritative display from runtime armor_slot evidence.
	_selected_slot_name = slot_name
	_update_equipment_slot_ui()
	_render_right_context_empty()
	print("[HeroScene] Slot pressed: %s" % slot_name)


func _render_right_context_empty() -> void:
	var stats_panel: PanelContainer = $MainLayout/ContentArea/RightArea/StatsPanel as PanelContainer
	if stats_panel != null:
		stats_panel.visible = false
	$MainLayout/ContentArea/RightArea.hide()
	_stats_title.text = ""
	_detail_name_label.text = ""
	_wins_loss_label.text = ""
	_detail_gen_label.text = ""
	_stats_summary_label.text = ""
	_equip_summary_label.text = ""
	print("[HeroScene] Right panel mode=chat")


func _render_combat_stats(hero: Dictionary) -> String:
	return HeroInfoPanelScript.combat_stats_text(hero)


func _render_equipment_summary() -> String:
	var equipped: Array[String] = []
	for slot_name: String in _SLOT_TYPES:
		if _equipment_by_slot.has(slot_name):
			equipped.append("%s: %s" % [slot_name, _equipment_display_name(_as_dictionary(_equipment_by_slot.get(slot_name, {})))])
	return ", ".join(equipped) if not equipped.is_empty() else "none"


func _render_equipment_slots_text() -> String:
	var lines: Array[String] = []
	for slot_name: String in _SLOT_TYPES:
		if _equipment_by_slot.has(slot_name):
			lines.append("%s: %s" % [slot_name, _equipment_display_name(_as_dictionary(_equipment_by_slot.get(slot_name, {})))])
		else:
			lines.append("%s: (empty)" % slot_name)
	return "\n".join(lines)


func _equipment_display_name(equipment: Dictionary) -> String:
	if equipment.is_empty():
		return "(empty)"
	for key: String in ["item_name", "display_name", "name", "template_name", "title"]:
		var value: Variant = equipment.get(key)
		if value != null and str(value).strip_edges() != "":
			return str(value)
	var item: Dictionary = _as_dictionary(equipment.get("item", {}))
	for key: String in ["display_name", "name", "template_name", "title"]:
		var nested_value: Variant = item.get(key)
		if nested_value != null and str(nested_value).strip_edges() != "":
			return str(nested_value)
	var item_id: int = _safe_int_value(_first_existing_value(equipment, ["item_id", "id"]), 0)
	return "item #%d" % item_id if item_id > 0 else "(equipped)"


func _hero_hp_text(hero: Dictionary) -> String:
	return Stats.hp_text(hero)


func _first_existing_value(source: Dictionary, keys: Array) -> Variant:
	for key: Variant in keys:
		if source.has(key):
			var value: Variant = source.get(key)
			if value != null:
				return value
	return null


func _safe_int_value(value: Variant, fallback: int = 0) -> int:
	if value == null:
		return fallback
	if value is int:
		return int(value)
	if value is float:
		return int(value)
	if value is String:
		var text: String = (value as String).strip_edges()
		if text.is_valid_int():
			return text.to_int()
		if text.is_valid_float():
			return int(text.to_float())
	return fallback


func _safe_string_value(value: Variant, fallback: String = "") -> String:
	if value == null:
		return fallback
	if value is Dictionary or value is Array:
		return fallback
	var text: String = str(value).strip_edges()
	return text if text != "" else fallback


func _display_text(value: Variant, fallback: String = "--") -> String:
	return _safe_string_value(value, fallback)


func _bool_text(value: Variant, fallback: bool = false) -> String:
	var resolved: bool = fallback
	if value is bool:
		resolved = value
	elif value is int:
		resolved = int(value) != 0
	elif value is float:
		resolved = float(value) != 0.0
	elif value is String:
		var text: String = (value as String).strip_edges().to_lower()
		if text in ["true", "yes", "1", "available"]:
			resolved = true
		elif text in ["false", "no", "0", "unavailable"]:
			resolved = false
	return "Yes" if resolved else "No"


func _as_dictionary(value: Variant) -> Dictionary:
	if value is Dictionary:
		return value
	return {}


func _on_hero_strip_clicked(hero_id: int) -> void:
	await _set_current_hero(hero_id)


func _on_delete_hero_pressed() -> void:
	if _current_hero.is_empty():
		return
	print("[HeroScene] Delete requested hero_id=%d" % _safe_int_value(_current_hero.get("id", 0), 0))
	_confirm_delete_dialog.dialog_text = "Delete hero '%s'?" % str(_current_hero.get("name", "this hero"))
	_confirm_delete_dialog.popup_centered()


func _on_delete_confirmed() -> void:
	if _deleting_hero or _current_hero.is_empty():
		return
	var hero_id := _safe_int_value(_current_hero.get("id", 0), 0)
	print("[HeroScene] Delete confirmed hero_id=%d" % hero_id)
	var epoch: int = AppState.session_epoch()
	_hero_request_revision += 1
	_deleting_hero = true
	_delete_hero_btn.disabled = true
	_hero_action_status.text = preload("res://scripts/arena/ArenaText.gd").text("hero_deleting")
	var endpoint := ApiRoutes.HEROES_BY_ID % hero_id
	var owner_epoch := int(_current_hero.get("owner_epoch", 0))
	if owner_epoch > 1:
		endpoint += "?expected_owner_epoch=%d" % owner_epoch
	var intent := preload("res://scripts/generation/GenerationOperation.gd").new_operation_id()
	var result := await NetworkManager.delete_json(endpoint, PackedStringArray(["Idempotency-Key: " + intent]))
	if not is_inside_tree() or epoch != AppState.session_epoch():
		return
	# A lost reply may follow a committed deletion. Reconcile membership before
	# showing a retry; do not issue a second mutation automatically.
	if not result.get("ok", false) and (int(result.get("_status_code", 0)) == 0 or int(result.get("_status_code", 0)) >= 500 or bool(result.get("_auth_recovered", false))):
		var deleted: Dictionary = await NetworkManager.get_json(ApiRoutes.HERO_DELETED + "?limit=100&offset=0")
		if deleted.get("ok", false):
			for row: Dictionary in deleted.get("items", []):
				if int(row.get("id", 0)) == hero_id:
					result = {"ok": true}
					break

	if not is_inside_tree() or epoch != AppState.session_epoch():
		return
	_deleting_hero = false
	_delete_hero_btn.disabled = false
	if result.get("ok", false):
		_hero_request_revision += 1
		_current_hero = {}
		_apply_empty_hero_state()
		HeroManager.apply_deleted_hero(hero_id)
		_hero_action_status.text = preload("res://scripts/arena/ArenaText.gd").text("hero_deleted")
	else:
		_hero_action_status.text = str(result.get("error", "Delete failed"))


func _on_sell_hero_pressed() -> void:
	if not _equipment_by_slot.is_empty():
		_sell_dialog.call("open_for_hero_details", _current_hero)
		_sell_dialog.get("_status").text = ExperienceWords.text("market_unequip_first")
		_sell_dialog.get("_list_btn").disabled = true
		return
	if _current_hero.is_empty():
		return
	var hero_id: int = _safe_int_value(_current_hero.get("id", 0), 0)
	print("[HeroScene] Sell flow opened hero_id=%d" % hero_id)
	if bool(_current_hero.get("is_on_auction", false)):
		_hero_action_status.text = preload("res://scripts/arena/ArenaText.gd").text("hero_already_listed")
		return
	if _sell_dialog.has_method("open_for_hero_details"):
		_sell_dialog.call("open_for_hero_details", _current_hero)
	else:
		_sell_dialog.call("open_for_hero", hero_id, str(_current_hero.get("name", "Hero")))


func _on_sell_listed_success() -> void:
	_lesson.clear()
	if _hero_info_panel != null:
		_hero_info_panel.clear()
	var lot: Dictionary = _sell_dialog.get("_last_listing")
	_hero_action_status.text = preload("res://scripts/arena/ArenaText.gd").text("hero_lot_created", {"id": str(lot.get("id", ""))})
	await _refresh_user_and_money()
	HeroManager.load_heroes()
	if not _current_hero.is_empty():
		await _set_current_hero(_safe_int_value(_current_hero.get("id", 0), 0))


func _on_deleted_heroes_pressed() -> void:
	print("[HeroScene] Deleted heroes opened")
	UIManager.navigate_to("DeletedHeroes")


func _on_back_pressed() -> void:
	UIManager.navigate_back("PlayerHub")


func _on_settings_pressed() -> void:
	print("[HeroScene] Navigation: Settings")
	UIManager.navigate_to("Settings")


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
	if HeroManager.heroes_loaded.is_connected(_on_heroes_loaded):
		HeroManager.heroes_loaded.disconnect(_on_heroes_loaded)
	if HeroManager.hero_load_failed.is_connected(_on_hero_load_failed):
		HeroManager.hero_load_failed.disconnect(_on_hero_load_failed)


func _set_preview_camera_current(enabled: bool) -> void:
	if _preview_camera != null and is_instance_valid(_preview_camera):
		_preview_camera.current = enabled
