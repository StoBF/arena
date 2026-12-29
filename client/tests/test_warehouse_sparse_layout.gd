extends Node
## Scene-level regression only. Native pointer acceptance is recorded separately.
## The server owns rows and versions; the view must not compact their positions.
const Slot := preload("res://scripts/warehouse/WarehouseSlot.gd")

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


func _item(identity: int, template_id: int, item_type: String, slot_type := "helmet", quantity := 1) -> Dictionary:
	return {"id": identity, "template_item_id": template_id, "owner_user_id": 71,
		"version": 3, "location_type": "WAREHOUSE", "stack_qty": quantity,
		"template": {"id": template_id, "name": "Sparse item " + str(identity),
			"type": item_type, "slot_type": slot_type, "bonus_defense": 3}}


func _inventory(scene: Fixture) -> void:
	scene._inventory_slots.clear()
	for index in range(100):
		scene._inventory_slots.append({"slot_index": index, "item": {}})
	scene._inventory_slots[23].item = _item(701, 3, "equipment")
	scene._inventory_slots[67].item = _item(702, 4, "artifact", "artifact")
	scene._inventory_slots[42].item = _item(703, 300, "recipe", "")
	scene._inventory_slots[99].item = _item(704, 40, "material", "", 999)


func _settle() -> void:
	for frame in range(6):
		await get_tree().process_frame


func _fixture() -> Fixture:
	var scene := Fixture.new()
	get_tree().root.add_child(scene)
	scene.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	scene._build_ui()
	scene._equipment_state_known = true
	_inventory(scene)
	scene._recipes = [
		{"id": 800, "name": "Genuine recipe", "resources": [], "craft_policy": {"recipe_item_template_id": 300}},
		{"id": 801, "name": "Unrelated recipe", "resources": [], "craft_policy": {"recipe_item_template_id": null}},
	]
	return scene


func _cell_identities(scene: Fixture) -> Array[int]:
	var identities: Array[int] = []
	for cell: Node in scene._grid.get_children():
		identities.append(cell.get_instance_id())
	return identities


func _assert_projection(scene: Fixture, filter_key: String, expected_visible: int) -> void:
	var snapshot := scene._inventory_slots.duplicate(true)
	# Capacity and viewport columns may change, canonical destination identity may not.
	for dimensions in [Vector2i(1, 1), Vector2i(15, 5), Vector2i(60, 12)]:
		var projection: Dictionary = scene._storage_projection(filter_key, dimensions.x, dimensions.y)
		_check(projection.slots.size() == 100, "all physical cells remain present for " + filter_key + " " + str(dimensions))
		_check(projection.occupied_count == expected_visible, "visible occupied count respects " + filter_key)
		if projection.slots.size() != 100:
			continue
		for index in range(100):
			var slot: Dictionary = projection.slots[index]
			_check(int(slot.slot_index) == index, "display position preserves canonical slot " + str(index) + " in " + filter_key)
			_check(slot.item == snapshot[index].item, "filter retains physical ownership at " + str(index) + " in " + filter_key)
		_check(scene._inventory_slots == snapshot, "projection never writes inventory rows or versions")


func _assert_rendered_identity(scene: Fixture, helmet_cell: int, helmet_version: int) -> void:
	_check(scene._grid.get_child_count() == 100, "render has exactly100 physical inventory cells")
	if scene._grid.get_child_count() != 100:
		return
	for index in range(100):
		var cell: Variant = scene._grid.get_child(index)
		_check(cell.slot_index == index, "rendered child retains destination identity " + str(index))
	var helmet: Variant = scene._grid.get_child(helmet_cell)
	var stationary: Variant = scene._grid.get_child(67)
	_check(helmet.item.get("id", 0) == 701 and helmet.item.get("version", 0) == helmet_version and helmet.item.get("stack_qty", 0) == 1, "helmet identity, quantity and version stay at exact visible cell")
	_check(stationary.item.get("id", 0) == 702 and stationary.item.get("version", 0) == 3, "unrelated equipment stays at saved nonadjacent cell67")


