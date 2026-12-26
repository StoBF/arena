extends Control

const Hero3DScene := preload("res://scenes/presentation/Hero3D.tscn")
const ItemIconResolverScript := preload("res://scripts/warehouse/ItemIconResolver.gd")
const WarehouseSlotScript := preload("res://scripts/warehouse/WarehouseSlot.gd")
const EquipmentSlotScript := preload("res://scripts/warehouse/EquipmentSlot.gd")

const GRID_SLOT_COUNT := 100
const GRID_COLUMNS := 5
const HERO_SLOT_MIN := 6
const EQUIPMENT_SLOTS := [
	{"key": "helmet", "label": "Helmet"},
	{"key": "spacesuit", "label": "Chest / Spacesuit"},
	{"key": "gadget", "label": "Gloves / Gadget"},
	{"key": "implant", "label": "Pants / Implant"},
	{"key": "boots", "label": "Boots"},
	{"key": "utility_belt", "label": "Belt"},
	{"key": "artifact", "label": "Amulet / Artifact"},
	{"key": "weapon", "label": "Weapon"},
	{"key": "shield", "label": "Shield"},
]

var _icon_resolver: ItemIconResolverScript = ItemIconResolverScript.new()
var _heroes: Array[Dictionary] = []
var _selected_hero_id: int = 0
var _selected_hero: Dictionary = {}
var _inventory_slots: Array[Dictionary] = []
var _equipment_by_slot: Dictionary = {}
var _recipes: Array[Dictionary] = []
var _craft_queue: Array[Dictionary] = []
var _resource_entries: Array[Dictionary] = []
var _available_by_template_id: Dictionary = {}
var _available_by_resource_id: Dictionary = {}
var _available_by_resource_code: Dictionary = {}
var _current_filter: String = "all"
var _selected_recipe: Dictionary = {}
var _status_lines: Array[String] = []

var _hero_strip_row: HBoxContainer
var _hero_name_label: Label
var _hero_stats_label: Label
var _hero_model_root: Node3D
var _hero_preview_camera: Camera3D
var _hero_model_instance: Node3D
var _equipment_list: VBoxContainer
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


func _ready() -> void:
	_build_ui()
	await _load_initial_state()


func _exit_tree() -> void:
	if _hero_preview_camera != null and is_instance_valid(_hero_preview_camera):
		_hero_preview_camera.current = false


func _build_ui() -> void:
	theme = ThemeController.grid_theme
	_build_background()
	var root_margin: MarginContainer = MarginContainer.new()
	root_margin.name = "WarehouseMargin"
	root_margin.set_anchors_preset(Control.PRESET_FULL_RECT)
	root_margin.add_theme_constant_override("margin_left", 14)
	root_margin.add_theme_constant_override("margin_top", 14)
	root_margin.add_theme_constant_override("margin_right", 14)
	root_margin.add_theme_constant_override("margin_bottom", 14)
	add_child(root_margin)

	var root: VBoxContainer = VBoxContainer.new()
	root.name = "WarehouseRoot"
	root.add_theme_constant_override("separation", 12)
	root_margin.add_child(root)

	root.add_child(_build_top_bar())

	var main_row: HBoxContainer = HBoxContainer.new()
	main_row.name = "WarehouseMain"
	main_row.size_flags_vertical = Control.SIZE_EXPAND_FILL
	main_row.add_theme_constant_override("separation", 12)
	root.add_child(main_row)

	main_row.add_child(_build_equipment_panel())
	main_row.add_child(_build_storage_panel())
	main_row.add_child(_build_craft_panel())

	root.add_child(_build_details_panel())
	root.add_child(_build_hero_strip_panel())
	_build_recipe_modal()


func _build_background() -> void:
	var bg: ColorRect = ColorRect.new()
	bg.name = "WarehouseBackground"
	bg.set_anchors_preset(Control.PRESET_FULL_RECT)
	bg.color = Color(0.012, 0.016, 0.026, 1.0)
	add_child(bg)


func _build_top_bar() -> Control:
	var panel: PanelContainer = _panel("TopBar")
	panel.custom_minimum_size = Vector2(0.0, 52.0)
	var row: HBoxContainer = HBoxContainer.new()
	row.name = "TopBarRow"
	row.add_theme_constant_override("separation", 10)
	panel.add_child(row)

	var title: Label = _label("WAREHOUSE / WORKSHOP", 18, Color(0.82, 0.94, 1.0, 1.0))
	title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	row.add_child(title)

	_refresh_button = Button.new()
	_refresh_button.name = "RefreshButton"
	_refresh_button.text = "Refresh"
	_refresh_button.custom_minimum_size = Vector2(104.0, 36.0)
	_refresh_button.pressed.connect(_on_refresh_pressed)
	row.add_child(_refresh_button)

	var back_btn: Button = Button.new()
	back_btn.name = "BackButton"
	back_btn.text = "Back"
	back_btn.custom_minimum_size = Vector2(86.0, 36.0)
	back_btn.pressed.connect(_on_back_pressed)
	row.add_child(back_btn)
	return panel


