extends Control
const Experience := preload("res://scripts/ui/experience/ExperienceStyle.gd")
const ExperienceWords := preload("res://scripts/ui/experience/ExperienceText.gd")
const OperationalWords := preload("res://scripts/ui/experience/OperationalText.gd")

const Hero3DScene := preload("res://scenes/presentation/Hero3D.tscn")
const HeroDockScript := preload("res://scripts/ui/components/HeroDock.gd")
const HeroInfoPanelScript := preload("res://scripts/ui/components/HeroInfoPanel.gd")
const ItemIconResolverScript := preload("res://scripts/warehouse/ItemIconResolver.gd")
const WarehouseSlotScript := preload("res://scripts/warehouse/WarehouseSlot.gd")
const EquipmentSlotScript := preload("res://scripts/warehouse/EquipmentSlot.gd")

const MarketOperation := preload("res://scripts/auction/MarketOperation.gd")
const MarketListingScene := preload("res://scenes/hero/HeroSellDialog.tscn")
const EquipmentPresentation := preload("res://scripts/warehouse/EquipmentPresentation.gd")

const GRID_SLOT_COUNT := 100
# The server keeps a cell as x 0-4 and y 0-19: cell number = 5 * y + x.
# Screen columns are presentation only and never take part in an address.
const ADDRESS_COLUMNS := 5
const SCREEN_COLUMNS := 20
const NARROW_SCREEN_COLUMNS := 10 # Only when 20 cells of the minimum size do not fit.
const MIN_CELL_SIZE := WarehouseSlotScript.MIN_SIZE
const CELL_GAP := 4
const NARROW_CELL_GAP := 2
const HERO_SLOT_MIN := 5
const EQUIPMENT_SLOTS := [
	{"key": "helmet", "label": "Helmet"},
	{"key": "spacesuit", "label": "Chest / Spacesuit"},
	{"key": "gadget", "label": "Gloves / Gadget"},
	{"key": "implant", "label": "Pants / Implant"},
	{"key": "boots", "label": "Boots"},
	{"key": "utility_belt", "label": "Belt"},
	{"key": "artifact", "label": "Amulet / Artifact"},
	{"key": "shield", "label": "Shield"},
]

var _recipe_registration: Dictionary = {}
var _registration_loaded := false
var _registration_pending := false
var _modal_register_button: Button
var _modal_outcome: Label
var _following_craft_id: int = 0
var _following_craft_loading := false
var _following_craft_errors: int = 0
var _follow_timer: Timer
var _hero_preview_signature: String = ""

var _icon_resolver: ItemIconResolverScript = ItemIconResolverScript.new()
var _heroes: Array[Dictionary] = []
var _selected_hero_id: int = 0
var _selected_hero: Dictionary = {}
var _inventory_slots: Array[Dictionary] = []
var _selected_storage_slot_index := -1
var _equipment_by_slot: Dictionary = {}
var _recipes: Array[Dictionary] = []
var _craft_queue: Array[Dictionary] = []
var _resource_entries: Array[Dictionary] = []
var _available_by_template_id: Dictionary = {}
var _available_by_resource_id: Dictionary = {}
var _available_by_resource_code: Dictionary = {}
var _current_filter: String = "all"
var _selected_recipe: Dictionary = {}
var _status_lines: Array[String] = [] # Retained for fixture compatibility; never rendered as a console.
var _feedback_label: Label
var _root_margin: MarginContainer
var _storage_panel: PanelContainer
var _storage_margin: MarginContainer
var _storage_scroll: ScrollContainer
var _storage_render_queued := false
var _storage_visible_capacity := 0
var _storage_occupied_count := 0
var _page_context: VBoxContainer
var _queue_section: VBoxContainer
var _queue_scroll: ScrollContainer

var _hero_strip_row: HBoxContainer
var _hero_name_label: Label
var _hero_stats_label: Label
var _hero_model_root: Node3D
var _hero_preview_camera: Camera3D
var _hero_model_instance: Node3D
var _hero_info_panel: HeroInfoPanel
var _equipment_list: Container
var _equipment_slot_nodes: Dictionary = {}

var _filter_option: OptionButton
var _grid: GridContainer
var _details_label: RichTextLabel
var _recipe_search: LineEdit
var _recipe_list: ItemList
var _recipe_detail_label: RichTextLabel
var _queue_list: VBoxContainer
var _modal_overlay: ColorRect
var _modal_title: Label
var _modal_icon_root: Control
var _modal_content: RichTextLabel
var _modal_requirements_list: VBoxContainer
var _modal_start_button: Button
var _refresh_button: Button
var _selected_storage_item: Dictionary = {}
var _equip_selected_button: Button
var _list_selected_item_button: Button
var _item_sell_dialog: Control
var _item_listing_context: Dictionary = {}
var _disenchant_button: Button
var _disenchant_dialog: ConfirmationDialog
var _pending_disenchant: Dictionary = {}
var _inventory_action_pending := false
var _view_revision := 0
var _refresh_error := false
var _resources_known := false
var _equipment_state_known := false
var _overflow_entries: Array[Dictionary] = []
var _overflow_known := false
var _selected_overflow_item: Dictionary = {}
var _overflow_box: VBoxContainer
var _overflow_list: ItemList
var _recover_overflow_button: Button
var _craft_store := MarketOperation.new("user://craft_operations.cfg")
var _pending_craft: Dictionary = {}
var _craft_busy := false
var _craft_retry_allowed := false
var _craft_storage_ok := true
var _craft_check_button: Button
var _last_craft_start: Dictionary = {}
var _last_craft_result: Dictionary = {}


func _ready() -> void:
	_build_ui()
	_follow_timer = Timer.new()
	_follow_timer.wait_time = 2.0
	_follow_timer.timeout.connect(_follow_active_craft)
	add_child(_follow_timer)
	_follow_timer.start()
	await _load_initial_state()


func _exit_tree() -> void:
	if _hero_preview_camera != null and is_instance_valid(_hero_preview_camera):
		_hero_preview_camera.current = false
	if is_instance_valid(_page_context):
		var shell: Variant = UIManager.get("application_shell")
		if is_instance_valid(shell) and shell.has_method("detach_page_context"):
			shell.detach_page_context(_page_context)
		if is_instance_valid(_page_context):
			_page_context.queue_free()


func _build_ui() -> void:
	theme = ThemeController.grid_theme
	_build_background()
	var root_margin := MarginContainer.new()
	_root_margin = root_margin
	resized.connect(_queue_storage_render)
	root_margin.name = "WarehouseMargin"
	root_margin.set_anchors_preset(Control.PRESET_FULL_RECT)
	for edge: String in ["left", "top", "right", "bottom"]:
		root_margin.add_theme_constant_override("margin_" + edge, 10)
	add_child(root_margin)
	var root := VBoxContainer.new()
	root.name = "WarehouseRoot"
	root.add_theme_constant_override("separation", 8)
	root_margin.add_child(root)
	root.add_child(_build_top_bar())
	root.add_child(_build_hero_strip_panel())
	root.add_child(_build_equipment_panel())
	var storage := _build_storage_panel()
	storage.size_flags_vertical = Control.SIZE_EXPAND_FILL
	root.add_child(storage)
	_page_context = VBoxContainer.new()
	_page_context.name = "WarehouseContext"
	_page_context.add_theme_constant_override("separation", 8)
	_page_context.add_child(_build_details_panel())
	_page_context.add_child(_build_craft_panel())
	var shell: Variant = UIManager.get("application_shell")
	if is_instance_valid(shell) and shell.has_method("attach_page_context"):
		shell.attach_page_context(_page_context)
	else:
		# Standalone development/test scenes use the same reserved context rail.
		root_margin.offset_right = -310
		_page_context.set_anchors_preset(Control.PRESET_RIGHT_WIDE)
		_page_context.offset_left = -300
		_page_context.offset_right = -10
		_page_context.offset_top = 10
		_page_context.offset_bottom = -10
		add_child(_page_context)
	_build_recipe_modal()


func _build_background() -> void:
	var bg: ColorRect = ColorRect.new()
	bg.name = "WarehouseBackground"
	bg.set_anchors_preset(Control.PRESET_FULL_RECT)
	bg.color = Color(0.012, 0.016, 0.026, 1.0)
	add_child(bg)


func _build_top_bar() -> Control:
	var row := HBoxContainer.new()
	row.name = "TopBar"
	row.custom_minimum_size.y = 36
	row.add_theme_constant_override("separation", 8)
	var title := _label(ExperienceWords.text("warehouse"), 18, Color("c2edff"))
	row.add_child(title)
	_feedback_label = _label("", 12, Color("b5d5e3"))
	_feedback_label.name = "WarehouseActionFeedback"
	_feedback_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_feedback_label.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_feedback_label.clip_text = true
	row.add_child(_feedback_label)
	_refresh_button = Experience.button(ExperienceWords.text("refresh"), _on_refresh_pressed)
	_refresh_button.name = "RefreshButton"
	_refresh_button.custom_minimum_size = Vector2(96, 34)
	row.add_child(_refresh_button)
	var back_btn := Experience.button(ExperienceWords.text("back"), _on_back_pressed)
	back_btn.name = "BackButton"
	back_btn.custom_minimum_size = Vector2(80, 34)
	row.add_child(back_btn)
	return row


func _build_hero_strip_panel() -> Control:
	var panel := _panel("HeroIconBar")
	panel.custom_minimum_size.y = 56
	_hero_strip_row = HBoxContainer.new()
	_hero_strip_row.name = "HeroStripRow"
	_hero_strip_row.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_hero_strip_row.add_theme_constant_override("separation", 6)
	panel.add_child(_hero_strip_row)
	return panel


func _build_equipment_panel() -> Control:
	var panel := _panel("HeroEquipmentPanel")
	panel.custom_minimum_size.y = 320
	var body := HBoxContainer.new()
	body.name = "HeroAndArmorSlots"
	body.add_theme_constant_override("separation", 10)
	panel.add_child(body)
	var left := VBoxContainer.new()
	left.name = "ArmorSlotsLeft"
	left.alignment = BoxContainer.ALIGNMENT_CENTER
	left.add_theme_constant_override("separation", 8)
	body.add_child(left)
	var preview := _build_hero_preview()
	body.add_child(preview)
	var right := VBoxContainer.new()
	right.name = "ArmorSlotsRight"
	right.alignment = BoxContainer.ALIGNMENT_CENTER
	right.add_theme_constant_override("separation", 8)
	body.add_child(right)
	_equipment_list = body
	for index in EQUIPMENT_SLOTS.size():
		var data: Dictionary = EQUIPMENT_SLOTS[index]
		var key := str(data.key)
		var target := EquipmentSlotScript.new()
		target.name = "EquipmentSlot_%s" % key
		target.setup(key, ExperienceWords.equipment_slot(key), {}, _icon_resolver.icon_info("items", key))
		target.drop_item.connect(_on_equipment_drop_item)
		target.unequip_requested.connect(_on_unequip_requested)
		target.selected.connect(_on_equipment_selected)
		(left if index < 4 else right).add_child(target)
		_equipment_slot_nodes[key] = target
	_hero_info_panel = HeroInfoPanelScript.new() as HeroInfoPanel
	_hero_info_panel.name = "CanonicalHeroInfoPanel"
	_hero_info_panel.source_scene = "Warehouse"
	_hero_info_panel.custom_minimum_size = Vector2(420, 294)
	_hero_info_panel.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	body.add_child(_hero_info_panel)
	_hero_name_label = _label("", 15, Color.WHITE)
	_hero_name_label.hide()
	body.add_child(_hero_name_label)
	_hero_stats_label = _label("", 12, Color.WHITE)
	_hero_stats_label.hide()
	body.add_child(_hero_stats_label)
	return panel


func _build_hero_preview() -> Control:
	var viewport_container: SubViewportContainer = SubViewportContainer.new()
	viewport_container.name = "HeroPreviewContainer"
	viewport_container.custom_minimum_size = Vector2(180.0, 294.0)
	viewport_container.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	viewport_container.size_flags_horizontal = Control.SIZE_SHRINK_CENTER
	viewport_container.mouse_filter = Control.MOUSE_FILTER_IGNORE
	viewport_container.stretch = true
	var viewport: SubViewport = SubViewport.new()
	viewport.name = "HeroPreviewViewport"
	viewport.size = Vector2i(180, 294)
	viewport.own_world_3d = true
	viewport.transparent_bg = true
	viewport.render_target_update_mode = SubViewport.UPDATE_ALWAYS
	viewport_container.add_child(viewport)

	_hero_preview_camera = Camera3D.new()
	_hero_preview_camera.name = "HeroPreviewCamera"
	_hero_preview_camera.look_at_from_position(Vector3(0.0, 0.95, 3.5), Vector3(0.0, 0.9, 0.0), Vector3.UP)
	_hero_preview_camera.fov = 31.0
	_hero_preview_camera.current = true
	viewport.add_child(_hero_preview_camera)

	var light: DirectionalLight3D = DirectionalLight3D.new()
	light.name = "HeroPreviewLight"
	light.rotation_degrees = Vector3(-45.0, -25.0, 0.0)
	light.light_energy = 1.45
	viewport.add_child(light)

	_hero_model_root = Node3D.new()
	_hero_model_root.name = "HeroModelRoot"
	viewport.add_child(_hero_model_root)
	return viewport_container


