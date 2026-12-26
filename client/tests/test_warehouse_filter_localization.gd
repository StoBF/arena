extends Node
## Bounded scene-level localization/layout regression. No HTTP, DB or pointer
## acceptance claim. The same external script can inspect an exported PCK.
const Words := preload("res://scripts/ui/experience/ExperienceText.gd")

class Fixture extends "res://scenes/warehouse/WarehouseScene.gd":
	var posts: Array[Dictionary] = []
	func _ready() -> void:
		pass
	func _render_hero_model() -> void:
		pass
	func _equipment_post(endpoint: String, payload: Dictionary) -> Dictionary:
		posts.append({"endpoint": endpoint, "payload": payload.duplicate(true)})
		return {"ok": false, "error": "Filter regression must not submit mutations"}

var checks: Array[Dictionary] = []
var labels: Array[Dictionary] = []


func _ready() -> void:
	call_deferred("_run")


func _check(value: bool, label: String) -> void:
	checks.append({"passed": value, "label": label})
	if not value:
		push_error(label)


func _settle() -> void:
	for frame in range(3):
		await get_tree().process_frame


func _item(identity: int, template_id: int, kind: String, slot := "", quantity := 1) -> Dictionary:
	return {"id": identity, "owner_user_id": 71, "version": 3, "stack_qty": quantity,
		"location_type": "WAREHOUSE", "template_item_id": template_id,
		"template": {"id": template_id, "type": kind, "slot_type": slot, "name": "Filter fixture " + str(identity)}}


func _fixture() -> Fixture:
	var scene := Fixture.new()
	get_tree().root.add_child(scene)
	scene.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	scene._build_ui()
	scene._equipment_state_known = true
	for index in range(100):
		scene._inventory_slots.append({"slot_index": index, "item": {}})
	scene._inventory_slots[23].item = _item(701, 3, "equipment", "helmet")
	scene._inventory_slots[67].item = _item(702, 4, "equipment", "boots")
	scene._inventory_slots[11].item = _item(703, 300, "recipe")
	scene._inventory_slots[42].item = _item(704, 40, "material", "", 6)
	scene._render_storage_grid()
	return scene


func _identities(scene: Fixture) -> Array[int]:
	var result: Array[int] = []
	for cell: Node in scene._grid.get_children():
		result.append(cell.get_instance_id())
	return result


func _run() -> void:
	get_tree().root.size = Vector2i(1366, 768)
	AppState.set_user({"id": 71})
	AppState.set_active_hero_id(0)
	var expected := {
		"uk": ["Усе", "Спорядження", "Ресурси", "Рецепти"],
		"pl": ["Wszystko", "Wyposażenie", "Zasoby", "Przepisy"],
		"en": ["All", "Equipment", "Resources", "Recipes"],
	}
	var keys := ["all", "equipment", "resources", "recipes"]
	var matching := [4, 2, 1, 2]
	for locale: String in ["uk", "pl", "en"]:
		Words.Language.set_locale(locale)
		var scene := _fixture()
		await _settle()
		var actual: Array[String] = []
		for index in range(4):
			actual.append(scene._filter_option.get_item_text(index))
			_check(actual[index] == expected[locale][index], locale + " filter label " + keys[index])
		labels.append({"locale": locale, "actual": actual, "expected": expected[locale]})
		var inventory := scene._inventory_slots.duplicate(true)
		var identities := _identities(scene)
		for index in [3, 1, 2, 0]:
			scene._on_filter_selected(index)
			await _settle()
			_check(scene._current_filter == keys[index], locale + " localized option retains canonical filter key " + keys[index])
			_check(scene._grid.get_child_count() == 100, locale + " filter retains all100 physical positions in " + keys[index])
			_check(_identities(scene) == identities, locale + " filter retains actual cell controls in " + keys[index])
			var physical := scene._grid.get_child_count() == 100
			for cell_index in range(scene._grid.get_child_count()):
				var cell: Variant = scene._grid.get_child(cell_index)
				physical = physical and cell.slot_index == cell_index and cell.item == inventory[cell_index].item
			_check(physical, locale + " filter preserves owner/quantity/version/index across100 cells in " + keys[index])
			_check(scene._storage_occupied_count == matching[index], locale + " filter matches expected physical item categories in " + keys[index])
			var helmet: Variant = scene._grid.get_child(23)
			_check(helmet.filtered_out == (index in [2, 3]), locale + " filtered helmet remains reserved in " + keys[index])
			_check(scene._grid.get_child(22).item.is_empty(), locale + " empty gap22 retains exact destination identity in " + keys[index])
		_check(scene._inventory_slots == inventory and scene.posts.is_empty(), locale + " filter switching changes no inventory state or mutation request")
		scene.queue_free()
		await _settle()
	var failed := 0
	for check: Dictionary in checks:
		if not bool(check.passed):
			failed += 1
	var result := {"passed": failed == 0, "checks": checks, "failed": failed, "labels": labels,
		"manual_mouse": false, "native_pointer": false, "real_api": false,
		"scope": "Actual Warehouse OptionButton labels and stable100-cell filter behavior in isolated headless scene; no native-pointer acceptance"}
	var output := OS.get_environment("ARENA_WAREHOUSE_FILTER_OUTPUT")
	if not output.is_empty():
		var file := FileAccess.open(output, FileAccess.WRITE)
		file.store_string(JSON.stringify(result, "\t"))
	print("[WarehouseFilterLocalization] checks=%d failures=%d" % [checks.size(), failed])
	get_tree().quit(0 if failed == 0 else 1)