func _build_hero_strip_panel() -> Control:
	var panel: PanelContainer = _panel("HeroIconBar")
	panel.custom_minimum_size = Vector2(0.0, 92.0)
	var margin: MarginContainer = _inner_margin()
	panel.add_child(margin)

	var box: VBoxContainer = VBoxContainer.new()
	box.name = "HeroIconBarBox"
	box.add_theme_constant_override("separation", 6)
	margin.add_child(box)

	var title: Label = _label("Heroes", 12, Color(0.66, 0.92, 1.0, 1.0))
	box.add_child(title)

	var scroll: ScrollContainer = ScrollContainer.new()
	scroll.name = "HeroIconScroll"
	scroll.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	scroll.custom_minimum_size = Vector2(0.0, 58.0)
	box.add_child(scroll)

	_hero_strip_row = HBoxContainer.new()
	_hero_strip_row.name = "HeroStripRow"
	_hero_strip_row.add_theme_constant_override("separation", 8)
	scroll.add_child(_hero_strip_row)

	return panel


func _build_equipment_panel() -> Control:
	var panel: PanelContainer = _panel("HeroEquipmentPanel")
	panel.custom_minimum_size = Vector2(330.0, 0.0)
	var margin: MarginContainer = _inner_margin()
	panel.add_child(margin)
	var box: VBoxContainer = VBoxContainer.new()
	box.name = "EquipmentBox"
	box.add_theme_constant_override("separation", 8)
	margin.add_child(box)

	box.add_child(_label("Selected Hero", 14, Color(0.66, 0.92, 1.0, 1.0)))
	box.add_child(_build_hero_preview())

	_hero_name_label = _label("No hero selected", 15, Color(0.94, 0.96, 1.0, 1.0))
	_hero_name_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	box.add_child(_hero_name_label)

	_hero_stats_label = _label("", 11, Color(0.72, 0.78, 0.86, 1.0))
	_hero_stats_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	box.add_child(_hero_stats_label)

	box.add_child(_label("Equipment", 14, Color(0.66, 0.92, 1.0, 1.0)))
	var scroll: ScrollContainer = ScrollContainer.new()
	scroll.name = "EquipmentScroll"
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	box.add_child(scroll)
	_equipment_list = VBoxContainer.new()
	_equipment_list.name = "EquipmentSlots"
	_equipment_list.add_theme_constant_override("separation", 6)
	scroll.add_child(_equipment_list)

	for slot_data: Dictionary in EQUIPMENT_SLOTS:
		var slot_node: EquipmentSlotScript = EquipmentSlotScript.new()
		var key: String = str(slot_data.get("key", ""))
		slot_node.name = "EquipmentSlot_%s" % key
		slot_node.setup(key, str(slot_data.get("label", key)), {}, _icon_resolver.icon_info("items", key))
		slot_node.drop_item.connect(_on_equipment_drop_item)
		slot_node.unequip_requested.connect(_on_unequip_requested)
		slot_node.selected.connect(_on_equipment_selected)
		_equipment_list.add_child(slot_node)
		_equipment_slot_nodes[key] = slot_node
	return panel


func _build_hero_preview() -> Control:
	var viewport_container: SubViewportContainer = SubViewportContainer.new()
	viewport_container.name = "HeroPreviewContainer"
	viewport_container.custom_minimum_size = Vector2(280.0, 170.0)
	viewport_container.stretch = true
	var viewport: SubViewport = SubViewport.new()
	viewport.name = "HeroPreviewViewport"
	viewport.size = Vector2i(280, 170)
	viewport.own_world_3d = true
	viewport.transparent_bg = true
	viewport.render_target_update_mode = SubViewport.UPDATE_ALWAYS
	viewport_container.add_child(viewport)

	_hero_preview_camera = Camera3D.new()
	_hero_preview_camera.name = "HeroPreviewCamera"
	_hero_preview_camera.position = Vector3(0.0, 1.3, 3.2)
	_hero_preview_camera.fov = 31.0
	_hero_preview_camera.current = true
	viewport.add_child(_hero_preview_camera)
	_hero_preview_camera.look_at(Vector3(0.0, 0.85, 0.0), Vector3.UP)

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
	panel.add_child(margin)
	var box: VBoxContainer = VBoxContainer.new()
	box.name = "StorageBox"
	box.add_theme_constant_override("separation", 8)
	margin.add_child(box)

	var header: HBoxContainer = HBoxContainer.new()
	header.add_theme_constant_override("separation", 8)
	box.add_child(header)
	var title: Label = _label("Warehouse Storage", 14, Color(0.66, 0.92, 1.0, 1.0))
	title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	header.add_child(title)

	_filter_option = OptionButton.new()
	_filter_option.name = "StorageFilter"
	_filter_option.custom_minimum_size = Vector2(180.0, 32.0)
	_filter_option.add_item("All")
	_filter_option.add_item("Equipment")
	_filter_option.add_item("Resources")
	_filter_option.add_item("Recipes / Materials")
	_filter_option.item_selected.connect(_on_filter_selected)
	header.add_child(_filter_option)

	var scroll: ScrollContainer = ScrollContainer.new()
	scroll.name = "StorageScroll"
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	box.add_child(scroll)

	_grid = GridContainer.new()
	_grid.name = "StorageGrid"
	_grid.columns = GRID_COLUMNS
	_grid.add_theme_constant_override("h_separation", 6)
	_grid.add_theme_constant_override("v_separation", 6)
	scroll.add_child(_grid)
	return panel