func _build_storage_panel() -> Control:
	var panel: PanelContainer = _panel("StoragePanel")
	panel.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	var margin: MarginContainer = _inner_margin()
	_storage_panel = panel
	_storage_margin = margin
	panel.add_child(margin)
	var box: VBoxContainer = VBoxContainer.new()
	box.name = "StorageBox"
	box.add_theme_constant_override("separation", 8)
	margin.add_child(box)

	var header: HBoxContainer = HBoxContainer.new()
	header.add_theme_constant_override("separation", 8)
	box.add_child(header)
	var title: Label = _label(ExperienceWords.text("storage"), 14, Color(0.66, 0.92, 1.0, 1.0))
	title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	header.add_child(title)

	_filter_option = OptionButton.new()
	_filter_option.name = "StorageFilter"
	_filter_option.custom_minimum_size = Vector2(160.0, 32.0)
	for key: String in ["all", "equipment", "resources", "recipes"]:
		_filter_option.add_item(ExperienceWords.text(key))
	_filter_option.item_selected.connect(_on_filter_selected)
	header.add_child(_filter_option)

	_overflow_box = VBoxContainer.new()
	_overflow_box.name = "WarehouseOverflow"
	_overflow_box.visible = false
	box.add_child(_overflow_box)
	_overflow_box.add_child(_label(ExperienceWords.text("overflow_title"), 13, Color(0.66, 0.92, 1.0)))
	_overflow_list = ItemList.new()
	_overflow_list.name = "OverflowItems"
	_overflow_list.custom_minimum_size.y = 72
	_overflow_list.item_selected.connect(_on_overflow_selected)
	_overflow_box.add_child(_overflow_list)
	_recover_overflow_button = Button.new()
	_recover_overflow_button.name = "RecoverOverflowButton"
	_recover_overflow_button.text = ExperienceWords.text("overflow_recover")
	_recover_overflow_button.pressed.connect(_recover_selected_overflow)
	_overflow_box.add_child(_recover_overflow_button)

	var scroll: ScrollContainer = ScrollContainer.new()
	_storage_scroll = scroll
	scroll.name = "StorageScroll"
	scroll.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_AUTO
	scroll.custom_minimum_size.y = MIN_CELL_SIZE
	scroll.resized.connect(_queue_storage_render)
	# Cells always fit the width, so there is nothing to scroll sideways. DISABLED
	# would let the present cells hold the panel open while the window gets narrower.
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_SHOW_NEVER
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	box.add_child(scroll)

	_grid = GridContainer.new()
	_grid.name = "StorageGrid"
	_grid.columns = SCREEN_COLUMNS
	_grid.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_grid.add_theme_constant_override("h_separation", CELL_GAP)
	_grid.add_theme_constant_override("v_separation", CELL_GAP)
	scroll.add_child(_grid)
	return panel


func _build_craft_panel() -> Control:
	var panel := _panel("CraftPanel")
	panel.size_flags_vertical = Control.SIZE_FILL
	var box := VBoxContainer.new()
	box.name = "CraftBox"
	box.add_theme_constant_override("separation", 6)
	panel.add_child(box)
	box.add_child(_label(ExperienceWords.text("forge"), 14, Color("9ae9ff")))
	_recipe_search = LineEdit.new()
	_recipe_search.name = "RecipeSearch"
	_recipe_search.placeholder_text = ExperienceWords.text("search_recipes")
	_recipe_search.text_changed.connect(_on_recipe_search_changed)
	box.add_child(_recipe_search)
	_recipe_list = ItemList.new()
	_recipe_list.name = "RecipeList"
	_recipe_list.allow_reselect = true # Closing the widget does not discard the selected book entry.
	_recipe_list.custom_minimum_size.y = 78
	_recipe_list.size_flags_vertical = Control.SIZE_FILL
	_recipe_list.add_theme_font_size_override("font_size", 12)
	_recipe_list.item_selected.connect(_on_recipe_selected)
	box.add_child(_recipe_list)
	_recipe_detail_label = RichTextLabel.new()
	_recipe_detail_label.name = "RecipeDetailPreview"
	_recipe_detail_label.bbcode_enabled = true
	_recipe_detail_label.custom_minimum_size.y = 42
	_recipe_detail_label.hide() # The complete recipe remains in its existing widget.
	_recipe_detail_label.add_theme_font_size_override("normal_font_size", 12)
	box.add_child(_recipe_detail_label)
	_queue_section = VBoxContainer.new()
	_queue_section.name = "ActiveCraftTasks"
	_queue_section.add_theme_constant_override("separation", 4)
	_queue_section.hide()
	box.add_child(_queue_section)
	_queue_section.add_child(_label(ExperienceWords.text("craft_queue"), 12, Color("9ae9ff")))
	_queue_scroll = ScrollContainer.new()
	_queue_scroll.name = "QueueScroll"
	_queue_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	_queue_scroll.custom_minimum_size.y = 60
	_queue_section.add_child(_queue_scroll)
	_queue_list = VBoxContainer.new()
	_queue_list.name = "QueueList"
	_queue_list.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_queue_scroll.add_child(_queue_list)
	_craft_check_button = Experience.button(ExperienceWords.text("market_reconcile"), _check_craft_status)
	_craft_check_button.name = "CheckCraftStatusButton"
	_craft_check_button.hide()
	box.add_child(_craft_check_button)
	return panel


func _build_details_panel() -> Control:
	var panel: PanelContainer = _panel("DetailsPanel")
	panel.custom_minimum_size = Vector2(0.0, 64.0)
	var margin: MarginContainer = _inner_margin()
	panel.add_child(margin)
	var row := VBoxContainer.new()
	margin.add_child(row)
	_details_label = RichTextLabel.new()
	_details_label.name = "SelectedItemDetails"
	_details_label.bbcode_enabled = true
	_details_label.fit_content = false
	_details_label.custom_minimum_size.y = 68
	_details_label.add_theme_font_size_override("normal_font_size", 12)
	_details_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	row.add_child(_details_label)
	var actions := HBoxContainer.new()
	actions.name = "ItemActions"
	actions.add_theme_constant_override("separation", 6)
	row.add_child(actions)
	_equip_selected_button = preload("res://scripts/ui/experience/EquipmentDropTarget.gd").new()
	_equip_selected_button.name = "EquipSelectedItemButton"
	_equip_selected_button.text = ExperienceWords.text("equip_drop")
	_equip_selected_button.tooltip_text = ExperienceWords.text("equip_drop_hint")
	_equip_selected_button.custom_minimum_size = Vector2(140, 32)
	_equip_selected_button.pressed.connect(_equip_selected_storage_item)
	_equip_selected_button.connect("equipment_dropped", func(data: Dictionary) -> void: _on_equipment_drop_item(_item_slot_type(_as_dictionary(data.get("item", {}))), data))
	_equip_selected_button.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_equip_selected_button.add_theme_font_size_override("font_size", 12)
	actions.add_child(_equip_selected_button)
	_disenchant_button = Experience.button(ExperienceWords.text("disenchant"), _confirm_disenchant)
	_disenchant_button.name = "DisenchantSelectedButton"
	_disenchant_button.disabled = true
	_disenchant_button.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_disenchant_button.custom_minimum_size.y = 32
	_disenchant_button.add_theme_font_size_override("font_size", 12)
	actions.add_child(_disenchant_button)
	_list_selected_item_button = Experience.button(ExperienceWords.text("market_list"), _list_selected_item)
	_list_selected_item_button.name = "ListSelectedItemButton"
	_list_selected_item_button.disabled = true
	_list_selected_item_button.custom_minimum_size.y = 32
	row.add_child(_list_selected_item_button)
	_item_sell_dialog = MarketListingScene.instantiate()
	_item_sell_dialog.name = "ItemSellDialog"
	_item_sell_dialog.connect("listed_success", _on_item_listing_resolved)
	_item_sell_dialog.connect("cancelled", _on_item_listing_closed)
	add_child(_item_sell_dialog)
	_disenchant_dialog = ConfirmationDialog.new()
	_disenchant_dialog.name = "ConfirmDisenchant"
	_disenchant_dialog.title = ExperienceWords.text("disenchant")
	_disenchant_dialog.ok_button_text = ExperienceWords.text("confirm")
	_disenchant_dialog.cancel_button_text = ExperienceWords.text("cancel")
	_disenchant_dialog.min_size = Vector2i(520, 190)
	_disenchant_dialog.confirmed.connect(_execute_disenchant)
	add_child(_disenchant_dialog)
	return panel


func _build_recipe_modal() -> void:
	_modal_overlay = ColorRect.new()
	_modal_overlay.name = "RecipeDetailModal"
	_modal_overlay.set_anchors_preset(Control.PRESET_FULL_RECT)
	_modal_overlay.color = Color(0.0, 0.0, 0.0, 0.58)
	_modal_overlay.visible = false
	_modal_overlay.mouse_filter = Control.MOUSE_FILTER_STOP
	add_child(_modal_overlay)

	var center: CenterContainer = CenterContainer.new()
	center.set_anchors_preset(Control.PRESET_FULL_RECT)
	_modal_overlay.add_child(center)

	var panel: PanelContainer = _panel("RecipeModalPanel")
	panel.custom_minimum_size = Vector2(560.0, 520.0)
	center.add_child(panel)
	var margin: MarginContainer = _inner_margin()
	panel.add_child(margin)
	var box: VBoxContainer = VBoxContainer.new()
	box.add_theme_constant_override("separation", 10)
	margin.add_child(box)

	var row: HBoxContainer = HBoxContainer.new()
	row.add_theme_constant_override("separation", 10)
	box.add_child(row)
	_modal_icon_root = Control.new()
	_modal_icon_root.custom_minimum_size = Vector2(56.0, 56.0)
	row.add_child(_modal_icon_root)
	_modal_title = _label(ExperienceWords.text("recipe"), 17, Color(0.92, 0.96, 1.0, 1.0))
	_modal_title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	row.add_child(_modal_title)

	_modal_content = RichTextLabel.new()
	_modal_content.name = "RecipeModalContent"
	_modal_content.bbcode_enabled = true
	_modal_content.custom_minimum_size = Vector2(0.0, 115.0)
	box.add_child(_modal_content)
	_modal_outcome = Label.new()
	_modal_outcome.name = "CraftOutcome"
	_modal_outcome.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	box.add_child(_modal_outcome)
	_modal_register_button = Button.new()
	_modal_register_button.name = "RegisterRecipeButton"
	_modal_register_button.text = preload("res://scripts/arena/ArenaText.gd").text("recipe_register")
	_modal_register_button.pressed.connect(_register_selected_recipe)
	box.add_child(_modal_register_button)

	box.add_child(_label(ExperienceWords.text("requirements"), 13, Color(0.66, 0.92, 1.0, 1.0)))
	var requirement_scroll: ScrollContainer = ScrollContainer.new()
	requirement_scroll.name = "RecipeRequirementScroll"
	requirement_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	requirement_scroll.custom_minimum_size = Vector2(0.0, 190.0)
	requirement_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	box.add_child(requirement_scroll)
	_modal_requirements_list = VBoxContainer.new()
	_modal_requirements_list.name = "RecipeRequirements"
	_modal_requirements_list.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_modal_requirements_list.add_theme_constant_override("separation", 6)
	requirement_scroll.add_child(_modal_requirements_list)

	var button_row: HBoxContainer = HBoxContainer.new()
	button_row.alignment = BoxContainer.ALIGNMENT_END
	button_row.add_theme_constant_override("separation", 8)
	box.add_child(button_row)
	_modal_start_button = Button.new()
	_modal_start_button.text = ExperienceWords.text("start_craft")
	_modal_start_button.custom_minimum_size = Vector2(130.0, 38.0)
	_modal_start_button.pressed.connect(_on_modal_start_craft)
	button_row.add_child(_modal_start_button)
	var close_btn: Button = Button.new()
	close_btn.text = ExperienceWords.text("close")
	close_btn.custom_minimum_size = Vector2(96.0, 38.0)
	close_btn.pressed.connect(_hide_recipe_modal)
	button_row.add_child(close_btn)


func _load_initial_state() -> void:
	_set_status(ExperienceWords.text("warehouse_loading"))
	var context := _equipment_context()
	await _load_heroes()
	if not _same_equipment_owner(context):
		return
	if _selected_hero_id <= 0 and not _heroes.is_empty():
		_selected_hero_id = int(_heroes[0].get("id", 0))
		AppState.set_active_hero_id(_selected_hero_id)
	_render_hero_strip()
	await _refresh_all()


func _load_heroes() -> void:
	var result: Dictionary = await _warehouse_get(ApiRoutes.HEROES + "?limit=100&offset=0")
	if result.get("_stale", false):
		return
	if not result.get("ok", false):
		_set_status(OperationalWords.text("Failed to load heroes: %s") % str(result.get("error", "unknown")))
		return
	_heroes.clear()
	var raw_items: Array = _as_array(result.get("items", []))
	for raw_hero in raw_items:
		if raw_hero is Dictionary:
			_heroes.append(raw_hero as Dictionary)
	var active_id: int = AppState.active_hero_id()
	var active_found: bool = false
	for hero: Dictionary in _heroes:
		if int(hero.get("id", 0)) == active_id:
			active_found = true
			break
	if active_id > 0 and active_found:
		_selected_hero_id = active_id
	elif not _heroes.is_empty():
		_selected_hero_id = int(_heroes[0].get("id", 0))
	else:
		_selected_hero_id = 0


