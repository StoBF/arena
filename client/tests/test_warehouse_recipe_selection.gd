extends Node
## Engine-input regression; synthetic events are not native pointer acceptance.
## In particular, never infer int(null) is safe in a release VM expression.

class Fixture extends "res://scenes/warehouse/WarehouseScene.gd":
	var opened: Array[int] = []
	var posts: Array[Dictionary] = []
	func _ready() -> void:
		pass
	func _render_hero_model() -> void:
		pass
	func _show_recipe_modal(recipe: Dictionary) -> void:
		opened.append(int(recipe.get("id", 0)))
		super(recipe)
	func _equipment_post(endpoint: String, payload: Dictionary) -> Dictionary:
		posts.append({"endpoint": endpoint, "payload": payload.duplicate(true)})
		return {"ok": false, "error": "controlled transport; no HTTP"}
	func _finish_equipment_action(_context: Dictionary, _result: Dictionary) -> void:
		_inventory_action_pending = false
		_sync_equipment_controls()

var checks := 0
var failures: Array[String] = []

func _ready() -> void:
	_run.call_deferred()

func _check(condition: bool, label: String) -> void:
	checks += 1
	if not condition:
		failures.append(label)
		push_error(label)

func _layout(frames := 4) -> void:
	for frame in range(frames):
		await get_tree().process_frame

func _item(version: int, type := "equipment", template_id := 3) -> Dictionary:
	return {"id": 501, "owner_user_id": 71, "version": version, "template_item_id": template_id, "stack_qty": 1, "location_type": "WAREHOUSE", "template": {"id": template_id, "name": "Regression helmet" if type == "equipment" else "Genuine recipe item", "description": "Physical fixture", "type": type, "slot_type": "helmet" if type == "equipment" else ""}}

func _fixture(item: Dictionary) -> Fixture:
	# Real HTTP JSON parsing yields float Variants even for integral IDs/versions.
	var parsed_item: Dictionary = JSON.parse_string(JSON.stringify(item))
	var scene := Fixture.new()
	get_tree().root.add_child(scene)
	scene.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	scene._build_ui()
	scene._equipment_state_known = true
	scene._registration_loaded = true
	scene._resources_known = true
	scene._overflow_known = true
	scene._selected_hero_id = 701
	for recipe: Dictionary in JSON.parse_string(JSON.stringify([{"id": 1, "name": "Unrelated recipe", "resources": [], "craft_policy": {"recipe_item_template_id": null}}, {"id": 2, "name": "Correct physical recipe", "resources": [], "craft_policy": {"recipe_item_template_id": 2}}, {"id": 3, "name": "Invalid equipment registration link", "resources": [], "craft_policy": {"recipe_item_template_id": 3}}])):
		scene._recipes.append(recipe)
	for index in range(100):
		scene._inventory_slots.append({"slot_index": index, "item": parsed_item.duplicate(true) if index == 23 else {}})
	scene._render_everything()
	scene._sync_equipment_controls()
	return scene

func _motion(point: Vector2, previous: Vector2, held: bool) -> void:
	var event := InputEventMouseMotion.new()
	event.position = point
	event.global_position = point
	event.relative = point - previous
	event.button_mask = MOUSE_BUTTON_MASK_LEFT if held else 0
	Input.parse_input_event(event)

func _button(point: Vector2, pressed: bool) -> void:
	var event := InputEventMouseButton.new()
	event.position = point
	event.global_position = point
	event.button_index = MOUSE_BUTTON_LEFT
	event.button_mask = MOUSE_BUTTON_MASK_LEFT if pressed else 0
	event.pressed = pressed
	Input.parse_input_event(event)

func _cell(scene: Fixture, index: int) -> Control:
	for cell: Control in scene._grid.get_children():
		if cell.slot_index == index:
			return cell
	return null

func _visible_cell(scene: Fixture, index: int) -> Control:
	var cell := _cell(scene, index)
	if cell != null:
		scene._storage_scroll.ensure_control_visible(cell)
		await _layout(3)
	return cell