func _build_craft_panel() -> Control:
	var panel: PanelContainer = _panel("CraftPanel")
	panel.custom_minimum_size = Vector2(360.0, 0.0)
	var margin: MarginContainer = _inner_margin()
	panel.add_child(margin)
	var box: VBoxContainer = VBoxContainer.new()
	box.name = "CraftBox"
	box.add_theme_constant_override("separation", 8)
	margin.add_child(box)

	box.add_child(_label("Crafting", 14, Color(0.66, 0.92, 1.0, 1.0)))
	_recipe_search = LineEdit.new()
	_recipe_search.name = "RecipeSearch"
	_recipe_search.placeholder_text = "Search recipes..."
	_recipe_search.text_changed.connect(_on_recipe_search_changed)
	box.add_child(_recipe_search)

	_recipe_list = ItemList.new()
	_recipe_list.name = "RecipeList"
	_recipe_list.custom_minimum_size = Vector2(0.0, 210.0)
	_recipe_list.item_selected.connect(_on_recipe_selected)
	box.add_child(_recipe_list)

	_recipe_detail_label = RichTextLabel.new()
	_recipe_detail_label.name = "RecipeDetailPreview"
	_recipe_detail_label.custom_minimum_size = Vector2(0.0, 86.0)
	_recipe_detail_label.bbcode_enabled = true
	_recipe_detail_label.fit_content = true
	box.add_child(_recipe_detail_label)

	var queue_header: HBoxContainer = HBoxContainer.new()
	queue_header.add_theme_constant_override("separation", 8)
	box.add_child(queue_header)
	var queue_title: Label = _label("Craft Queue", 14, Color(0.66, 0.92, 1.0, 1.0))
	queue_title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	queue_header.add_child(queue_title)
	var refresh_queue_btn: Button = Button.new()
	refresh_queue_btn.text = "Refresh Queue"
	refresh_queue_btn.pressed.connect(_on_refresh_queue_pressed)
	queue_header.add_child(refresh_queue_btn)

	var queue_scroll: ScrollContainer = ScrollContainer.new()
	queue_scroll.name = "QueueScroll"
	queue_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	box.add_child(queue_scroll)
	_queue_list = VBoxContainer.new()
	_queue_list.name = "QueueList"
	_queue_list.add_theme_constant_override("separation", 6)
	queue_scroll.add_child(_queue_list)
	return panel


func _build_details_panel() -> Control:
	var panel: PanelContainer = _panel("DetailsPanel")
	panel.custom_minimum_size = Vector2(0.0, 128.0)
	var margin: MarginContainer = _inner_margin()
	panel.add_child(margin)
	_details_label = RichTextLabel.new()
	_details_label.name = "DetailsLog"
	_details_label.bbcode_enabled = true
	_details_label.fit_content = false
	margin.add_child(_details_label)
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
	_modal_title = _label("Recipe", 17, Color(0.92, 0.96, 1.0, 1.0))
	_modal_title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	row.add_child(_modal_title)

	_modal_content = RichTextLabel.new()
	_modal_content.name = "RecipeModalContent"
	_modal_content.bbcode_enabled = true
	_modal_content.custom_minimum_size = Vector2(0.0, 115.0)
	box.add_child(_modal_content)

	box.add_child(_label("Required Resources", 13, Color(0.66, 0.92, 1.0, 1.0)))
	var requirement_scroll: ScrollContainer = ScrollContainer.new()
	requirement_scroll.name = "RecipeRequirementScroll"
	requirement_scroll.custom_minimum_size = Vector2(0.0, 190.0)
	requirement_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	box.add_child(requirement_scroll)
	_modal_requirements_list = VBoxContainer.new()
	_modal_requirements_list.name = "RecipeRequirements"
	_modal_requirements_list.add_theme_constant_override("separation", 6)
	requirement_scroll.add_child(_modal_requirements_list)

	var button_row: HBoxContainer = HBoxContainer.new()
	button_row.alignment = BoxContainer.ALIGNMENT_END
	button_row.add_theme_constant_override("separation", 8)
	box.add_child(button_row)
	_modal_start_button = Button.new()
	_modal_start_button.text = "Start Craft"
	_modal_start_button.custom_minimum_size = Vector2(130.0, 38.0)
	_modal_start_button.pressed.connect(_on_modal_start_craft)
	button_row.add_child(_modal_start_button)
	var close_btn: Button = Button.new()
	close_btn.text = "Close"
	close_btn.custom_minimum_size = Vector2(96.0, 38.0)
	close_btn.pressed.connect(_hide_recipe_modal)
	button_row.add_child(close_btn)