func _refresh_all() -> void:
	_view_revision += 1
	if _hero_info_panel != null:
		_hero_info_panel.clear()
	var context := _equipment_context()
	_refresh_error = false
	_resources_known = false
	_set_status(ExperienceWords.text("warehouse_loading"))
	_equipment_state_known = false
	_overflow_known = false
	_overflow_entries.clear()
	_selected_overflow_item.clear()
	_sync_equipment_controls()
	_refresh_button.disabled = true
	if _selected_hero_id > 0:
		await _load_selected_hero()
	else:
		_selected_hero.clear()
	if not _same_equipment_context(context):
		return
	if _refresh_error:
		_finish_failed_refresh()
		return
	await _load_inventory()
	if not _same_equipment_context(context):
		return
	if _refresh_error:
		_finish_failed_refresh()
		return
	if _selected_hero_id > 0:
		await _load_equipment()
	else:
		_equipment_by_slot.clear()
	if not _same_equipment_context(context):
		return
	await _load_recipes()
	if not _same_equipment_context(context):
		return
	await _load_craft_queue()
	if not _same_equipment_context(context):
		return
	_equipment_state_known = not _refresh_error
	if not _equipment_state_known:
		_selected_hero.clear()
		_equipment_by_slot.clear()
		_inventory_slots.clear()
	_render_everything()
	_refresh_button.disabled = false
	_sync_equipment_controls()
	_set_status(("" if _resources_known else ExperienceWords.text("warehouse_resources_failed")) if _equipment_state_known else ExperienceWords.text("equipment_refresh_failed"))
	_restore_craft_pending()
	if not _pending_craft.is_empty() and not _craft_busy:
		await _check_craft_status()


func _finish_failed_refresh() -> void:
	# A failed authority read must not keep Refresh disabled while unrelated
	# recipe/queue requests each wait through another transport timeout.
	_equipment_state_known = false
	_selected_hero.clear()
	_equipment_by_slot.clear()
	_inventory_slots.clear()
	_resource_entries.clear()
	_resources_known = false
	_render_everything()
	_refresh_button.disabled = false
	_sync_equipment_controls()
	_set_status(ExperienceWords.text("equipment_refresh_failed"))

func _load_selected_hero() -> void:
	var result: Dictionary = await _warehouse_get(ApiRoutes.HEROES_BY_ID % _selected_hero_id)
	if result.get("_stale", false):
		return
	if not result.get("ok", false):
		_refresh_error = true
		_set_status(OperationalWords.text("Failed to load selected hero: %s") % str(result.get("error", "unknown")))
		_selected_hero = {}
		return
	_selected_hero = _strip_http_meta(result)
	AppState.set_active_hero_id(_selected_hero_id)


func _load_inventory() -> void:
	var context := _equipment_context()
	var result: Dictionary = await _warehouse_get(ApiRoutes.INVENTORY_GRID)
	if result.get("_stale", false):
		return
	if not result.get("ok", false):
		_refresh_error = true
		_set_status(OperationalWords.text("Failed to load inventory grid: %s") % str(result.get("error", "unknown")))
		return
	_inventory_slots.clear()
	for i: int in range(GRID_SLOT_COUNT):
		_inventory_slots.append({"slot_index": i, "item": {}})
	var raw_slots: Array = _as_array(result.get("slots", []))
	for raw_slot in raw_slots:
		if not (raw_slot is Dictionary):
			continue
		var slot: Dictionary = raw_slot as Dictionary
		var slot_index: int = int(slot.get("slot_index", -1))
		if slot_index < 0 or slot_index >= GRID_SLOT_COUNT:
			continue
		var item: Dictionary = _as_dictionary(slot.get("item", {}))
		_inventory_slots[slot_index] = {
			"slot_index": slot_index,
			"item": item,
		}
	print("[Warehouse] inventory_grid_parse slots=%d raw_slots=%d" % [_inventory_slots.size(), raw_slots.size()])
	await _load_resource_inventory()
	if not _same_equipment_context(context):
		return
	await _load_overflow_inventory()
	if not _same_equipment_context(context):
		return
	# Resource balances are metadata for crafting and are not synthetic item
	# cards.  The server's item-instance grid is the only draggable ownership
	# list; rendering balances into empty cells used to create duplicate cards.
	_rebuild_available_resource_maps()


func _load_resource_inventory() -> void:
	var result: Dictionary = await _warehouse_get(ApiRoutes.RESOURCES_MY)
	if result.get("_stale", false):
		return
	if not result.get("ok", false):
		_resources_known = false
		_resource_entries.clear()
		print("[Warehouse] resource_payload_parse failed error=%s" % str(result.get("error", "unknown")))
		return
	_resource_entries.clear()
	_resources_known = true
	var rows: Array = _as_array(result.get("items", []))
	if rows.is_empty():
		rows = _as_array(result.get("resources", []))
	if rows.is_empty():
		rows = _as_array(result.get("data", []))
	for raw_resource in rows:
		if raw_resource is Dictionary:
			var resource: Dictionary = raw_resource as Dictionary
			var quantity: int = int(resource.get("quantity", 0))
			if quantity > 0:
				_resource_entries.append(resource)
	print("[Warehouse] resource_payload_parse entries=%d source_keys=%s" % [_resource_entries.size(), str(result.keys())])


func _load_equipment() -> void:
	var result: Dictionary = await _warehouse_get(ApiRoutes.EQUIPMENT_HERO % _selected_hero_id)
	if result.get("_stale", false):
		return
	if not result.get("ok", false):
		_refresh_error = true
		_set_status(OperationalWords.text("Failed to load hero equipment: %s") % str(result.get("error", "unknown")))
		return
	_equipment_by_slot.clear()
	var rows: Array = _as_array(result.get("items", []))
	for raw_equipment in rows:
		if raw_equipment is Dictionary:
			var equipment: Dictionary = raw_equipment as Dictionary
			_equipment_by_slot[str(equipment.get("slot", ""))] = equipment


func _load_recipes() -> void:
	var result: Dictionary = await _warehouse_get(ApiRoutes.CRAFT_RECIPES)
	if result.get("_stale", false):
		return
	if not result.get("ok", false):
		_set_status(OperationalWords.text("Failed to load craft recipes: %s") % str(result.get("error", "unknown")))
		return
	_recipes.clear()
	for raw_recipe in _as_array(result.get("items", [])):
		if raw_recipe is Dictionary:
			_recipes.append(raw_recipe as Dictionary)

	_registration_loaded = false
	var learned: Dictionary = await _warehouse_get("/craft/learned")
	if learned.get("ok", false):
		_recipe_registration.clear()
		for row: Variant in learned.get("items", []):
			if row is Dictionary:
				_recipe_registration[int(row.get("recipe_id", 0))] = true
		_registration_loaded = true


func _load_craft_queue() -> void:
	_craft_queue.clear()
	var result: Dictionary = await _warehouse_get(ApiRoutes.CRAFT_QUEUE)
	if result.get("_stale", false):
		return
	if not result.get("ok", false):
		_set_status(OperationalWords.text("Failed to load craft queue: %s") % str(result.get("error", "unknown")))
		return
	_craft_queue.clear()
	for raw_entry in _as_array(result.get("items", [])):
		if raw_entry is Dictionary:
			_craft_queue.append(raw_entry as Dictionary)

	if _following_craft_id <= 0:
		for entry: Dictionary in _craft_queue:
			if str(entry.get("status", "")) in ["IN_PROGRESS", "PENDING", "COMPLETION_PENDING", "FAILED_RETRYABLE"]:
				_following_craft_id = int(entry.get("id", 0))
				break


func _render_everything() -> void:
	_render_hero_strip()
	_render_hero_panel()
	_render_equipment()
	_render_storage_grid()
	_render_overflow()
	_render_recipe_list()
	_render_craft_queue()
	_render_details()
	if _modal_overlay != null and _modal_overlay.visible and not _selected_recipe.is_empty():
		_modal_content.text = _recipe_modal_text(_selected_recipe)
		_render_modal_requirements(_selected_recipe)
		_sync_craft_controls()


func _render_hero_strip() -> void:
	if _hero_strip_row == null:
		return
	HeroDockScript.render_into(_hero_strip_row, _heroes, _selected_hero_id, "Warehouse", Callable(self, "_on_hero_strip_clicked"), HERO_SLOT_MIN, true, OperationalWords.text("No heroes available. Create or restore a hero first."))
	for child: Node in _hero_strip_row.get_children():
		if child is Button:
			child.custom_minimum_size = Vector2(0, 44)
			child.size_flags_horizontal = Control.SIZE_EXPAND_FILL
			child.add_theme_font_size_override("font_size", 12)
			child.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
			child.clip_text = true


func _highlight_hero_strip_button(active_id: int) -> void:
	if _hero_strip_row == null:
		return
	HeroDockScript.refresh_active(_hero_strip_row, active_id)
	return
	for child: Node in _hero_strip_row.get_children():
		var button: Button = child as Button
		if button == null:
			continue
		var hero_id: int = int(button.get_meta("hero_id", 0))
		if hero_id > 0 and hero_id == active_id:
			button.add_theme_color_override("font_color", Palette.GOLD)
			button.add_theme_stylebox_override("normal", ThemeController.cta_btn_sb())
			button.add_theme_stylebox_override("hover", ThemeController.cta_btn_sb())
		else:
			button.remove_theme_color_override("font_color")
			button.remove_theme_stylebox_override("normal")
			button.remove_theme_stylebox_override("hover")


func _render_hero_panel() -> void:
	if _selected_hero.is_empty():
		_set_empty_hero_state()
		return
	if _hero_info_panel != null:
		_hero_info_panel.render(_selected_hero, _equipment_by_slot)
	_hero_name_label.text = ("%s | %s | " + ExperienceWords.text("generation_short") + " %d") % [
		str(_selected_hero.get("name", "Hero")),
		_role_text(_selected_hero),
		int(_selected_hero.get("hero_generation_level", 1)),
	]
	_hero_stats_label.text = "%s\n%s" % [
		_hero_hp_text(_selected_hero),
		_hero_core_stats_text(_selected_hero),
	]
	_render_hero_model()
	print("[Warehouse] canonical hero layout applied")


func _render_hero_model() -> void:
	if _hero_model_root == null:
		return
	if not is_instance_valid(_hero_model_instance):
		_hero_model_instance = Hero3DScene.instantiate() as Node3D
		if _hero_model_instance == null:
			return
		_hero_model_instance.set("install_action_animation_library", false)
		_hero_model_root.add_child(_hero_model_instance)
	var signature: String = JSON.stringify(_selected_hero) + JSON.stringify(_equipment_by_slot)
	if signature == _hero_preview_signature:
		return
	_hero_preview_signature = signature
	if _hero_model_instance.has_method("configure_from_hero"):
		_hero_model_instance.call("configure_from_hero", _selected_hero)
	if _hero_model_instance.has_method("set_preview_pose"):
		_hero_model_instance.call("set_preview_pose")


func _render_equipment() -> void:
	for slot_data: Dictionary in EQUIPMENT_SLOTS:
		var slot_key: String = str(slot_data.get("key", ""))
		var slot_node: EquipmentSlotScript = _equipment_slot_nodes.get(slot_key, null) as EquipmentSlotScript
		if slot_node == null:
			continue
		var equipment: Dictionary = _as_dictionary(_equipment_by_slot.get(slot_key, {}))
		var icon_info: Dictionary = _equipment_icon_info(slot_key, equipment)
		slot_node.setup(slot_key, ExperienceWords.equipment_slot(slot_key), equipment, icon_info)
		slot_node.set_action_pending(_inventory_action_pending or not _equipment_state_known)


func _render_storage_grid() -> void:
	if _grid == null or _storage_scroll == null:
		return
	# In a narrow window the hero panel is wider than the page and the chat covers
	# the rest. Storage stays inside the page, so every cell can be reached.
	var page_end := size.x + _root_margin.offset_right - _root_margin.get_theme_constant("margin_right")
	var covered := ceili(_storage_panel.get_global_rect().end.x - get_global_rect().position.x - page_end)
	_storage_margin.add_theme_constant_override("margin_right", 6 + maxi(0, covered))
	var viewport_size := _storage_scroll.size
	if viewport_size.x < MIN_CELL_SIZE or viewport_size.y < MIN_CELL_SIZE:
		return
	# A visible cell is a saved warehouse position, including gaps between items.
	var layout := _storage_layout(viewport_size, _storage_scroll.get_v_scroll_bar().get_combined_minimum_size().x)
	var columns := int(layout.columns)
	var gap := int(layout.gap)
	var cell_height := int(layout.cell_height)
	var rows := maxi(1, int(floor((viewport_size.y + gap) / float(cell_height + gap))))
	_storage_visible_capacity = mini(GRID_SLOT_COUNT, columns * rows)
	var projection := _storage_projection(_current_filter, _storage_visible_capacity, columns)
	_storage_occupied_count = int(projection.occupied_count)
	_grid.columns = columns
	_grid.add_theme_constant_override("h_separation", gap)
	_grid.add_theme_constant_override("v_separation", gap)
	for index: int in range(projection.slots.size()):
		var slot: Dictionary = projection.slots[index]
		var canonical := int(slot.slot_index)
		var item: Dictionary = _as_dictionary(slot.get("item", {}))
		var icon_info: Dictionary = _icon_resolver.item_icon_info(item) if not item.is_empty() else {}
		var cell: WarehouseSlotScript
		if index < _grid.get_child_count():
			cell = _grid.get_child(index) as WarehouseSlotScript
		else:
			cell = WarehouseSlotScript.new()
			cell.name = "StorageSlot_%02d" % canonical
			cell.selected.connect(_on_storage_slot_selected)
			cell.drop_item.connect(_on_storage_drop_item)
			cell.keyboard_activated.connect(_on_storage_keyboard_activated)
			cell.keyboard_cancelled.connect(_cancel_storage_selection)
			_grid.add_child(cell)
		cell.setup(canonical, item, icon_info, bool(slot.get("filtered_out", false)))
		cell.custom_minimum_size.y = cell_height
		cell.set_action_pending(_inventory_action_pending or _craft_busy or not _pending_craft.is_empty() or not _craft_storage_ok or not _equipment_state_known)
	_grid.set_meta("occupied_count", _storage_occupied_count)
	_grid.set_meta("visible_capacity", _storage_visible_capacity)
	_grid.set_meta("display_columns", columns)
	_storage_scroll.call_deferred("queue_sort")


