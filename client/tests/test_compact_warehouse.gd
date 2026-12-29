extends Node
## Presentation boundaries only: canonical positions and physical IDs stay unchanged.
const Warehouse := preload("res://scenes/warehouse/WarehouseScene.gd")
const Slot := preload("res://scripts/warehouse/WarehouseSlot.gd")
const Words := preload("res://scripts/ui/experience/ExperienceText.gd")

class Fixture extends "res://scenes/warehouse/WarehouseScene.gd":
	func _ready() -> void:
		pass
	func _render_hero_model() -> void:
		pass

var checks := 0
var failures: Array[String] = []

func _ready() -> void:
	call_deferred("_run")

func _check(condition: bool, label: String) -> void:
	checks += 1
	if not condition:
		failures.append(label)
		push_error(label)

func _item(identity: int, type := "equipment", quantity := 1) -> Dictionary:
	return {"id": identity, "owner_user_id": 71, "version": 9, "location_type": "WAREHOUSE", "stack_qty": quantity, "template": {"id": 2, "name": "Full authored item name", "type": type, "slot_type": "helmet", "bonus_defense": 3}}

func _inventory(scene: Fixture, count: int) -> void:
	scene._inventory_slots.clear()
	for index in range(100):
		scene._inventory_slots.append({"slot_index": index, "item": _item(1000 + index) if index < count else {}})
	scene._current_filter = "all"
	scene._render_storage_grid()

func _layout() -> void:
	for frame in range(4):
		await get_tree().process_frame

func _click_recipe_item(list: ItemList, index: int) -> void:
	var rect := list.get_item_rect(index)
	var point := list.global_position + rect.position + Vector2(8, rect.size.y * 0.5)
	var motion := InputEventMouseMotion.new()
	motion.position = point
	motion.global_position = point
	Input.parse_input_event(motion)
	for pressed: bool in [true, false]:
		var click := InputEventMouseButton.new()
		click.button_index = MOUSE_BUTTON_LEFT
		click.pressed = pressed
		click.position = point
		click.global_position = point
		Input.parse_input_event(click)
		await get_tree().process_frame