func _load_initial_state() -> void:
	_set_status("Loading warehouse...")
	await _load_heroes()
	if _selected_hero_id <= 0 and not _heroes.is_empty():
		_selected_hero_id = int(_heroes[0].get("id", 0))
		AppState.set_active_hero_id(_selected_hero_id)
	_render_hero_strip()
	await _refresh_all()


func _load_heroes() -> void:
	var result: Dictionary = await NetworkManager.get_json(ApiRoutes.HEROES + "?limit=100&offset=0")
	if not result.get("ok", false):
		_set_status("Failed to load heroes: %s" % str(result.get("error", "unknown")))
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
	_refresh_button.disabled = true
	if _selected_hero_id <= 0:
		_set_empty_hero_state()
		_equipment_by_slot.clear()
		await _load_inventory()
		await _load_recipes()
		await _load_craft_queue()
		_render_hero_strip()
		_render_equipment()
		_render_storage_grid()
		_render_recipe_list()
		_render_craft_queue()
		_refresh_button.disabled = false
		_set_status("Warehouse refreshed. Select a hero to manage equipment.")
		return
	await _load_selected_hero()
	await _load_inventory()
	await _load_equipment()
	await _load_recipes()
	await _load_craft_queue()
	_render_everything()
	_refresh_button.disabled = false
	_set_status("Warehouse refreshed.")


func _load_selected_hero() -> void:
	var result: Dictionary = await NetworkManager.get_json(ApiRoutes.HEROES_BY_ID % _selected_hero_id)
	if not result.get("ok", false):
		_set_status("Failed to load selected hero: %s" % str(result.get("error", "unknown")))
		_selected_hero = {}
		return
	_selected_hero = _strip_http_meta(result)
	AppState.set_active_hero_id(_selected_hero_id)


func _load_inventory() -> void:
	var result: Dictionary = await NetworkManager.get_json(ApiRoutes.INVENTORY_GRID)
	if not result.get("ok", false):
		_set_status("Failed to load inventory grid: %s" % str(result.get("error", "unknown")))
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
	_append_resource_entries_to_empty_slots()
	_rebuild_available_resource_maps()


func _load_resource_inventory() -> void:
	_resource_entries.clear()
	var result: Dictionary = await NetworkManager.get_json(ApiRoutes.RESOURCES_MY)
	if not result.get("ok", false):
		print("[Warehouse] resource_payload_parse failed error=%s" % str(result.get("error", "unknown")))
		return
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


func _append_resource_entries_to_empty_slots() -> void:
	if _resource_entries.is_empty():
		return
	var inserted: int = 0
	var next_slot_index: int = 0
	for resource: Dictionary in _resource_entries:
		next_slot_index = _next_empty_inventory_slot(next_slot_index)
		if next_slot_index < 0:
			print("[Warehouse] resource_grid_display no_empty_slots remaining_resource=%s" % str(resource.get("code", resource.get("resource_id", "?"))))
			break
		_inventory_slots[next_slot_index] = {
			"slot_index": next_slot_index,
			"item": _resource_entry_to_grid_item(resource),
		}
		inserted += 1
		next_slot_index += 1
	print("[Warehouse] resource_grid_display inserted=%d total_resources=%d" % [inserted, _resource_entries.size()])


func _next_empty_inventory_slot(start_index: int) -> int:
	for i: int in range(max(0, start_index), GRID_SLOT_COUNT):
		if i >= _inventory_slots.size():
			return -1
		var slot: Dictionary = _inventory_slots[i]
		var item: Dictionary = _as_dictionary(slot.get("item", {}))
		if item.is_empty():
			return i
	return -1


func _resource_entry_to_grid_item(resource: Dictionary) -> Dictionary:
	var resource_id: int = int(resource.get("id", resource.get("resource_id", 0)))
	var code: String = str(resource.get("code", "resource_%d" % resource_id))
	var name: String = str(resource.get("name", code.capitalize()))
	var quantity: int = int(resource.get("quantity", 0))
	return {
		"id": 0,
		"resource_id": resource_id,
		"stack_qty": quantity,
		"synthetic_resource": true,
		"template": {
			"id": 0,
			"resource_id": resource_id,
			"code": code,
			"name": name,
			"description": "Warehouse resource balance",
			"type": "resource",
			"slot_type": "",
		},
	}


func _load_equipment() -> void:
	var result: Dictionary = await NetworkManager.get_json(ApiRoutes.EQUIPMENT_HERO % _selected_hero_id)
	if not result.get("ok", false):
		_set_status("Failed to load hero equipment: %s" % str(result.get("error", "unknown")))
		return
	_equipment_by_slot.clear()
	var rows: Array = _as_array(result.get("items", []))
	for raw_equipment in rows:
		if raw_equipment is Dictionary:
			var equipment: Dictionary = raw_equipment as Dictionary
			_equipment_by_slot[str(equipment.get("slot", ""))] = equipment


func _load_recipes() -> void:
	var result: Dictionary = await NetworkManager.get_json(ApiRoutes.CRAFT_RECIPES)
	if not result.get("ok", false):
		_set_status("Failed to load craft recipes: %s" % str(result.get("error", "unknown")))
		return
	_recipes.clear()
	for raw_recipe in _as_array(result.get("items", [])):
		if raw_recipe is Dictionary:
			_recipes.append(raw_recipe as Dictionary)