## Columns share the panel width equally. Cells stay square while all rows fit the
## height, then get lower down to the minimum; after that the panel scrolls down.
static func _storage_layout(view: Vector2, scroll_bar_width: float) -> Dictionary:
	var columns := SCREEN_COLUMNS
	var gap := CELL_GAP
	var width := view.x - scroll_bar_width
	if width < columns * MIN_CELL_SIZE + (columns - 1) * gap:
		gap = NARROW_CELL_GAP
	if width < columns * MIN_CELL_SIZE + (columns - 1) * gap:
		columns = NARROW_SCREEN_COLUMNS
	var rows := ceili(GRID_SLOT_COUNT / float(columns))
	var cell_width := floori((view.x - (columns - 1) * gap) / columns)
	var fitting_height := floori((view.y - (rows - 1) * gap) / rows)
	return {"columns": columns, "gap": gap, "cell_height": maxi(MIN_CELL_SIZE, mini(cell_width, fitting_height))}


## The only way from a cell number to the coordinates sent to the server.
static func _warehouse_address(slot_index: int) -> Dictionary:
	return {"warehouse_x": slot_index % ADDRESS_COLUMNS, "warehouse_y": floori(slot_index / float(ADDRESS_COLUMNS))}


func _queue_storage_render() -> void:
	if _storage_render_queued:
		return
	_storage_render_queued = true
	call_deferred("_flush_storage_render")


func _flush_storage_render() -> void:
	_storage_render_queued = false
	if is_inside_tree():
		_render_storage_grid()


func _storage_projection(filter_key: String, capacity: int, _columns: int) -> Dictionary:
	# Filtering marks occupied positions; it never creates an empty destination.
	var physical_slots: Array[Dictionary] = []
	var count := 0
	for index: int in range(GRID_SLOT_COUNT):
		var slot: Dictionary = _inventory_slots[index] if index < _inventory_slots.size() else {"slot_index": index, "item": {}}
		var item := _as_dictionary(slot.get("item", {}))
		var filtered := not item.is_empty() and not _item_matches_filter(item, filter_key)
		if not item.is_empty() and not filtered:
			count += 1
		physical_slots.append({"slot_index": index, "item": item.duplicate(true), "filtered_out": filtered})
	return {"slots": physical_slots, "occupied_count": count, "capacity": capacity}


func _render_recipe_list() -> void:
	if _recipe_list == null:
		return
	_recipe_list.clear()
	var query: String = _recipe_search.text.strip_edges().to_lower() if _recipe_search != null else ""
	for recipe: Dictionary in _recipes:
		if query != "" and not _recipe_matches_query(recipe, query):
			continue
		var recipe_name: String = str(recipe.get("name", "Recipe"))
		var can_start: bool = _recipe_can_start(recipe)
		var suffix: String = OperationalWords.text("ready") if can_start else OperationalWords.text("missing materials")
		_recipe_list.add_item(OperationalWords.text("%s | grade %d | %s") % [
			recipe_name,
			int(recipe.get("grade", 0)),
			suffix,
		])
		var idx: int = _recipe_list.get_item_count() - 1
		_recipe_list.set_item_metadata(idx, int(recipe.get("id", 0)))
		_recipe_list.set_item_tooltip(idx, _recipe_tooltip(recipe))
		if not can_start:
			_recipe_list.set_item_custom_fg_color(idx, Color(0.72, 0.72, 0.78, 1.0))
	_recipe_list.custom_minimum_size.y = clampi(_recipe_list.item_count * 25 + 8, 58, 168)


func _render_craft_queue() -> void:
	if _queue_list == null:
		return
	_clear_children(_queue_list)
	var tasks: Array[Dictionary] = []
	for entry: Dictionary in _craft_queue:
		if str(entry.get("status", "PENDING")).to_upper() in ["PENDING", "IN_PROGRESS", "COMPLETION_PENDING", "FAILED_RETRYABLE"]:
			tasks.append(entry)
	_queue_section.visible = not tasks.is_empty()
	if not tasks.is_empty():
		_recipe_list.custom_minimum_size.y = mini(72, int(_recipe_list.custom_minimum_size.y))
	if _queue_scroll != null:
		_queue_scroll.custom_minimum_size.y = mini(96, maxi(52, tasks.size() * 52))
	for entry: Dictionary in tasks:
		_queue_list.add_child(_queue_entry_node(entry))


func _render_details() -> void:
	if _details_label == null:
		return
	_details_label.custom_minimum_size.y = 32 if _selected_storage_item.is_empty() else 64
	if _selected_storage_item.is_empty():
		_details_label.text = ExperienceWords.text("warehouse_item_hint")
		return
	var template := _as_dictionary(_selected_storage_item.get("template", {}))
	var lines: Array[String] = ["[b]%s[/b]" % str(template.get("name", ExperienceWords.text("storage")))]
	var description := str(template.get("description", "")).strip_edges()
	if not description.is_empty():
		lines.append(description)
	var quantity := int(_selected_storage_item.get("stack_qty", 1))
	if quantity > 1:
		lines.append(ExperienceWords.text("item_quantity") % quantity)
	var slot := str(template.get("slot_type", ""))
	if _is_equipment_item(_selected_storage_item) and not slot.is_empty():
		lines.append(ExperienceWords.equipment_slot(slot))
	var modifiers := _bonus_text(template)
	if not modifiers.is_empty():
		lines.append(modifiers)
	_details_label.text = "\n".join(lines)


func _set_empty_hero_state() -> void:
	if _hero_info_panel != null:
		_hero_info_panel.clear()
	_hero_name_label.text = OperationalWords.text("Select a hero")
	_hero_stats_label.text = OperationalWords.text("No active hero selected. Select a hero from the bottom hero bar.")
	if _hero_model_instance != null and is_instance_valid(_hero_model_instance):
		_hero_model_instance.queue_free()
		_hero_model_instance = null
	_hero_preview_signature = ""


func _queue_entry_node(entry: Dictionary) -> Control:
	var panel: PanelContainer = _panel("QueueEntry_%d" % int(entry.get("id", 0)))
	var row: HBoxContainer = HBoxContainer.new()
	row.add_theme_constant_override("separation", 8)
	panel.add_child(row)
	var recipe: Dictionary = _recipe_by_id(int(entry.get("recipe_id", 0)))
	var status: String = str(entry.get("status", "PENDING")).to_upper()
	var ready: bool = status in ["IN_PROGRESS", "PENDING"] and _queue_entry_ready(entry)
	var label: Label = _label("%s\n%s" % [str(recipe.get("name", ExperienceWords.text("recipe"))), ExperienceWords.text("craft_task_ready" if ready else "craft_task_active")], 11, Color("d9e4ef"))
	label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	row.add_child(label)
	if status == "FAILED_RETRYABLE":
		var retry_btn: Button = Button.new()
		retry_btn.text = ExperienceWords.text("retry")
		retry_btn.pressed.connect(_on_retry_craft_pressed.bind(int(entry.get("id", 0))))
		row.add_child(retry_btn)
	elif status in ["IN_PROGRESS", "PENDING"]:
		var finish_btn: Button = Button.new()
		finish_btn.name = "FinishCraftButton_%d" % int(entry.get("id", 0))
		finish_btn.text = ExperienceWords.text("finish_craft" if ready else "not_ready")
		finish_btn.disabled = not ready
		finish_btn.pressed.connect(_on_finish_craft_pressed.bind(int(entry.get("id", 0))))
		row.add_child(finish_btn)
		var cancel_btn: Button = Button.new()
		cancel_btn.text = ExperienceWords.text("cancel")
		cancel_btn.pressed.connect(_on_cancel_craft_pressed.bind(int(entry.get("id", 0))))
		row.add_child(cancel_btn)
	return panel


func _show_recipe_modal(recipe: Dictionary) -> void:
	var backdrop := get_node_or_null("OrbitalBackdrop")
	if backdrop != null:
		backdrop.set_route("Forge")
	_selected_recipe = recipe.duplicate(true)
	_modal_title.text = str(recipe.get("name", "Recipe"))
	_clear_children(_modal_icon_root)
	_add_icon_to(_modal_icon_root, _recipe_result_icon_info(recipe))
	_modal_content.text = _recipe_modal_text(recipe)
	_render_modal_requirements(recipe)
	_sync_craft_controls()
	_modal_overlay.visible = true


func _hide_recipe_modal() -> void:
	_modal_overlay.visible = false
	var backdrop := get_node_or_null("OrbitalBackdrop")
	if backdrop != null:
		backdrop.set_route("Warehouse")
	_selected_recipe = {}


func _recipe_modal_text(recipe: Dictionary) -> String:
	var result_item: Dictionary = _as_dictionary(recipe.get("result_item", {}))
	var result_name: String = str(result_item.get("name", ExperienceWords.text("recipe")))
	var lines: Array[String] = []
	lines.append(OperationalWords.text("[b]Result:[/b] %s") % result_name)
	lines.append(OperationalWords.text("[b]Duration:[/b] %ds") % int(recipe.get("craft_time_sec", 0)))
	lines.append(OperationalWords.text("[b]Grade:[/b] %d") % int(recipe.get("grade", 0)))
	var requirement_count: int = _aggregated_recipe_requirements(recipe).size()
	lines.append(OperationalWords.text("[b]Resource types:[/b] %d") % requirement_count)
	var policy: Dictionary = _recipe_policy(recipe)
	lines.append(preload("res://scripts/arena/ArenaText.gd").text("recipe_probability", {"chance": str(float(policy.success_probability) * 100.0), "quantity": str(int(policy.output_quantity))}))
	if float(policy.success_probability) < 1.0:
		lines.append(preload("res://scripts/arena/ArenaText.gd").text("recipe_failure_" + str(policy.get("failure_policy", "undefined"))))
	if bool(policy.requires_registration):
		lines.append(preload("res://scripts/arena/ArenaText.gd").text("recipe_registered" if _recipe_registration.has(int(recipe.id)) else "recipe_registration_required"))

	return "\n".join(lines)


func _render_modal_requirements(recipe: Dictionary) -> void:
	if _modal_requirements_list == null:
		return
	_clear_children(_modal_requirements_list)
	var requirements: Array = _aggregated_recipe_requirements(recipe)
	if requirements.is_empty():
		_modal_requirements_list.add_child(_label(ExperienceWords.text("none"), 11, Color(0.70, 0.76, 0.84, 1.0)))
		return
	for requirement in requirements:
		if not (requirement is Dictionary):
			continue
		var req: Dictionary = requirement as Dictionary
		var required_qty: int = int(req.get("quantity", 0))
		var available_qty: int = _available_quantity_for_requirement(req)
		var enough: bool = available_qty >= required_qty
		_modal_requirements_list.add_child(_requirement_row(req, required_qty, available_qty, enough))


func _requirement_row(requirement: Dictionary, required_qty: int, available_qty: int, enough: bool) -> Control:
	var panel: PanelContainer = _panel("RequirementRow")
	panel.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	var row: HBoxContainer = HBoxContainer.new()
	row.add_theme_constant_override("separation", 8)
	panel.add_child(row)
	var icon_root: Control = Control.new()
	icon_root.custom_minimum_size = Vector2(34.0, 34.0)
	row.add_child(icon_root)
	_add_icon_to(icon_root, _icon_resolver.icon_info("resources", _icon_resolver.resource_code(requirement)))
	var color: Color = Color(0.45, 0.88, 0.55, 1.0) if enough else Color(0.88, 0.39, 0.39, 1.0)
	var label: Label = _label("%s  %d / %d" % [
		_requirement_name(requirement),
		available_qty,
		required_qty,
	], 11, color)
	label.name = "RequirementQuantityLabel"
	label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	row.add_child(label)
	for component: Dictionary in _recipes:
		if int(component.get("result_item_id", 0)) == _requirement_template_id(requirement):
			var inspect := Button.new()
			inspect.text = "↗"
			inspect.tooltip_text = str(component.get("name", "Recipe"))
			inspect.pressed.connect(_show_recipe_modal.bind(component))
			row.add_child(inspect)
			break
	return panel