func _run() -> void:
	get_tree().root.size = Vector2i(1366, 768)
	get_tree().root.get_node("AppState").set_user({"id": 71})
	Input.use_accumulated_input = false
	for version: int in [3, 5]:
		var scene := _fixture(_item(version))
		await _layout(10)
		var source: Control = await _visible_cell(scene, 23)
		var target := _cell(scene, 22)
		_check(source != null and target != null, "source and target exist for version" + str(version))
		if source == null or target == null:
			scene.queue_free()
			await _layout()
			continue
		var start := source.get_global_rect().get_center()
		var stop := target.get_global_rect().get_center()
		_motion(start, start, false)
		await _layout(1)
		_check(get_viewport().gui_get_hovered_control() == source, "engine pointer actually reaches source slot, version" + str(version))
		_button(start, true)
		await _layout(1)
		_check(int(scene._selected_storage_item.get("id", 0)) == 501, "first press selects the actual equipment instance, version" + str(version))
		_check(scene.opened.is_empty() and not scene._modal_overlay.visible, "equipment press never opens any recipe, version" + str(version))
		var previous := start
		for fraction: float in [0.2, 0.4, 0.7, 1.0]:
			var point := start.lerp(stop, fraction)
			_motion(point, previous, true)
			previous = point
			await _layout(1)
		_button(stop, false)
		await _layout(3)
		_check(scene.opened.is_empty() and not scene._modal_overlay.visible, "equipment drag never opens any recipe, version" + str(version))
		_check(scene.posts.size() == 1 and scene.posts[0].endpoint == "/inventory/move", "unselected engine drag emits exactly one move intent, version" + str(version))
		if scene.posts.size() == 1:
			_check(scene.posts[0].payload == {"warehouse_x": 2, "warehouse_y": 4, "item_instance_id": 501, "expected_version": version}, "move retains exact identity, destination and version")
		scene.queue_free()
		await _layout(3)
	var equipment := _fixture(_item(3))
	await _layout(10)
	var equipment_cell: Control = await _visible_cell(equipment, 23)
	var equipment_point := equipment_cell.get_global_rect().get_center()
	_motion(equipment_point, equipment_point, false)
	_button(equipment_point, true)
	await _layout(1)
	_button(equipment_point, false)
	await _layout(3)
	_check(equipment.opened.is_empty() and equipment._details_label.text.contains("Regression helmet"), "equipment click shows details even when a malformed recipe links its template")
	_check(equipment.posts.is_empty(), "equipment inspection sends no mutation")
	equipment.queue_free()
	await _layout(3)
	var material := _fixture(_item(3, "material", 3))
	# No equipment gate applies. The nullable unrelated recipe must still be safe
	# when the earlier item version temporary equals this material's templateID.
	material._recipes.pop_back()
	material._render_recipe_list()
	await _layout(10)
	var material_cell: Control = await _visible_cell(material, 23)
	var material_point := material_cell.get_global_rect().get_center()
	_motion(material_point, material_point, false)
	_button(material_point, true)
	await _layout(1)
	_button(material_point, false)
	await _layout(3)
	_check(material.opened.is_empty() and not material._modal_overlay.visible, "material version3/template3 never matches unrelated null recipe policy without equipment gate")
	_check(material.posts.is_empty(), "material inspection sends no mutation")
	material.queue_free()
	await _layout(3)
	# Canonical server blueprint items are physical material templates.
	var genuine := _fixture(_item(3, "material", 2))
	await _layout(10)
	var recipe_cell: Control = await _visible_cell(genuine, 23)
	var recipe_point := recipe_cell.get_global_rect().get_center()
	_motion(recipe_point, recipe_point, false)
	_button(recipe_point, true)
	await _layout(1)
	_button(recipe_point, false)
	await _layout(3)
	_check(genuine.opened == [2] and genuine._modal_overlay.visible and genuine._selected_recipe.id == 2, "deliberate genuine recipe click opens its own positive physical template link")
	_check(genuine.posts.is_empty(), "recipe inspection sends no mutation")
	genuine.queue_free()
	await _layout(3)
	print("[WarehouseRecipeSelection] checks=%d failures=%d synthetic_engine_input=true native_pointer=false" % [checks, failures.size()])
	get_tree().quit(0 if failures.is_empty() else 1)