func _load_craft_queue() -> void:
	var result: Dictionary = await NetworkManager.get_json(ApiRoutes.CRAFT_QUEUE)
	if not result.get("ok", false):
		_set_status("Failed to load craft queue: %s" % str(result.get("error", "unknown")))
		return
	_craft_queue.clear()
	for raw_entry in _as_array(result.get("items", [])):
		if raw_entry is Dictionary:
			_craft_queue.append(raw_entry as Dictionary)


func _render_everything() -> void:
	_render_hero_strip()
	_render_hero_panel()
	_render_equipment()
	_render_storage_grid()
	_render_recipe_list()
	_render_craft_queue()
	_render_details()


func _render_hero_strip() -> void:
	if _hero_strip_row == null:
		return
	_clear_children(_hero_strip_row)
	if _heroes.is_empty():
		var empty_label: Label = _label("No heroes available. Create or restore a hero first.", 11, Color(0.70, 0.76, 0.84, 1.0))
		empty_label.name = "EmptyHeroStripLabel"
		_hero_strip_row.add_child(empty_label)
		return
	for hero: Dictionary in _heroes:
		var hero_id: int = int(hero.get("id", 0))
		if hero_id <= 0:
			continue
		var button: Button = Button.new()
		button.name = "HeroIcon_%d" % hero_id
		button.custom_minimum_size = Vector2(116.0, 52.0)
		button.text = "%s\n%s" % [_short_hero_name(hero), _role_text(hero)]
		button.tooltip_text = "%s | %s | Gen %d" % [
			str(hero.get("name", "Hero")),
			_role_text(hero),
			int(hero.get("hero_generation_level", 1)),
		]
		button.set_meta("hero_id", hero_id)
		button.pressed.connect(_on_hero_strip_clicked.bind(hero_id))
		_hero_strip_row.add_child(button)
	var filler_count: int = max(0, HERO_SLOT_MIN - _hero_strip_row.get_child_count())
	for i: int in range(filler_count):
		var filler: Button = Button.new()
		filler.name = "HeroIconEmpty_%d" % i
		filler.text = "+"
		filler.disabled = true
		filler.custom_minimum_size = Vector2(116.0, 52.0)
		_hero_strip_row.add_child(filler)
	_highlight_hero_strip_button(_selected_hero_id)


func _highlight_hero_strip_button(active_id: int) -> void:
	if _hero_strip_row == null:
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
	_hero_name_label.text = "%s | %s | Gen %d" % [
		str(_selected_hero.get("name", "Hero")),
		_role_text(_selected_hero),
		int(_selected_hero.get("hero_generation_level", 1)),
	]
	_hero_stats_label.text = "%s\n%s" % [
		_hero_hp_text(_selected_hero),
		_hero_core_stats_text(_selected_hero),
	]
	_render_hero_model()


func _render_hero_model() -> void:
	if _hero_model_root == null:
		return
	if _hero_model_instance != null and is_instance_valid(_hero_model_instance):
		_hero_model_instance.queue_free()
		_hero_model_instance = null
	_hero_model_instance = Hero3DScene.instantiate() as Node3D
	if _hero_model_instance == null:
		return
	_hero_model_root.add_child(_hero_model_instance)
	if _hero_model_instance.has_method("configure_from_hero"):
		_hero_model_instance.call("configure_from_hero", _selected_hero)
	if _hero_model_instance.has_method("play_action"):
		_hero_model_instance.call("play_action", "idle")


func _render_equipment() -> void:
	for slot_data: Dictionary in EQUIPMENT_SLOTS:
		var slot_key: String = str(slot_data.get("key", ""))
		var slot_node: EquipmentSlotScript = _equipment_slot_nodes.get(slot_key, null) as EquipmentSlotScript
		if slot_node == null:
			continue
		var equipment: Dictionary = _as_dictionary(_equipment_by_slot.get(slot_key, {}))
		var icon_info: Dictionary = _equipment_icon_info(slot_key, equipment)
		slot_node.setup(slot_key, str(slot_data.get("label", slot_key)), equipment, icon_info)


func _render_storage_grid() -> void:
	if _grid == null:
		return
	_clear_children(_grid)
	for i: int in range(GRID_SLOT_COUNT):
		var slot: Dictionary = _inventory_slots[i] if i < _inventory_slots.size() else {"slot_index": i, "item": {}}
		var item: Dictionary = _as_dictionary(slot.get("item", {}))
		var filtered_out: bool = not item.is_empty() and not _item_matches_filter(item, _current_filter)
		var icon_info: Dictionary = _icon_resolver.item_icon_info(item) if not item.is_empty() else _icon_resolver.icon_info("items", "empty")
		var slot_node: WarehouseSlotScript = WarehouseSlotScript.new()
		slot_node.name = "StorageSlot_%02d" % i
		slot_node.setup(i, item, icon_info, filtered_out)
		slot_node.selected.connect(_on_storage_slot_selected)
		_grid.add_child(slot_node)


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
		var suffix: String = "ready" if can_start else "missing materials"
		_recipe_list.add_item("%s | grade %d | %s" % [
			recipe_name,
			int(recipe.get("grade", 0)),
			suffix,
		])
		var idx: int = _recipe_list.get_item_count() - 1
		_recipe_list.set_item_metadata(idx, int(recipe.get("id", 0)))
		_recipe_list.set_item_tooltip(idx, _recipe_tooltip(recipe))
		if not can_start:
			_recipe_list.set_item_custom_fg_color(idx, Color(0.72, 0.72, 0.78, 1.0))