func _recipe_tooltip(recipe: Dictionary) -> String:
	var result_item: Dictionary = _as_dictionary(recipe.get("result_item", {}))
	var result_name: String = str(result_item.get("name", ExperienceWords.text("recipe")))
	return OperationalWords.text("%s\nResult: %s\nDuration: %ds") % [
		str(recipe.get("name", "Recipe")),
		result_name,
		int(recipe.get("craft_time_sec", 0)),
	]


func _recipe_matches_query(recipe: Dictionary, query: String) -> bool:
	if str(recipe.get("name", "")).to_lower().contains(query):
		return true
	if str(recipe.get("item_type", "")).to_lower().contains(query):
		return true
	var result_item: Dictionary = _as_dictionary(recipe.get("result_item", {}))
	return str(result_item.get("name", "")).to_lower().contains(query)


func _recipe_policy(recipe: Dictionary) -> Dictionary:
	var policy: Dictionary = {"success_probability": 1.0, "output_quantity": 1,
		"requires_registration": false, "recipe_item_template_id": null, "consume_on_registration": false}
	var configured: Variant = recipe.get("craft_policy")
	if configured is Dictionary:
		policy.merge(configured, true)
	return policy


func _recipe_can_start(recipe: Dictionary) -> bool:
	var policy: Dictionary = _recipe_policy(recipe)
	if bool(policy.requires_registration) and (not _registration_loaded or not _recipe_registration.has(int(recipe.get("id", 0)))):
		return false
	if int(recipe.get("id", 0)) <= 0:
		return false
	for raw: Variant in _as_array(recipe.get("resources", [])):
		if raw is Dictionary and int(raw.get("quantity", 0)) > 0 and _requirement_template_id(raw) <= 0:
			return false
	for req: Dictionary in _aggregated_recipe_requirements(recipe):
		if _available_quantity_for_requirement(req) < int(req.get("quantity", 0)):
			return false
	return true


func _aggregated_recipe_requirements(recipe: Dictionary) -> Array[Dictionary]:
	var by_template: Dictionary = {}
	for raw: Variant in _as_array(recipe.get("resources", [])):
		if not (raw is Dictionary):
			continue
		var req: Dictionary = raw
		var template_id := _requirement_template_id(req)
		var quantity := int(req.get("quantity", 0))
		if template_id <= 0 or quantity <= 0:
			continue
		if not by_template.has(template_id):
			by_template[template_id] = req.duplicate(true)
			by_template[template_id]["quantity"] = 0
		by_template[template_id]["quantity"] += quantity
	var result: Array[Dictionary] = []
	for req: Dictionary in by_template.values():
		result.append(req)
	return result


func _available_quantity_for_requirement(requirement: Dictionary) -> int:
	# The canonical recipe consumes physical item templates, never aggregate151.
	return int(_available_by_template_id.get(_requirement_template_id(requirement), 0))


func _requirement_template_id(requirement: Dictionary) -> int:
	var value: Variant = requirement.get("item_template_id")
	return int(value) if value != null and int(value) > 0 else int(requirement.get("resource_id", 0))


func _eligible_craft_item(item: Dictionary) -> bool:
	return not item.is_empty() and not item.get("synthetic_resource", false) and int(item.get("id", 0)) > 0 and int(item.get("version", 0)) > 0 and int(item.get("owner_user_id", 0)) == AppState.user_id() and str(item.get("location_type", "")) == "WAREHOUSE" and int(item.get("stack_qty", 1)) > 0


func _requirement_name(requirement: Dictionary) -> String:
	var item_template: Dictionary = _as_dictionary(requirement.get("item_template", {}))
	if not item_template.is_empty():
		return str(item_template.get("name", ExperienceWords.text("resources")))
	var resource: Dictionary = _as_dictionary(requirement.get("resource", {}))
	if not resource.is_empty():
		return str(resource.get("name", ExperienceWords.text("resources")))
	return ExperienceWords.text("resources")


func _recipe_by_id(recipe_id: int) -> Dictionary:
	for recipe: Dictionary in _recipes:
		if int(recipe.get("id", 0)) == recipe_id:
			return recipe
	return {}


func _recipe_result_icon_info(recipe: Dictionary) -> Dictionary:
	var result_item: Dictionary = _as_dictionary(recipe.get("result_item", {}))
	if not result_item.is_empty():
		return _icon_resolver.item_icon_info({"template": result_item})
	return _icon_resolver.recipe_icon_info(recipe)


func _equipment_icon_info(slot_key: String, equipment: Dictionary) -> Dictionary:
	if equipment.is_empty():
		return _icon_resolver.icon_info("items", slot_key)
	var template: Dictionary = _equipment_template(equipment)
	if template.is_empty():
		return _icon_resolver.icon_info("items", "item_%d" % int(equipment.get("item_id", 0)))
	return _icon_resolver.icon_info("items", str(template.get("name", "item_%d" % int(template.get("id", 0)))))


func _equipment_template(equipment: Dictionary) -> Dictionary:
	return EquipmentPresentation.template(equipment)

func _rebuild_available_resource_maps() -> void:
	_available_by_template_id.clear()
	_available_by_resource_id.clear()
	_available_by_resource_code.clear()
	var occupied_slots: int = 0
	var seen_instances := {}
	for slot: Dictionary in _inventory_slots:
		var item: Dictionary = _as_dictionary(slot.get("item", {}))
		if not _eligible_craft_item(item) or seen_instances.has(int(item.id)):
			continue
		seen_instances[int(item.id)] = true
		occupied_slots += 1
		var template: Dictionary = _as_dictionary(item.get("template", {}))
		var template_id: int = int(item.get("template_item_id", template.get("id", 0)))
		var qty: int = max(1, int(item.get("stack_qty", 1)))
		var synthetic_resource: bool = bool(item.get("synthetic_resource", false))
		if template_id > 0 and not synthetic_resource:
			_available_by_template_id[template_id] = int(_available_by_template_id.get(template_id, 0)) + qty
		var resource_id: int = int(item.get("resource_id", template.get("resource_id", 0)))
		if resource_id > 0:
			_available_by_resource_id[resource_id] = int(_available_by_resource_id.get(resource_id, 0)) + qty
		var resource_code: String = str(template.get("code", item.get("resource_code", ""))).strip_edges()
		if resource_code != "":
			_available_by_resource_code[resource_code] = int(_available_by_resource_code.get(resource_code, 0)) + qty
	for resource: Dictionary in _resource_entries:
		var entry_resource_id: int = int(resource.get("id", resource.get("resource_id", 0)))
		var entry_quantity: int = int(resource.get("quantity", 0))
		if entry_resource_id > 0:
			_available_by_resource_id[entry_resource_id] = max(int(_available_by_resource_id.get(entry_resource_id, 0)), entry_quantity)
		var entry_code: String = str(resource.get("code", "")).strip_edges()
		if entry_code != "":
			_available_by_resource_code[entry_code] = max(int(_available_by_resource_code.get(entry_code, 0)), entry_quantity)
	print("[Warehouse] inventory_resource_maps occupied_slots=%d template_keys=%d resource_id_keys=%d resource_code_keys=%d" % [
		occupied_slots,
		_available_by_template_id.size(),
		_available_by_resource_id.size(),
		_available_by_resource_code.size(),
	])


func _item_matches_filter(item: Dictionary, filter_key: String) -> bool:
	if filter_key == "all":
		return true
	var template: Dictionary = _as_dictionary(item.get("template", {}))
	var item_type: String = str(template.get("type", "")).to_lower()
	var slot_type: String = str(template.get("slot_type", "")).to_lower()
	match filter_key:
		"equipment":
			return _is_equipment_item(item) and slot_type in _supported_slot_keys()
		"resources":
			return item_type in ["resource", "material", "consumable"]
		"recipes":
			return item_type in ["recipe", "material", "resource"]
		_:
			return true


func _is_equipment_item(item: Dictionary) -> bool:
	var template: Dictionary = _as_dictionary(item.get("template", {}))
	var item_type: String = str(template.get("type", "")).to_lower()
	return item_type in ["equipment", "artifact", "weapon", "armor", "helmet"]


func _item_slot_type(item: Dictionary) -> String:
	var template: Dictionary = _as_dictionary(item.get("template", {}))
	return str(template.get("slot_type", "")).to_lower()


func _supported_slot_keys() -> Array[String]:
	var keys: Array[String] = []
	for slot_data: Dictionary in EQUIPMENT_SLOTS:
		keys.append(str(slot_data.get("key", "")))
	return keys


func _on_hero_strip_clicked(hero_id: int) -> void:
	if hero_id <= 0 or hero_id == _selected_hero_id:
		return
	_selected_hero_id = hero_id
	_selected_hero.clear()
	_equipment_by_slot.clear()
	_set_empty_hero_state()
	AppState.set_active_hero_id(hero_id)
	_set_status("")
	await _refresh_all()


func _on_refresh_pressed() -> void:
	await _refresh_all()


func _on_back_pressed() -> void:
	UIManager.navigate_back("PlayerHub")


func _on_filter_selected(index: int) -> void:
	match index:
		1:
			_current_filter = "equipment"
		2:
			_current_filter = "resources"
		3:
			_current_filter = "recipes"
		_:
			_current_filter = "all"
	_render_storage_grid()


func _on_recipe_search_changed(_new_text: String) -> void:
	_render_recipe_list()


func _on_recipe_selected(index: int) -> void:
	if index < 0:
		return
	var recipe_id: int = int(_recipe_list.get_item_metadata(index))
	var recipe: Dictionary = _recipe_by_id(recipe_id)
	if recipe.is_empty():
		return
	_recipe_detail_label.text = _recipe_modal_text(recipe)
	_show_recipe_modal(recipe)


func _on_refresh_queue_pressed() -> void:
	await _refresh_all()


func _on_storage_slot_selected(slot_index: int, item: Dictionary) -> void:
	_selected_storage_slot_index = slot_index if not item.is_empty() else -1
	_selected_storage_item = item.duplicate(true)
	_sync_equipment_controls()
	_disenchant_button.disabled = item.is_empty() or int(item.get("version", 0)) <= 0 or _inventory_action_pending or _craft_busy or not _pending_craft.is_empty() or not _craft_storage_ok or not _equipment_state_known
	if item.is_empty():
		_render_details()
		return
	var template: Dictionary = _as_dictionary(item.get("template", {}))
	# API policies may have a null recipe-book ID. Never pass null to int():
	# the release VM can continue with a stale temporary after that invalid call.
	if not _is_equipment_item(item):
		var template_id: Variant = template.get("id")
		for recipe: Dictionary in _recipes:
			var recipe_template_id: Variant = _recipe_policy(recipe).get("recipe_item_template_id")
			if not (recipe_template_id is int or recipe_template_id is float) or not (template_id is int or template_id is float):
				continue
			if int(recipe_template_id) > 0 and recipe_template_id == template_id:
				_selected_recipe = recipe
				_show_recipe_modal(recipe)
				break
	_render_details()


func _on_storage_keyboard_activated(slot_index: int, item: Dictionary) -> void:
	if slot_index < 0:
		return
	if _selected_storage_slot_index >= 0 and not _selected_storage_item.is_empty():
		await _on_storage_drop_item(slot_index, {"kind": "inventory_item", "slot_index": _selected_storage_slot_index, "item": _selected_storage_item.duplicate(true)})
		return
	_on_storage_slot_selected(slot_index, item)
	if not item.is_empty():
		_set_status(ExperienceWords.text("warehouse_keyboard_move"))


func _cancel_storage_selection() -> void:
	_selected_storage_slot_index = -1
	_selected_storage_item.clear()
	_sync_equipment_controls()
	_render_details()


func _equip_selected_storage_item() -> void:
	if _selected_storage_item.is_empty():
		_set_status(OperationalWords.text("Select an owned equipment instance in Warehouse first."))
		return
	await _on_equipment_drop_item(_item_slot_type(_selected_storage_item), {"kind": "inventory_item", "item": _selected_storage_item.duplicate(true)})

func _confirm_disenchant() -> void:
	if _selected_storage_item.is_empty() or _inventory_action_pending:
		return
	_pending_disenchant = {"item": _selected_storage_item.duplicate(true), "user_id": AppState.user_id(), "token": str(AppState.session_epoch())}
	_disenchant_dialog.dialog_text = ExperienceWords.text("disenchant_item_confirm") % str(_as_dictionary(_selected_storage_item.get("template", {})).get("name", ExperienceWords.text("storage")))
	_disenchant_dialog.popup_centered()


func _execute_disenchant() -> void:
	var command := _pending_disenchant.duplicate(true)
	_pending_disenchant.clear()
	if command.is_empty() or _inventory_action_pending or AppState.user_id() != int(command.user_id) or str(AppState.session_epoch()) != str(command.token):
		return
	_inventory_action_pending = true
	var item: Dictionary = command.item
	var operation_key := "disenchant:%d:%d:%d" % [AppState.user_id(), int(item.get("id", 0)), int(item.get("version", 0))]
	var result: Dictionary = await NetworkManager.post_json(ApiRoutes.CRAFT_DISENCHANT, {"item_instance_id": int(item.get("id", 0)), "expected_version": int(item.get("version", 0)), "operation_key": operation_key}, PackedStringArray(["Idempotency-Key: %s" % operation_key]))
	if not is_inside_tree() or AppState.user_id() != int(command.user_id) or str(AppState.session_epoch()) != str(command.token):
		return
	_inventory_action_pending = false
	_set_status(ExperienceWords.text("action_complete") if result.get("ok", false) else OperationalWords.text("Disenchant rejected: %s") % str(result.get("error", "")))
	_selected_storage_item.clear()
	_disenchant_button.disabled = true
	await _refresh_all()