func _run() -> void:
	get_tree().root.get_node("AppState").set_user({"id": 71})
	get_tree().root.get_node("AppState").set_active_hero_id(0)
	get_tree().root.size = Vector2i(1366, 768)
	var scene := _fixture()
	await _settle()
	var cell_identities := _cell_identities(scene)
	scene._on_storage_slot_selected(23, scene._inventory_slots[23].item.duplicate(true))
	scene._queue_storage_render()
	await _settle()
	_check(_cell_identities(scene) == cell_identities, "selection and deferred redraw retain native drag-source controls")
	_check(not scene._modal_overlay.visible, "equipment template3 with unrelated null recipe policy opens details only")
	_check(scene._details_label.text.contains("Sparse item 701"), "equipment selection shows its authored details")
	scene._on_storage_slot_selected(42, scene._inventory_slots[42].item.duplicate(true))
	_check(scene._modal_overlay.visible and int(scene._selected_recipe.get("id", 0)) == 800, "deliberate genuine recipe inspection opens matching positive recipe-template identity")
	scene._hide_recipe_modal()
	for filter_case in [["all", 4], ["equipment", 2], ["resources", 1], ["recipes", 2]]:
		_assert_projection(scene, str(filter_case[0]), int(filter_case[1]))

	# The first size is a 1366x768 game window without its 120px command deck.
	for resolution in [Vector2i(1366, 648), Vector2i(1920, 1080)]:
		get_tree().root.size = resolution
		scene._current_filter = "all"
		scene._render_storage_grid()
		await _settle()
		_check(_cell_identities(scene) == cell_identities, "resize and redraw retain every native slot control at " + str(resolution))
		_assert_rendered_identity(scene, 23, 3)
		_check(scene._grid.columns == 20, "the screen shows twenty columns at " + str(resolution))
		_check(scene._storage_scroll.get_v_scroll_bar().visible == (resolution.y < 1080), "only the low window needs vertical scrolling at " + str(resolution))
		_check(not scene._storage_scroll.get_h_scroll_bar().visible, "canonical grid fits without horizontal clipping at " + str(resolution))
		if scene._grid.get_child_count() == 100:
			var last: Control = scene._grid.get_child(99)
			scene._storage_scroll.ensure_control_visible(last)
			await _settle()
			_check(scene._storage_scroll.get_global_rect().encloses(last.get_global_rect()), "final physical cell99 is reachable and fully visible at " + str(resolution))
			_check(last.size.x >= 40 and last.size.y >= 40, "last target keeps at least 40px dimensions")
			var saved_scroll := scene._storage_scroll.scroll_vertical
			scene._render_storage_grid()
			await _settle()
			_check(scene._storage_scroll.scroll_vertical == saved_scroll, "sparse redraw preserves scroll instead of jumping to packed first item")

	scene._current_filter = "resources"
	scene._render_storage_grid()
	await _settle()
	if scene._grid.get_child_count() == 100:
		var hidden: Variant = scene._grid.get_child(23)
		var blank: Variant = scene._grid.get_child(6)
		var drag := {"kind": "inventory_item", "slot_index": 67, "item": scene._inventory_slots[67].item.duplicate(true)}
		_check(hidden.item.get("id", 0) == 701 and hidden.filtered_out, "filtered equipment stays visibly reserved at saved physical position")
		_check(hidden._get_drag_data(Vector2.ZERO) == null, "filtered-out occupied item cannot start a drag")
		_check(not hidden._can_drop_data(Vector2.ZERO, drag), "filtered-out occupied item never becomes an empty destination")
		_check(not hidden._can_drop_data(Vector2.ZERO, {"kind": "inventory_item", "slot_index": 23, "item": hidden.item.duplicate(true)}), "filtered-out position remains inert even for same-source payload")
		_check(blank.slot_index == 6 and blank.item.is_empty() and not blank.filtered_out and blank._can_drop_data(Vector2.ZERO, drag), "actual free cell6 keeps canonical destination while filtering")

	scene._current_filter = "all"
	scene._render_storage_grid()
	await _settle()
	_assert_rendered_identity(scene, 23, 3)
	# An authoritative successful move response changes one source and destination.
	# This test deliberately does not call a drop handler or claim pointer coverage.
	var moved: Dictionary = scene._inventory_slots[23].item.duplicate(true)
	moved.version = 4
	scene._inventory_slots[23].item = {}
	scene._inventory_slots[6].item = moved
	scene._render_storage_grid()
	await _settle()
	_assert_rendered_identity(scene, 6, 4)
	if scene._grid.get_child_count() == 100:
		_check(scene._grid.get_child(23).item.is_empty(), "successful move leaves exact source cell23 empty")
	var saved_rows := scene._inventory_slots.duplicate(true)
	var fresh := _fixture()
	fresh._inventory_slots = saved_rows.duplicate(true)
	fresh._current_filter = "all"
	fresh._render_storage_grid()
	await _settle()
	_assert_rendered_identity(fresh, 6, 4)
	_check(fresh._inventory_slots == saved_rows, "fresh view restores saved sparse rows without rewriting state")
	fresh.queue_free()
	scene.queue_free()
	await _settle()
	print("[WarehouseSparseLayout] checks=%d failures=%d" % [checks, failures.size()])
	get_tree().quit(0 if failures.is_empty() else 1)