func _render_craft_queue() -> void:
	if _queue_list == null:
		return
	_clear_children(_queue_list)
	if _craft_queue.is_empty():
		_queue_list.add_child(_label("Queue is empty.", 11, Color(0.68, 0.73, 0.80, 1.0)))
		return
	for entry: Dictionary in _craft_queue:
		_queue_list.add_child(_queue_entry_node(entry))


func _render_details() -> void:
	if _details_label == null:
		return
	var text: String = ""
	for line: String in _status_lines:
		text += "[color=#9fb6c8]%s[/color]\n" % line
	_details_label.text = text


func _set_empty_hero_state() -> void:
	_hero_name_label.text = "Select a hero"
	_hero_stats_label.text = "No active hero selected. Select a hero from the bottom hero bar."
	if _hero_model_instance != null and is_instance_valid(_hero_model_instance):
		_hero_model_instance.queue_free()
		_hero_model_instance = null


func _queue_entry_node(entry: Dictionary) -> Control:
	var panel: PanelContainer = _panel("QueueEntry_%d" % int(entry.get("id", 0)))
	var row: HBoxContainer = HBoxContainer.new()
	row.add_theme_constant_override("separation", 8)
	panel.add_child(row)
	var recipe: Dictionary = _recipe_by_id(int(entry.get("recipe_id", 0)))
	var ready: bool = _queue_entry_ready(entry)
	var label: Label = _label("%s\nReady: %s" % [
		str(recipe.get("name", "Recipe #%d" % int(entry.get("recipe_id", 0)))),
		"now" if ready else str(entry.get("ready_at", "?")),
	], 10, Color(0.86, 0.89, 0.94, 1.0))
	label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	row.add_child(label)
	var finish_btn: Button = Button.new()
	finish_btn.text = "Finish Craft" if ready else "Not Ready"
	finish_btn.disabled = not ready
	finish_btn.pressed.connect(_on_finish_craft_pressed.bind(int(entry.get("id", 0))))
	row.add_child(finish_btn)
	return panel


func _show_recipe_modal(recipe: Dictionary) -> void:
	_selected_recipe = recipe.duplicate(true)
	_modal_title.text = str(recipe.get("name", "Recipe"))
	_clear_children(_modal_icon_root)
	_add_icon_to(_modal_icon_root, _recipe_result_icon_info(recipe))
	_modal_content.text = _recipe_modal_text(recipe)
	_render_modal_requirements(recipe)
	_modal_start_button.disabled = not _recipe_can_start(recipe)
	_modal_start_button.tooltip_text = "Missing required resources." if _modal_start_button.disabled else "Start this craft on the server."
	_modal_overlay.visible = true


func _hide_recipe_modal() -> void:
	_modal_overlay.visible = false
	_selected_recipe = {}


func _recipe_modal_text(recipe: Dictionary) -> String:
	var result_item: Dictionary = _as_dictionary(recipe.get("result_item", {}))
	var result_name: String = str(result_item.get("name", "Item #%d" % int(recipe.get("result_item_id", 0))))
	var lines: Array[String] = []
	lines.append("[b]Result:[/b] %s" % result_name)
	lines.append("[b]Duration:[/b] %ds" % int(recipe.get("craft_time_sec", 0)))
	lines.append("[b]Grade:[/b] %d" % int(recipe.get("grade", 0)))
	var requirement_count: int = _as_array(recipe.get("resources", [])).size()
	lines.append("[b]Requirements:[/b] %d resource type%s" % [
		requirement_count,
		"" if requirement_count == 1 else "s",
	])
	return "\n".join(lines)


func _render_modal_requirements(recipe: Dictionary) -> void:
	if _modal_requirements_list == null:
		return
	_clear_children(_modal_requirements_list)
	var requirements: Array = _as_array(recipe.get("resources", []))
	if requirements.is_empty():
		_modal_requirements_list.add_child(_label("No resource requirements listed by backend.", 11, Color(0.70, 0.76, 0.84, 1.0)))
		return
	for requirement in _as_array(recipe.get("resources", [])):
		if not (requirement is Dictionary):
			continue
		var req: Dictionary = requirement as Dictionary
		var required_qty: int = int(req.get("quantity", 0))
		var available_qty: int = _available_quantity_for_requirement(req)
		var enough: bool = available_qty >= required_qty
		_modal_requirements_list.add_child(_requirement_row(req, required_qty, available_qty, enough))


func _requirement_row(requirement: Dictionary, required_qty: int, available_qty: int, enough: bool) -> Control:
	var panel: PanelContainer = _panel("RequirementRow")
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
	label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	row.add_child(label)
	return panel