func _on_storage_drop_item(target_slot_index: int, drag_data: Dictionary) -> void:
	if str(drag_data.get("kind", "")) == "equipped_item":
		if target_slot_index >= 0 and target_slot_index < GRID_SLOT_COUNT and int(drag_data.get("hero_id", 0)) == _selected_hero_id and int(drag_data.get("item_instance_id", 0)) > 0:
			await _unequip_slot(str(drag_data.get("slot_key", "")), target_slot_index, int(drag_data.item_instance_id))
		return
	if _inventory_action_pending or _craft_busy or not _pending_craft.is_empty() or not _craft_storage_ok or not _equipment_state_known:
		_set_status(ExperienceWords.text("equipment_busy"))
		return
	var source_slot_index: int = int(drag_data.get("slot_index", -1))
	var dragged_item: Dictionary = _as_dictionary(drag_data.get("item", {}))
	if source_slot_index < 0 or source_slot_index >= GRID_SLOT_COUNT:
		_set_status(OperationalWords.text("Invalid storage move: missing source slot."))
		return
	if target_slot_index < 0 or target_slot_index >= GRID_SLOT_COUNT:
		_set_status(OperationalWords.text("Invalid storage move: target slot is outside the warehouse grid."))
		return
	if source_slot_index == target_slot_index:
		_set_status("")
		return
	if dragged_item.is_empty():
		_set_status(OperationalWords.text("Invalid storage move: source slot is empty."))
		return
	var current_source: Dictionary = _as_dictionary(_inventory_slots[source_slot_index].get("item", {})) if source_slot_index < _inventory_slots.size() else {}
	if int(current_source.get("id", 0)) != int(dragged_item.get("id", 0)) or int(current_source.get("version", 0)) != int(dragged_item.get("version", 0)):
		_set_status(ExperienceWords.text("equipment_not_available"))
		return
	if bool(dragged_item.get("synthetic_resource", false)):
		_set_status(ExperienceWords.text("equipment_not_available"))
		return

	var target_item: Dictionary = {}
	if target_slot_index < _inventory_slots.size():
		var target_slot: Dictionary = _inventory_slots[target_slot_index]
		target_item = _as_dictionary(target_slot.get("item", {}))
	if bool(target_item.get("synthetic_resource", false)):
		_set_status(OperationalWords.text("Cannot move item onto a resource balance display row."))
		return
	if not target_item.is_empty():
		_set_status(ExperienceWords.text("warehouse_cell_occupied"))
		return

	var version := int(dragged_item.get("version", 0))
	if int(dragged_item.get("id", 0)) <= 0 or version <= 0 or int(dragged_item.get("owner_user_id", 0)) != AppState.user_id():
		_set_status(ExperienceWords.text("equipment_identity_missing"))
		return
	var context := _equipment_context()
	context["warehouse_destination"] = true
	_inventory_action_pending = true
	_sync_equipment_controls()
	var command := {"item_instance_id": int(dragged_item.id), "expected_version": version}
	command.merge(_warehouse_address(target_slot_index))
	var result: Dictionary = await _equipment_post(ApiRoutes.INVENTORY_MOVE, command)
	await _finish_equipment_action(context, result)


func _on_equipment_selected(slot_key: String, equipment: Dictionary) -> void:
	if equipment.is_empty():
		_set_status(OperationalWords.text("%s is empty.") % ExperienceWords.equipment_slot(slot_key))
		return
	var template := _equipment_template(equipment)
	_details_label.text = "%s\n%s\n%s" % [EquipmentPresentation.name(template), ExperienceWords.equipment_slot(slot_key), _bonus_text(template)]

func _on_equipment_drop_item(slot_key: String, drag_data: Dictionary) -> void:
	if slot_key == "weapon":
		_set_status(ExperienceWords.text("unarmed"))
		return
	var item: Dictionary = _as_dictionary(drag_data.get("item", {}))
	if item.is_empty():
		_set_status(OperationalWords.text("Invalid drag data. Item returned to storage."))
		return
	if not _is_equipment_item(item):
		_set_status(OperationalWords.text("Cannot equip this item: resources, materials and recipes are not equipment."))
		return
	var item_slot: String = _item_slot_type(item)
	if item_slot != slot_key:
		_set_status(OperationalWords.text("Invalid target: item slot '%s' cannot be equipped to '%s'.") % [item_slot, slot_key])
		return
	var still_present := false
	for slot: Dictionary in _inventory_slots:
		var current := _as_dictionary(slot.get("item", {}))
		if int(current.get("id", 0)) == int(item.get("id", 0)) and int(current.get("version", 0)) == int(item.get("version", 0)) and int(current.get("owner_user_id", 0)) == AppState.user_id():
			still_present = true
			break
	if not still_present:
		_set_status(ExperienceWords.text("equipment_not_available"))
		return
	await _equip_item_instance(slot_key, item)


func _on_unequip_requested(slot_key: String) -> void:
	await _unequip_slot(slot_key)


func _on_modal_start_craft() -> void:
	if _selected_recipe.is_empty():
		return
	await _start_craft(_selected_recipe)


func _on_finish_craft_pressed(queue_id: int) -> void:
	await _finish_craft(queue_id)


func _on_cancel_craft_pressed(queue_id: int) -> void:
	await _cancel_craft(queue_id)


func _on_retry_craft_pressed(queue_id: int) -> void:
	await _retry_craft(queue_id)


func _equip_item_instance(slot_key: String, item: Dictionary) -> void:
	if _inventory_action_pending or _craft_busy or not _pending_craft.is_empty() or not _craft_storage_ok or not _equipment_state_known:
		_set_status(ExperienceWords.text("equipment_busy"))
		return
	if _selected_hero_id <= 0 or not slot_key in _supported_slot_keys() or slot_key != _item_slot_type(item) or not _is_equipment_item(item):
		_set_status(ExperienceWords.text("equipment_illegal"))
		return
	var item_instance_id := int(item.get("id", 0))
	var version := int(item.get("version", 0))
	if item_instance_id <= 0 or version <= 0:
		_set_status(ExperienceWords.text("equipment_identity_missing"))
		return
	if int(item.get("owner_user_id", 0)) != AppState.user_id() or str(item.get("location_type", "")) != "WAREHOUSE":
		_set_status(ExperienceWords.text("equipment_not_available"))
		return
	var context := _equipment_context()
	_inventory_action_pending = true
	_sync_equipment_controls()
	_set_status(ExperienceWords.text("equipment_busy"))
	var command := {"hero_id": context.hero_id, "item_instance_id": item_instance_id, "slot": slot_key, "expected_version": version}
	var template := _as_dictionary(item.get("template", {}))
	if int(item.get("property_revision", 0)) > 0:
		command["expected_property_revision"] = int(item.property_revision)
	if int(template.get("property_revision", 0)) > 0:
		command["expected_template_revision"] = int(template.property_revision)
	if int(_selected_hero.get("owner_epoch", 0)) > 0:
		command["expected_owner_epoch"] = int(_selected_hero.owner_epoch)
	var result: Dictionary = await _equipment_post(ApiRoutes.EQUIPMENT_EQUIP, command)
	await _finish_equipment_action(context, result)

func _unequip_slot(slot_key: String, target_slot_index: int = -1, expected_instance_id: int = 0) -> void:
	if _inventory_action_pending or _craft_busy or not _pending_craft.is_empty() or not _craft_storage_ok or not _equipment_state_known:
		_set_status(ExperienceWords.text("equipment_busy"))
		return
	var equipped := _as_dictionary(_equipment_by_slot.get(slot_key, {}))
	var item_instance_id := EquipmentPresentation.instance_id(equipped)
	if expected_instance_id > 0 and expected_instance_id != item_instance_id:
		_set_status(ExperienceWords.text("equipment_not_available"))
		return
	if target_slot_index != -1:
		if target_slot_index < 0 or target_slot_index >= GRID_SLOT_COUNT or target_slot_index >= _inventory_slots.size():
			_set_status(OperationalWords.text("Invalid storage move: target slot is outside the warehouse grid."))
			return
		if not _as_dictionary(_inventory_slots[target_slot_index].get("item", {})).is_empty():
			_set_status(ExperienceWords.text("warehouse_cell_occupied"))
			return
	if _selected_hero_id <= 0 or item_instance_id <= 0:
		_set_status(ExperienceWords.text("equipment_identity_missing"))
		return
	var context := _equipment_context()
	context["warehouse_destination"] = target_slot_index >= 0
	_inventory_action_pending = true
	_sync_equipment_controls()
	var ownership: Dictionary = await _equipment_get(ApiRoutes.INVENTORY_OWNERSHIP % item_instance_id)
	if not _same_equipment_context(context):
		_release_equipment_action(context)
		return
	if not ownership.get("ok", false) or int(ownership.get("item_instance_id", 0)) != item_instance_id or int(ownership.get("owner_user_id", 0)) != int(context.user_id) or str(ownership.get("location_type", "")) != "EQUIPPED" or int(ownership.get("hero_id", ownership.get("equipped_hero_id", 0))) != int(context.hero_id) or str(ownership.get("equipment_slot", ownership.get("slot", ""))) != slot_key or int(ownership.get("version", 0)) <= 0:
		await _finish_equipment_action(context, {"ok": false, "error": ExperienceWords.text("equipment_not_available")})
		return
	var command := {"item_instance_id": item_instance_id, "expected_version": int(ownership.version)}
	if int(_selected_hero.get("owner_epoch", 0)) > 0:
		command["expected_owner_epoch"] = int(_selected_hero.owner_epoch)
	if target_slot_index != -1:
		command.merge(_warehouse_address(target_slot_index))
	var result: Dictionary = await _equipment_post(ApiRoutes.EQUIPMENT_UNEQUIP, command)
	await _finish_equipment_action(context, result)

func _start_craft(recipe: Dictionary) -> void:
	if _craft_busy or _inventory_action_pending or not _equipment_state_known:
		return
	if not _pending_craft.is_empty():
		if _craft_retry_allowed and int(_pending_craft.asset_id) == int(recipe.get("id", 0)):
			await _submit_craft_start()
		return
	if not _recipe_can_start(recipe):
		_set_status(ExperienceWords.text("craft_missing_physical"))
		return
	var inputs := _canonical_craft_inputs(recipe)
	if inputs.is_empty():
		_set_status(ExperienceWords.text("craft_missing_physical"))
		return
	var recipe_id := int(recipe.get("id", 0))
	var begun := _craft_store.begin(ServerConfig.base_url(), AppState.user_id(), {"kind": "craft", "action": "start", "asset_id": recipe_id, "endpoint": ApiRoutes.CRAFT_START, "payload": {"recipe_id": recipe_id, "inputs": inputs}})
	if not begun.get("ok", false):
		_craft_storage_ok = false
		_set_status(ExperienceWords.text("craft_storage_error"))
		_sync_craft_controls()
		return
	_pending_craft = begun.pending
	if not begun.get("created", false):
		_set_status(ExperienceWords.text("craft_pending"))
		_sync_craft_controls()
		return
	await _submit_craft_start()


func _restore_craft_pending() -> void:
	var saved := _craft_store.load_pending(ServerConfig.base_url(), AppState.user_id())
	_craft_storage_ok = bool(saved.get("ok", false))
	_pending_craft = saved.get("pending", {})
	_craft_retry_allowed = false
	_sync_craft_controls()
	if not _craft_storage_ok:
		_set_status(ExperienceWords.text("craft_storage_error"))


func _sync_craft_controls() -> void:
	var pending := not _pending_craft.is_empty()
	if _modal_start_button != null:
		_modal_start_button.text = preload("res://scripts/arena/ArenaText.gd").text("recipe_creating" if _following_craft_id > 0 else "recipe_create") if not pending else ExperienceWords.text("market_retry")
		_modal_start_button.disabled = _following_craft_id > 0 or _registration_pending or _craft_busy or _inventory_action_pending or not _equipment_state_known or not _craft_storage_ok or (pending and (not _craft_retry_allowed or int(_pending_craft.asset_id) != int(_selected_recipe.get("id", 0)))) or (not pending and not _recipe_can_start(_selected_recipe))
		_modal_start_button.tooltip_text = ExperienceWords.text("craft_pending" if pending else "craft_missing_physical") if _modal_start_button.disabled else ExperienceWords.text("craft_physical_rules")
	if _modal_register_button != null:
		var policy: Dictionary = _recipe_policy(_selected_recipe)
		_modal_register_button.visible = bool(policy.get("requires_registration", false)) and not _recipe_registration.has(int(_selected_recipe.get("id", 0)))
		_modal_register_button.disabled = _registration_pending or not _registration_loaded or not _equipment_state_known or _following_craft_id > 0
	if _craft_check_button != null:
		_craft_check_button.visible = pending
		_craft_check_button.disabled = _craft_busy
	if _queue_list != null:
		for button: Node in _queue_list.find_children("*", "Button", true, false):
			button.disabled = _craft_busy or pending or not _equipment_state_known or not _craft_storage_ok or (button.name.begins_with("FinishCraftButton_") and not _queue_entry_ready(_queue_by_id(int(str(button.name).trim_prefix("FinishCraftButton_")))))
	_sync_equipment_controls()