func _run() -> void:
	get_tree().root.size = Vector2i(1366, 768)
	var scene := Fixture.new()
	get_tree().root.add_child(scene)
	scene.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	scene._build_ui()
	scene._heroes = []
	for index in range(5):
		scene._heroes.append({"id": index + 1, "name": "Hero " + str(index), "primary_role": "VANGUARD", "hero_generation_level": 1})
	scene._render_hero_strip()
	scene._recipes = [{"id": 1, "name": "Recipe one", "resources": []}, {"id": 2, "name": "Recipe two", "resources": []}]
	scene._render_recipe_list()
	scene._render_details()
	scene._sync_equipment_controls()
	scene._render_craft_queue()
	_inventory(scene, 0)
	await _layout()
	_check(scene.find_child("CraftPanel", true, false).size.y < 260, "small recipe catalog keeps natural compact panel extent")
	_check(scene.find_child("DetailsPanel", true, false).size.y < 100, "no selection creates only compact contextual hint")
	_check(not scene._queue_section.visible, "empty craft queue reserves no visible section")
	_check(not scene._equip_selected_button.visible and not scene._disenchant_button.visible and not scene._list_selected_item_button.visible, "empty item context has no inactive action cards")
	scene._craft_queue = [{"id": 1, "recipe_id": 1, "status": "IN_PROGRESS", "completes_at": "2099-01-01T00:00:00"}]
	scene._render_craft_queue()
	await _layout()
	_check(scene._queue_section.visible and scene._queue_list.get_child_count() == 1, "accepted legacy task remains accessible in compact context")
	scene._craft_queue.clear()
	scene._render_craft_queue()
	await _layout()
	scene._render_storage_grid()
	await _layout()
	await _click_recipe_item(scene._recipe_list, 0)
	await _layout()
	_check(scene._modal_overlay.visible and int(scene._selected_recipe.get("id", 0)) == 1, "synthetic viewport first recipe click opens existing widget")
	scene._hide_recipe_modal()
	get_tree().root.size = Vector2i(1920, 1080)
	await _layout()
	await _click_recipe_item(scene._recipe_list, 0)
	await _layout()
	_check(scene._modal_overlay.visible and int(scene._selected_recipe.get("id", 0)) == 1, "synthetic viewport reselect after close and resize reopens same recipe widget")
	scene._hide_recipe_modal()
	# A 1366x768 game window without its 120px command deck, which this fixture lacks.
	get_tree().root.size = Vector2i(1366, 648)
	await _layout()
	scene._render_storage_grid()
	await _layout()
	var capacity: int = scene._storage_visible_capacity
	_check(capacity > 1 and capacity < 100, "target viewport supplies a real physical-cell scroll boundary below canonical capacity")
	for count in [0, 1, capacity - 1, capacity, capacity + 1, 100]:
		_inventory(scene, count)
		await _layout()
		_check(scene._storage_occupied_count == count, "N counts occupied instances, N=" + str(count))
		var bar: VScrollBar = scene._storage_scroll.get_v_scroll_bar()
		_check(bar.visible, "all100 physical cells remain reachable by vertical scroll, N=" + str(count))
		_check(not scene._storage_scroll.get_h_scroll_bar().visible, "no horizontal storage bar, N=" + str(count))
		_check(scene._grid.get_child_count() == 100, "all100 canonical physical slots stay rendered")
		var visible_items := 0
		for cell: Node in scene._grid.get_children():
			if not cell.item.is_empty():
				visible_items += 1
			else:
				_check(cell.tooltip_text.is_empty() and cell._qty_label.text.is_empty() and cell._name_label.text.is_empty() and not cell._placeholder.visible and not cell._icon_texture.visible and not cell._initials_label.visible, "empty cell is entirely blank")
		_check(visible_items == count, "every occupied item remains reachable in projection")
	_inventory(scene, 0)
	scene._inventory_slots[99].item = _item(9099, "material", 999)
	scene._render_storage_grid()
	await _layout()
	var last: Variant = scene._grid.get_child(99)
	_check(last.slot_index == 99 and last.item.id == 9099 and last.item.version == 9, "single high canonical position stays in its saved visible cell99 with unchanged ID/version")
	_check(last._qty_label.text == "999" and last._name_label.text.is_empty() and last.tooltip_text.contains("Full authored item name"), "quantity999 counts one, full name is tooltip only")
	_check(scene._storage_scroll.get_v_scroll_bar().visible, "physical100-cell capacity remains scrollable for a sparse high item")
	var blank: Variant = scene._grid.get_child(0)
	_check(not blank._can_drop_data(Vector2.ZERO, {"kind": "inventory_item", "slot_index": 99, "item": last.item}), "unknown inventory state disables drop targets")
	scene._equipment_state_known = true
	scene._sync_equipment_controls()
	_check(blank.slot_index == 0 and blank._can_drop_data(Vector2.ZERO, {"kind": "inventory_item", "slot_index": 99, "item": last.item}), "blank drop target maps to actual free canonical position")
	scene._current_filter = "equipment"
	scene._render_storage_grid()
	await _layout()
	_check(scene._storage_occupied_count == 0 and scene._storage_scroll.get_v_scroll_bar().visible, "filter recomputes matching N while retaining physical-cell scroll access")
	for cell: Node in scene._grid.get_children():
		if cell.slot_index == 99:
			_check(cell.filtered_out and cell.item.id == 9099 and not cell._can_drop_data(Vector2.ZERO, {"kind": "inventory_item", "slot_index": 0, "item": _item(123)}), "filtered occupied position stays reserved and rejects drops")
	_inventory(scene, 100)
	await _layout()
	scene._storage_scroll.scroll_vertical = 10000
	await _layout()
	_inventory(scene, 1)
	await _layout()
	var storage_bar: VScrollBar = scene._storage_scroll.get_v_scroll_bar()
	_check(storage_bar.visible and scene._grid.get_child_count() == 100 and scene._storage_scroll.scroll_vertical <= storage_bar.max_value - storage_bar.page, "item removal retains100 physical cells and a valid scroll position")
	for resolution in [Vector2i(1366, 768), Vector2i(1920, 1080)]:
		get_tree().root.size = resolution
		await _layout()
		var roster := scene._hero_strip_row.get_global_rect()
		_check(scene._hero_strip_row.get_child_count() == 5, "five selectors without roster scrollbar")
		for button: Control in scene._hero_strip_row.get_children():
			_check(roster.encloses(button.get_global_rect()), "all five selector bounds fit at " + str(resolution))
		var preview: Control = scene.find_child("HeroPreviewContainer", true, false)
		_check(is_equal_approx(preview.size.y, 294), "preview stays capped294 at " + str(resolution))
		for target: Control in scene._equipment_slot_nodes.values():
			_check(target.size.x <= 56 and target.size.y <= 56, "all equipment targets stay52 square")
	_check(scene.find_child("WarehouseChatButton", true, false) == null and scene.find_child("DetailsLog", true, false) == null, "warehouse has neither popup chat button nor diagnostic console")
	scene.queue_free()
	await get_tree().process_frame
	print("[CompactWarehouse] checks=%d failures=%d" % [checks, failures.size()])
	get_tree().quit(0 if failures.is_empty() else 1)