func _recipe_tooltip(recipe: Dictionary) -> String:
	var result_item: Dictionary = _as_dictionary(recipe.get("result_item", {}))
	var result_name: String = str(result_item.get("name", "Item #%d" % int(recipe.get("result_item_id", 0))))
	return "%s\nResult: %s\nDuration: %ds" % [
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


func _recipe_can_start(recipe: Dictionary) -> bool:
	for requirement in _as_array(recipe.get("resources", [])):
		if not (requirement is Dictionary):
			continue
		var req: Dictionary = requirement as Dictionary
		if _available_quantity_for_requirement(req) < int(req.get("quantity", 0)):
			return false
	return true


func _available_quantity_for_requirement(requirement: Dictionary) -> int:
	var item_template_id: int = int(requirement.get("item_template_id", 0))
	if item_template_id > 0:
		return int(_available_by_template_id.get(item_template_id, 0))
	var resource_id: int = int(requirement.get("resource_id", 0))
	if resource_id > 0 and _available_by_resource_id.has(resource_id):
		return int(_available_by_resource_id.get(resource_id, 0))
	var resource: Dictionary = _as_dictionary(requirement.get("resource", {}))
	var resource_code: String = str(resource.get("code", requirement.get("resource_code", ""))).strip_edges()
	if resource_code != "" and _available_by_resource_code.has(resource_code):
		return int(_available_by_resource_code.get(resource_code, 0))
	return int(_available_by_template_id.get(resource_id, 0))


func _requirement_name(requirement: Dictionary) -> String:
	var item_template: Dictionary = _as_dictionary(requirement.get("item_template", {}))
	if not item_template.is_empty():
		return str(item_template.get("name", "Item #%d" % int(requirement.get("item_template_id", 0))))
	var resource: Dictionary = _as_dictionary(requirement.get("resource", {}))
	if not resource.is_empty():
		return str(resource.get("name", resource.get("code", "Resource #%d" % int(requirement.get("resource_id", 0)))))
	return "Resource #%d" % int(requirement.get("resource_id", 0))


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
	var item_candidate: Variant = equipment.get("item", {})
	if item_candidate is Dictionary:
		return item_candidate as Dictionary
	var instance_candidate: Variant = equipment.get("item_instance", {})
	if instance_candidate is Dictionary:
		var instance: Dictionary = instance_candidate as Dictionary
		return _as_dictionary(instance.get("template", {}))
	return {}


func _rebuild_available_resource_maps() -> void:
	_available_by_template_id.clear()
	_available_by_resource_id.clear()
	_available_by_resource_code.clear()
	var occupied_slots: int = 0
	for slot: Dictionary in _inventory_slots:
		var item: Dictionary = _as_dictionary(slot.get("item", {}))
		if item.is_empty():
			continue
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
			return item_type in ["equipment", "artifact", "weapon", "armor", "helmet"] or slot_type in _supported_slot_keys()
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
	AppState.set_active_hero_id(hero_id)
	_set_status("Selected hero #%d." % hero_id)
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
	await _load_craft_queue()
	_render_craft_queue()
	_set_status("Craft queue refreshed.")


func _on_storage_slot_selected(slot_index: int, item: Dictionary) -> void:
	if item.is_empty():
		_set_status("Storage slot #%d is empty." % slot_index)
		return
	var template: Dictionary = _as_dictionary(item.get("template", {}))
	var details: Array[String] = []
	details.append("[b]%s[/b]" % str(template.get("name", "Item")))
	if bool(item.get("synthetic_resource", false)):
		details.append("Slot #%d | Resource #%d | Qty %d" % [
			slot_index,
			int(item.get("resource_id", 0)),
			int(item.get("stack_qty", 1)),
		])
	else:
		details.append("Slot #%d | Instance #%d | Qty %d" % [
			slot_index,
			int(item.get("id", 0)),
			int(item.get("stack_qty", 1)),
		])
	details.append("Type: %s | Equip slot: %s" % [
		str(template.get("type", "?")),
		str(template.get("slot_type", "?")),
	])
	details.append(_bonus_text(template))
	_details_label.text = "\n".join(details)


func _on_equipment_selected(slot_key: String, equipment: Dictionary) -> void:
	if equipment.is_empty():
		_set_status("%s is empty." % slot_key)
		return
	var template: Dictionary = _equipment_template(equipment)
	_details_label.text = "[b]%s[/b]\nEquipped slot: %s\n%s" % [
		str(template.get("name", "Item #%d" % int(equipment.get("item_id", 0)))),
		slot_key,
		_bonus_text(template),
	]


func _on_equipment_drop_item(slot_key: String, drag_data: Dictionary) -> void:
	var item: Dictionary = _as_dictionary(drag_data.get("item", {}))
	if item.is_empty():
		_set_status("Invalid drag data. Item returned to storage.")
		return
	if not _is_equipment_item(item):
		_set_status("Cannot equip this item: resources, materials and recipes are not equipment.")
		return
	var item_slot: String = _item_slot_type(item)
	if item_slot != slot_key:
		_set_status("Invalid target: item slot '%s' cannot be equipped to '%s'." % [item_slot, slot_key])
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


func _equip_item_instance(slot_key: String, item: Dictionary) -> void:
	if _selected_hero_id <= 0:
		_set_status("Select a hero before equipping items.")
		return
	var item_instance_id: int = int(item.get("id", 0))
	if item_instance_id <= 0:
		_set_status("Cannot equip item: missing item instance id.")
		return
	_set_status("Equipping item instance #%d to %s..." % [item_instance_id, slot_key])
	var result: Dictionary = await NetworkManager.post_json(ApiRoutes.EQUIPMENT_EQUIP, {
		"hero_id": _selected_hero_id,
		"item_instance_id": item_instance_id,
		"slot": slot_key,
	})
	if not result.get("ok", false):
		_set_status("Equip failed: %s" % str(result.get("error", "server rejected equip")))
		await _refresh_all()
		return
	_set_status("Item equipped.")
	await _refresh_after_mutation()


func _unequip_slot(slot_key: String) -> void:
	if _selected_hero_id <= 0:
		return
	_set_status("Unequipping %s..." % slot_key)
	var result: Dictionary = await NetworkManager.post_json(ApiRoutes.EQUIPMENT_UNEQUIP, {
		"hero_id": _selected_hero_id,
		"slot": slot_key,
	})
	if not result.get("ok", false):
		_set_status("Unequip failed: %s" % str(result.get("error", "server rejected unequip")))
		await _refresh_all()
		return
	_set_status("Item unequipped.")
	await _refresh_after_mutation()


func _start_craft(recipe: Dictionary) -> void:
	if not _recipe_can_start(recipe):
		_set_status("Cannot start craft: required resources are missing.")
		return
	var recipe_id: int = int(recipe.get("id", 0))
	_set_status("Starting craft recipe #%d..." % recipe_id)
	var result: Dictionary = await NetworkManager.post_json(ApiRoutes.CRAFT_START, {"recipe_id": recipe_id})
	if not result.get("ok", false):
		_set_status("Start craft failed: %s" % str(result.get("error", "server rejected craft")))
		await _refresh_all()
		return
	_hide_recipe_modal()
	_set_status("Craft started.")
	await _refresh_after_mutation()


func _finish_craft(queue_id: int) -> void:
	if queue_id <= 0:
		return
	_set_status("Finishing craft queue #%d..." % queue_id)
	var result: Dictionary = await NetworkManager.post_json(ApiRoutes.CRAFT_FINISH, {"queue_id": queue_id})
	if not result.get("ok", false):
		_set_status("Finish craft failed: %s" % str(result.get("error", "server rejected finish")))
		await _refresh_all()
		return
	_set_status("Craft finished. Result added to storage.")
	await _refresh_after_mutation()


func _refresh_after_mutation() -> void:
	await _load_selected_hero()
	await _load_inventory()
	await _load_equipment()
	await _load_craft_queue()
	_render_everything()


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
	var current_hp: int = int(hero.get("current_hp", 0))
	var max_hp: int = int(hero.get("max_hp_override", derived.get("max_hp", current_hp)))
	return "HP %d / %d" % [current_hp, max_hp]


func _hero_core_stats_text(hero: Dictionary) -> String:
	var stats: Dictionary = _as_dictionary(hero.get("stats", {}))
	if stats.is_empty():
		return "Core stats unavailable"
	return "HLT %d | STA %d | DEF %d | SPD %d | AGI %d | WIL %d" % [
		int(stats.get("health", 0)),
		int(stats.get("stamina", 0)),
		int(stats.get("defense", 0)),
		int(stats.get("speed", 0)),
		int(stats.get("agility", 0)),
		int(stats.get("willpower", 0)),
	]


func _bonus_text(template: Dictionary) -> String:
	var parts: Array[String] = []
	for key: String in ["bonus_health", "bonus_defense", "bonus_speed", "bonus_agility", "bonus_luck", "bonus_strength", "bonus_endurance", "bonus_intelligence"]:
		var value: int = int(template.get(key, 0))
		if value != 0:
			parts.append("%s %+d" % [key.replace("bonus_", "").to_upper(), value])
	return "Bonuses: %s" % ", ".join(parts) if not parts.is_empty() else "No stat bonuses"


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
	var stamp: String = Time.get_time_string_from_system()
	_status_lines.append("[%s] %s" % [stamp, message])
	while _status_lines.size() > 7:
		_status_lines.pop_front()
	print("[Warehouse] %s" % message)
	_render_details()


func _panel(node_name: String) -> PanelContainer:
	var panel: PanelContainer = PanelContainer.new()
	panel.name = node_name
	panel.add_theme_stylebox_override("panel", _panel_style())
	return panel


func _inner_margin() -> MarginContainer:
	var margin: MarginContainer = MarginContainer.new()
	margin.add_theme_constant_override("margin_left", 10)
	margin.add_theme_constant_override("margin_top", 10)
	margin.add_theme_constant_override("margin_right", 10)
	margin.add_theme_constant_override("margin_bottom", 10)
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