func _queue_by_id(queue_id: int) -> Dictionary:
	for entry: Dictionary in _craft_queue:
		if int(entry.get("id", 0)) == queue_id:
			return entry
	return {}


func _craft_get(endpoint: String) -> Dictionary:
	return await _equipment_get(endpoint)


func _craft_post(endpoint: String, payload: Dictionary, headers: PackedStringArray = PackedStringArray()) -> Dictionary:
	return await NetworkManager.post_json(endpoint, payload, headers)


func _release_craft_context(context: Dictionary) -> void:
	if not is_inside_tree():
		return
	_craft_busy = false
	if not _same_equipment_owner(context):
		_craft_queue.clear()
		_recipes.clear()
		_hide_recipe_modal()
	_release_equipment_action(context)
	_restore_craft_pending()
	_set_status(ExperienceWords.text("equipment_refresh_failed"))


func _submit_craft_start() -> void:
	if _craft_busy or _pending_craft.is_empty():
		return
	_craft_busy = true
	_sync_craft_controls()
	var context := _equipment_context()
	var command := _pending_craft.duplicate(true)
	var payload: Dictionary = command.payload.duplicate(true)
	payload.operation_key = command.operation_id
	var result: Dictionary = await _craft_post(str(command.endpoint), payload, PackedStringArray(["Idempotency-Key: " + str(command.operation_id)]))
	if not _same_equipment_context(context):
		_release_craft_context(context)
		return
	var checked := await MarketOperation.reconcile(_craft_get, command, int(context.user_id))
	if not _same_equipment_context(context):
		_release_craft_context(context)
		return
	_craft_busy = false
	if checked.get("acknowledge", false):
		if _craft_store.acknowledge(str(context.origin), int(context.user_id), str(command.operation_id)):
			_last_craft_start = checked.row.duplicate(true)
			_pending_craft.clear()
			_following_craft_id = int(checked.row.id)
			_following_craft_errors = 0
			await _refresh_all()
			if _same_equipment_owner(context):
				_set_status(ExperienceWords.text("craft_task_active"))
	elif MarketOperation.definitive_rejection(result) and checked.get("rejection_can_ack", false):
		if _craft_store.acknowledge(str(context.origin), int(context.user_id), str(command.operation_id)):
			_pending_craft.clear()
			await _refresh_all()
			if _same_equipment_owner(context):
				_set_status(str(result.get("error", ExperienceWords.text("craft_rejected"))))
	else:
		_craft_retry_allowed = bool(checked.get("retry_allowed", false))
		_set_status(ExperienceWords.text("craft_pending"))
	_sync_craft_controls()


func _check_craft_status() -> void:
	if _craft_busy or _pending_craft.is_empty():
		return
	_craft_busy = true
	_sync_craft_controls()
	var context := _equipment_context()
	var command := _pending_craft.duplicate(true)
	var checked := await MarketOperation.reconcile(_craft_get, command, int(context.user_id))
	if not _same_equipment_context(context):
		_release_craft_context(context)
		return
	_craft_busy = false
	if checked.get("acknowledge", false) and _craft_store.acknowledge(str(context.origin), int(context.user_id), str(command.operation_id)):
		_last_craft_start = checked.row.duplicate(true)
		_pending_craft.clear()
		_following_craft_id = int(checked.row.id)
		_following_craft_errors = 0
		await _refresh_all()
		if _same_equipment_owner(context):
			_set_status(ExperienceWords.text("craft_task_active"))
	else:
		_craft_retry_allowed = bool(checked.get("retry_allowed", false))
		_set_status(ExperienceWords.text("craft_pending"))
	_sync_craft_controls()


func _canonical_craft_inputs(recipe: Dictionary) -> Array[Dictionary]:
	var remaining_by_template: Dictionary = {}
	for raw_resource: Variant in _as_array(recipe.get("resources", [])):
		var resource: Dictionary = _as_dictionary(raw_resource)
		var template_id: int = _requirement_template_id(resource)
		var quantity: int = int(resource.get("quantity", 0))
		if template_id > 0 and quantity > 0:
			remaining_by_template[template_id] = int(remaining_by_template.get(template_id, 0)) + quantity
	var inputs: Array[Dictionary] = []
	var seen_instances := {}
	for slot: Dictionary in _inventory_slots:
		var item: Dictionary = _as_dictionary(slot.get("item", {}))
		if not _eligible_craft_item(item) or seen_instances.has(int(item.id)):
			continue
		seen_instances[int(item.id)] = true
		var instance_id: int = int(item.get("id", 0))
		var version: int = int(item.get("version", 0))
		var template: Dictionary = _as_dictionary(item.get("template", {}))
		var template_id: int = int(item.get("template_item_id", template.get("id", 0)))
		var need: int = int(remaining_by_template.get(template_id, 0))
		if instance_id <= 0 or version <= 0 or need <= 0:
			continue
		var take: int = min(max(1, int(item.get("stack_qty", 1))), need)
		inputs.append({"item_instance_id": instance_id, "expected_version": version, "quantity": take})
		remaining_by_template[template_id] = need - take
	for value: Variant in remaining_by_template.values():
		if int(value) > 0:
			return []
	return inputs


func _finish_craft(queue_id: int) -> void:
	await _mutate_craft_queue(ApiRoutes.CRAFT_FINISH, queue_id)


func _cancel_craft(queue_id: int) -> void:
	await _mutate_craft_queue(ApiRoutes.CRAFT_CANCEL, queue_id)


func _retry_craft(queue_id: int) -> void:
	await _mutate_craft_queue(ApiRoutes.CRAFT_RETRY, queue_id)


func _mutate_craft_queue(endpoint: String, queue_id: int) -> void:
	if queue_id <= 0 or _craft_busy or _inventory_action_pending or not _equipment_state_known or not _craft_storage_ok or not _pending_craft.is_empty():
		return
	_craft_busy = true
	_sync_craft_controls()
	var context := _equipment_context()
	var payload := {"queue_id": queue_id}
	var headers := PackedStringArray()
	if endpoint in [ApiRoutes.CRAFT_FINISH, ApiRoutes.CRAFT_CANCEL]:
		var operation_key := ("craft-finish:%d" if endpoint == ApiRoutes.CRAFT_FINISH else "craft-cancel:%d") % queue_id
		payload.operation_key = operation_key
		headers.append("Idempotency-Key: " + operation_key)
	var result: Dictionary = await _craft_post(endpoint, payload, headers)
	if not _same_equipment_context(context):
		_release_craft_context(context)
		return
	_craft_busy = false
	if result.get("ok", false):
		_last_craft_result = result.duplicate(true)
	await _refresh_all()
	if not _same_equipment_owner(context):
		return
	if result.get("ok", false) and result.get("output_item_instance_id") != null and int(result.get("output_item_instance_id", 0)) > 0:
		_set_status(ExperienceWords.text("action_complete"))
	elif not result.get("ok", false):
		_set_status(str(result.get("error", ExperienceWords.text("craft_rejected"))))


func _refresh_after_mutation() -> void:
	await _refresh_all()

func _queue_entry_ready(entry: Dictionary) -> bool:
	var ready_at: String = str(entry.get("ready_at", "")).strip_edges()
	if ready_at == "":
		return false
	var normalized: String = ready_at.replace("Z", "")
	var dot_index: int = normalized.find(".")
	if dot_index >= 0:
		normalized = normalized.substr(0, dot_index)
	var plus_index: int = normalized.find("+")
	if plus_index >= 0:
		normalized = normalized.substr(0, plus_index)
	var timestamp: int = Time.get_unix_time_from_datetime_string(normalized)
	if timestamp <= 0:
		return false
	return float(timestamp) <= Time.get_unix_time_from_system()


func _role_text(hero: Dictionary) -> String:
	var role: String = str(hero.get("primary_role", "unknown")).replace("_", " ")
	return role.capitalize()


func _short_hero_name(hero: Dictionary) -> String:
	var hero_name: String = str(hero.get("name", "Hero")).strip_edges()
	if hero_name.length() <= 12:
		return hero_name
	return hero_name.substr(0, 11) + "."


func _hero_hp_text(hero: Dictionary) -> String:
	var derived: Dictionary = _as_dictionary(hero.get("derived_stats", {}))
	var current_value: Variant = _first_existing_value(hero, ["current_hp", "hp", "current_health"])
	if current_value == null:
		current_value = _first_existing_value(derived, ["current_hp", "hp"])
	var current_hp: int = _safe_int_value(current_value, 0)

	var max_value: Variant = _first_existing_value(hero, ["max_hp_override", "max_hp", "max_health", "health_max"])
	if max_value == null:
		max_value = _first_existing_value(derived, ["max_hp", "max_health", "health_max"])
	if max_value == null:
		return "HP: %d" % current_hp

	var max_hp: int = _safe_int_value(max_value, -1)
	if max_hp < 0:
		return "HP: %d" % current_hp
	return "HP: %d / %d" % [current_hp, max_hp]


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
		return value
	if value is float:
		return int(value)
	if value is String:
		var text: String = (value as String).strip_edges()
		if text.is_valid_int():
			return text.to_int()
		if text.is_valid_float():
			return int(text.to_float())
	return fallback


func _hero_core_stats_text(hero: Dictionary) -> String:
	var stats: Dictionary = _as_dictionary(hero.get("stats", {}))
	if stats.is_empty():
		return OperationalWords.text("Core stats unavailable")
	return "HLT %d | STA %d | DEF %d | SPD %d | AGI %d | WIL %d" % [
		int(stats.get("health", 0)),
		int(stats.get("stamina", 0)),
		int(stats.get("defense", 0)),
		int(stats.get("speed", 0)),
		int(stats.get("agility", 0)),
		int(stats.get("willpower", 0)),
	]


func _bonus_text(template: Dictionary) -> String:
	return EquipmentPresentation.modifiers(template)

func _strip_http_meta(result: Dictionary) -> Dictionary:
	var payload: Dictionary = result.duplicate(true)
	for key: String in ["ok", "_status_code", "_raw", "error", "detail"]:
		payload.erase(key)
	return payload


func _as_dictionary(value: Variant) -> Dictionary:
	if value is Dictionary:
		return value as Dictionary
	return {}


func _as_array(value: Variant) -> Array:
	if value is Array:
		return value as Array
	return []


func _clear_children(node: Node) -> void:
	if node == null:
		return
	for child: Node in node.get_children():
		node.remove_child(child)
		child.queue_free()


func _set_status(message: String) -> void:
	if OS.is_debug_build() and bool(ProjectSettings.get_setting("arena/debug/warehouse", false)):
		print("[Warehouse] %s" % message)
	if _feedback_label == null:
		return
	_status_lines.assign([message])
	_feedback_label.text = message
	_feedback_label.tooltip_text = message


func _panel(node_name: String) -> PanelContainer:
	var panel: PanelContainer = PanelContainer.new()
	panel.name = node_name
	panel.add_theme_stylebox_override("panel", _panel_style())
	return panel


func _inner_margin() -> MarginContainer:
	var margin: MarginContainer = MarginContainer.new()
	margin.add_theme_constant_override("margin_left", 6)
	margin.add_theme_constant_override("margin_top", 6)
	margin.add_theme_constant_override("margin_right", 6)
	margin.add_theme_constant_override("margin_bottom", 6)
	return margin


func _label(text: String, font_size: int, color: Color) -> Label:
	var label: Label = Label.new()
	label.text = text
	label.add_theme_font_size_override("font_size", font_size)
	label.add_theme_color_override("font_color", color)
	return label


func _panel_style() -> StyleBoxFlat:
	var style: StyleBoxFlat = StyleBoxFlat.new()
	style.bg_color = Color(0.033, 0.043, 0.060, 0.96)
	style.border_color = Color(0.16, 0.23, 0.31, 1.0)
	style.set_border_width_all(1)
	style.corner_radius_top_left = 6
	style.corner_radius_top_right = 6
	style.corner_radius_bottom_left = 6
	style.corner_radius_bottom_right = 6
	style.set_content_margin_all(6)
	return style


func _add_icon_to(parent: Control, icon_info: Dictionary) -> void:
	if bool(icon_info.get("has_texture", false)):
		var texture_rect: TextureRect = TextureRect.new()
		texture_rect.set_anchors_preset(Control.PRESET_FULL_RECT)
		texture_rect.texture = icon_info.get("texture", null) as Texture2D
		texture_rect.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
		texture_rect.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
		parent.add_child(texture_rect)
		return
	var color_rect: ColorRect = ColorRect.new()
	color_rect.set_anchors_preset(Control.PRESET_FULL_RECT)
	color_rect.color = icon_info.get("color", Color(0.20, 0.24, 0.30, 1.0)) as Color
	parent.add_child(color_rect)
	var label: Label = _label(str(icon_info.get("initials", "?")), 14, Color.WHITE)
	label.set_anchors_preset(Control.PRESET_FULL_RECT)
	label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	label.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	parent.add_child(label)


func _equipment_context() -> Dictionary:
	return {"user_id": AppState.user_id(), "token": str(AppState.session_epoch()), "origin": ServerConfig.base_url(), "hero_id": _selected_hero_id, "revision": _view_revision}


func _same_equipment_owner(context: Dictionary) -> bool:
	return is_inside_tree() and int(context.user_id) == AppState.user_id() and str(context.token) == str(AppState.session_epoch()) and str(context.origin) == ServerConfig.base_url()


func _same_equipment_context(context: Dictionary) -> bool:
	return _same_equipment_owner(context) and int(context.hero_id) == _selected_hero_id and int(context.revision) == _view_revision


func _equipment_get(endpoint: String) -> Dictionary:
	return await NetworkManager.get_json(endpoint)


func _equipment_post(endpoint: String, payload: Dictionary) -> Dictionary:
	return await NetworkManager.post_json(endpoint, payload)


func _warehouse_get(endpoint: String) -> Dictionary:
	var context := _equipment_context()
	var result: Dictionary = await _equipment_get(endpoint)
	return result if _same_equipment_context(context) else {"ok": false, "_stale": true}


func _release_equipment_action(context: Dictionary) -> void:
	if not is_inside_tree():
		return
	_inventory_action_pending = false
	# A newer hero refresh may have read inventory before this move committed.
	# Invalidate its continuations; only an explicit fresh read restores actions.
	_view_revision += 1
	_equipment_state_known = false
	_refresh_button.disabled = false
	if not _same_equipment_owner(context):
		_equipment_state_known = false
		_selected_hero.clear()
		_equipment_by_slot.clear()
		_inventory_slots.clear()
		_selected_storage_item.clear()
		_overflow_known = false
		_overflow_entries.clear()
		_selected_overflow_item.clear()
		_render_everything()
	_sync_equipment_controls()
	_set_status(ExperienceWords.text("equipment_refresh_failed"))


func _finish_equipment_action(context: Dictionary, result: Dictionary) -> void:
	if not _same_equipment_context(context):
		_release_equipment_action(context)
		return
	_selected_storage_item.clear()
	var refresh_context := context.duplicate()
	refresh_context.revision = _view_revision + 1
	# Re-read even after a timeout: a failed response can follow a committed move.
	# Never retry the mutation or apply response stats locally.
	await _refresh_all()
	if not _same_equipment_context(refresh_context):
		_release_equipment_action(context)
		return
	_inventory_action_pending = false
	_sync_equipment_controls()
	if not _equipment_state_known:
		_set_status(ExperienceWords.text("equipment_refresh_failed"))
	elif not result.get("ok", false):
		_set_status(ExperienceWords.text("equipment_failed") % _equipment_error(result, bool(context.get("warehouse_destination", false))))


func _equipment_error(result: Dictionary, warehouse_destination: bool = false) -> String:
	var error := str(result.get("error", ExperienceWords.text("operation_failed")))
	var lower := error.to_lower()
	if "full" in lower or "capacity" in lower:
		return ExperienceWords.text("equipment_warehouse_full")
	if "occupied" in lower:
		return ExperienceWords.text("warehouse_cell_occupied") if warehouse_destination else ExperienceWords.text("equipment_slot_occupied")
	if "slot" in lower:
		return ExperienceWords.text("equipment_illegal")
	if "version" in lower or "owner" in lower or "unavailable" in lower or "equipped" in lower or "locked" in lower:
		return ExperienceWords.text("equipment_not_available")
	return error


func _sync_equipment_controls() -> void:
	var market_pending := MarketOperation.new().load_pending(ServerConfig.base_url(), AppState.user_id())
	var market_locked: bool = not market_pending.get("ok", false) or not market_pending.get("pending", {}).is_empty()
	var blocked: bool = _inventory_action_pending or _craft_busy or not _pending_craft.is_empty() or not _craft_storage_ok or not _equipment_state_known or market_locked
	if _equip_selected_button != null:
		_equip_selected_button.visible = not _selected_storage_item.is_empty()
		var legal_equipment := _is_equipment_item(_selected_storage_item) and _item_slot_type(_selected_storage_item) in _supported_slot_keys()
		_equip_selected_button.disabled = blocked or not legal_equipment or _selected_hero_id <= 0
		_equip_selected_button.tooltip_text = ExperienceWords.text("equipment_illegal") if not _selected_storage_item.is_empty() and not legal_equipment else ExperienceWords.text("equip_drop_hint")
	if _list_selected_item_button != null:
		_list_selected_item_button.visible = not _selected_storage_item.is_empty()
		var template := _as_dictionary(_selected_storage_item.get("template", {}))
		var listable := str(template.get("type", "")).to_lower() in ["equipment", "artifact", "material"] and _eligible_craft_item(_selected_storage_item) and int(_selected_storage_item.get("stack_qty", 1)) == 1
		_list_selected_item_button.disabled = blocked or not listable
		_list_selected_item_button.tooltip_text = ExperienceWords.text("market_whole_instance_only") if int(_selected_storage_item.get("stack_qty", 1)) != 1 else ExperienceWords.text("market_list_item")
	if _disenchant_button != null:
		_disenchant_button.visible = not _selected_storage_item.is_empty()
		_disenchant_button.disabled = blocked or _selected_storage_item.is_empty()
	if _recover_overflow_button != null:
		_recover_overflow_button.disabled = blocked or not _overflow_known or _selected_overflow_item.is_empty()
	for slot: Variant in _equipment_slot_nodes.values():
		if is_instance_valid(slot):
			slot.set_action_pending(blocked)
	if _grid != null:
		for cell: Node in _grid.get_children():
			if cell is WarehouseSlotScript:
				cell.set_action_pending(blocked)


func _load_overflow_inventory() -> void:
	var response: Dictionary = await _warehouse_get(ApiRoutes.INVENTORY_OVERFLOW)
	if response.get("_stale", false):
		return
	_overflow_known = bool(response.get("ok", false))
	_overflow_entries.clear()
	_selected_overflow_item.clear()
	if _overflow_known:
		for raw: Variant in _as_array(response.get("items", [])):
			if raw is Dictionary:
				_overflow_entries.append(raw.duplicate(true))


func _render_overflow() -> void:
	if _overflow_list == null:
		return
	_overflow_list.clear()
	_overflow_box.visible = not _overflow_known or not _overflow_entries.is_empty()
	if not _overflow_known:
		_overflow_list.add_item(ExperienceWords.text("overflow_unavailable"))
	else:
		for row: Dictionary in _overflow_entries:
			var template := _as_dictionary(row.get("template", {}))
			var item_name := str(template.get("name", row.get("name", "")))
			var display := item_name if not item_name.is_empty() else ExperienceWords.text("storage")
			if int(row.get("stack_qty", 1)) > 1:
				display += " ×%d" % int(row.stack_qty)
			_overflow_list.add_item(display)
			_overflow_list.set_item_tooltip(_overflow_list.item_count - 1, display)
			_overflow_list.set_item_metadata(_overflow_list.item_count - 1, row.duplicate(true))
	_sync_equipment_controls()


func _on_overflow_selected(index: int) -> void:
	_selected_overflow_item.clear()
	if _overflow_known and index >= 0 and index < _overflow_list.item_count:
		_selected_overflow_item = _as_dictionary(_overflow_list.get_item_metadata(index)).duplicate(true)
	_sync_equipment_controls()


func _recover_selected_overflow() -> void:
	if _inventory_action_pending or _craft_busy or not _pending_craft.is_empty() or not _craft_storage_ok or not _equipment_state_known or not _overflow_known or _selected_overflow_item.is_empty():
		_set_status(ExperienceWords.text("equipment_busy"))
		return
	var item_instance_id := int(_selected_overflow_item.get("item_instance_id", 0))
	var version := int(_selected_overflow_item.get("version", 0))
	if item_instance_id <= 0 or version <= 0:
		_set_status(ExperienceWords.text("equipment_identity_missing"))
		return
	var target_slot := -1
	for row: Dictionary in _inventory_slots:
		if _as_dictionary(row.get("item", {})).is_empty():
			target_slot = int(row.get("slot_index", -1))
			break
	if target_slot < 0 or target_slot >= GRID_SLOT_COUNT:
		_set_status(ExperienceWords.text("overflow_full"))
		return
	var context := _equipment_context()
	_inventory_action_pending = true
	_sync_equipment_controls()
	var command := {"item_instance_id": item_instance_id, "expected_version": version}
	command.merge(_warehouse_address(target_slot))
	var result: Dictionary = await _equipment_post(ApiRoutes.INVENTORY_MOVE, command)
	await _finish_equipment_action(context, result)


func _list_selected_item() -> void:
	if _list_selected_item_button.disabled or _inventory_action_pending or not _equipment_state_known:
		return
	_item_listing_context = _equipment_context()
	_inventory_action_pending = true
	_sync_equipment_controls()
	_item_sell_dialog.call("open_for_item", _selected_storage_item.duplicate(true))


func _on_item_listing_resolved() -> void:
	var context := _item_listing_context.duplicate()
	await _refresh_all()
	if not _same_equipment_owner(context):
		_release_equipment_action(context)
		return
	_inventory_action_pending = false
	_sync_equipment_controls()
	_set_status(ExperienceWords.text("action_complete"))


func _on_item_listing_closed() -> void:
	# Closing an uncertain dialog does not abandon its durable command.
	var context := _item_listing_context.duplicate()
	await _refresh_all()
	if not _same_equipment_owner(context):
		_release_equipment_action(context)
		return
	_inventory_action_pending = false
	_sync_equipment_controls()
	var saved := MarketOperation.new().load_pending(ServerConfig.base_url(), AppState.user_id())
	if not saved.get("ok", false) or not saved.get("pending", {}).is_empty():
		_set_status(ExperienceWords.text("market_pending"))

func _unhandled_key_input(event: InputEvent) -> void:
	if event.is_action_pressed("ui_cancel") and _modal_overlay.visible:
		_hide_recipe_modal()
		get_viewport().set_input_as_handled()


func _register_selected_recipe() -> void:
	if _registration_pending or not _registration_loaded or _selected_recipe.is_empty():
		return
	var policy: Dictionary = _recipe_policy(_selected_recipe)
	var physical: Dictionary = {}
	for cell: Dictionary in _inventory_slots:
		var item: Dictionary = _as_dictionary(cell.get("item", {}))
		if _eligible_craft_item(item) and int(item.get("template_item_id", 0)) == int(policy.get("recipe_item_template_id", 0)):
			physical = item
			break
	if physical.is_empty():
		_modal_outcome.text = preload("res://scripts/arena/ArenaText.gd").text("recipe_physical_missing")
		return
	_registration_pending = true
	_sync_craft_controls()
	var recipe_id: int = int(_selected_recipe.id)
	var result: Dictionary = await _craft_post("/craft/register", {"recipe_id": recipe_id,
		"item_instance_id": int(physical.id), "expected_version": int(physical.version)})
	if not is_inside_tree():
		return
	_registration_pending = false
	# Registration is an idempotent (account, recipe) mutation; reconcile the
	# learned book even if its response was lost. Never repeat consumption.
	await _refresh_all()
	if result.get("ok", false) or _recipe_registration.has(recipe_id):
		_modal_outcome.text = preload("res://scripts/arena/ArenaText.gd").text("recipe_registered")
	else:
		_modal_outcome.text = str(result.get("error", "Registration failed"))
	_sync_craft_controls()


func _follow_active_craft() -> void:
	if _following_craft_id <= 0 or _following_craft_loading or _craft_busy or _inventory_action_pending or not NetworkManager.polling_allowed():
		return
	_following_craft_loading = true
	var job_id: int = _following_craft_id
	var epoch: int = AppState.session_epoch()
	var job: Dictionary = await _craft_get("/craft/jobs/%d" % job_id)
	if not is_inside_tree() or epoch != AppState.session_epoch() or job_id != _following_craft_id:
		_following_craft_loading = false
		return
	if not job.get("ok", false):
		_following_craft_errors += 1
		_follow_timer.wait_time = minf(30, pow(2, mini(_following_craft_errors, 5)))
		_following_craft_loading = false
		_set_status(str(job.get("error", ExperienceWords.text("craft_pending"))))
		return
	_following_craft_errors = 0
	_follow_timer.wait_time = 2.0
	var state: String = str(job.get("status", ""))
	if state == "COMPLETED":
		var receipt: Dictionary = _as_dictionary(job.get("result", {}))
		_last_craft_result = receipt.duplicate(true)
		_following_craft_id = 0
		_following_craft_loading = false
		var text: String = preload("res://scripts/arena/ArenaText.gd").text("recipe_outcome_" + str(job.get("outcome", receipt.get("outcome", "success"))))
		_modal_outcome.text = text
		await _refresh_all()
		_set_status(text)
		_sync_craft_controls()
		return
	if state in ["CANCELLED", "FAILED_TERMINAL", "QUARANTINED"]:
		_following_craft_id = 0
		_following_craft_loading = false
		_modal_outcome.text = ExperienceWords.text("cancel") if state == "CANCELLED" else ExperienceWords.text("craft_rejected")
		_set_status(_modal_outcome.text)
		_sync_craft_controls()
		return
	if state in ["IN_PROGRESS", "PENDING"] and _queue_entry_ready(job):
		# This contract is idempotent by immutable job ID and unique completion
		# receipt. Every retry first reconciles the same job via GET above.
		var result: Dictionary = await _craft_post(ApiRoutes.CRAFT_FINISH,
			{"queue_id": job_id, "operation_key": "craft-finish:%d" % job_id},
			PackedStringArray(["Idempotency-Key: craft-finish:%d" % job_id]))
		if not result.get("ok", false):
			_set_status(str(result.get("error", ExperienceWords.text("craft_pending"))))
	_modal_outcome.text = preload("res://scripts/arena/ArenaText.gd").text("recipe_creating")
	_following_craft_loading = false
	_sync_craft_controls()
