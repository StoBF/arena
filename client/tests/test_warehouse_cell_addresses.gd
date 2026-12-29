extends Node
## The screen shows 20 columns, the server keeps x 0-4 and y 0-19 (cell = 5 * y + x).
## Items are dragged by mouse events to a place on the screen; a small stand-in for
## the server stores them by x and y only and refuses anything outside 5 x 20.
const OWNER := 71
const HERO := 701
const HELMET := 501
const BOOTS := 502
## Screen column and row -> cell number -> server x and y.
const PLACES := [
	{"screen": Vector2i(0, 0), "cell": 0, "address": Vector2i(0, 0)},
	{"screen": Vector2i(4, 0), "cell": 4, "address": Vector2i(4, 0)},
	{"screen": Vector2i(5, 0), "cell": 5, "address": Vector2i(0, 1)},
	{"screen": Vector2i(19, 0), "cell": 19, "address": Vector2i(4, 3)},
	{"screen": Vector2i(0, 1), "cell": 20, "address": Vector2i(0, 4)},
	{"screen": Vector2i(19, 4), "cell": 99, "address": Vector2i(4, 19)},
]

class Fixture extends "res://scenes/warehouse/WarehouseScene.gd":
	var posts: Array[Dictionary] = []
	var stored := {} # Vector2i(x, y) -> item
	var equipped: Array[Dictionary] = []
	var overflow: Array[Dictionary] = []
	func _ready() -> void:
		pass
	func _render_hero_model() -> void:
		pass
	func _equipment_get(endpoint: String) -> Dictionary:
		await get_tree().process_frame
		if endpoint == "/inventory/grid":
			var slots := []
			for y in range(20):
				for x in range(5):
					slots.append({"slot_index": 5 * y + x, "item": stored.get(Vector2i(x, y), {}).duplicate(true)})
			return {"ok": true, "slots": slots}
		if endpoint == "/inventory/overflow":
			return {"ok": true, "items": overflow.duplicate(true)}
		if endpoint.begins_with("/inventory/ownership/"):
			var row: Dictionary = equipped[0]
			return {"ok": true, "item_instance_id": row.item_instance_id, "owner_user_id": 71, "location_type": "EQUIPPED", "hero_id": 701, "equipment_slot": row.slot, "version": row.item_instance.version}
		if endpoint.begins_with("/equipment/hero/"):
			return {"ok": true, "items": equipped.duplicate(true)}
		if endpoint.begins_with("/heroes/"):
			return {"ok": true, "id": 701, "name": "Fixture hero", "stats": {}, "skills": []}
		return {"ok": true, "items": []}
	func _equipment_post(endpoint: String, payload: Dictionary) -> Dictionary:
		posts.append({"endpoint": endpoint, "payload": payload.duplicate(true)})
		await get_tree().process_frame
		var place := Vector2i(int(payload.get("warehouse_x", -1)), int(payload.get("warehouse_y", -1)))
		if place.x < 0 or place.x > 4 or place.y < 0 or place.y > 19 or stored.has(place):
			return {"ok": false, "error": "refused", "_status_code": 422}
		var item := {}
		for key: Vector2i in stored.keys():
			if int(stored[key].id) == int(payload.item_instance_id):
				item = stored[key]
				stored.erase(key)
		if item.is_empty() and not equipped.is_empty() and endpoint == "/equipment/unequip":
			item = equipped.pop_front().item_instance
		if item.is_empty() and not overflow.is_empty():
			item = overflow.pop_front()
			item.id = item.item_instance_id
		item.version += 1
		item.location_type = "WAREHOUSE"
		stored[place] = item
		return {"ok": true}

var checks := 0
var failures: Array[String] = []


func _ready() -> void:
	call_deferred("_run")


func _check(condition: bool, label: String) -> void:
	checks += 1
	if not condition:
		failures.append(label)
		push_error(label)


func _item(identity: int, slot := "helmet") -> Dictionary:
	return {"id": identity, "owner_user_id": OWNER, "version": 1, "stack_qty": 1, "location_type": "WAREHOUSE", "template_item_id": 3,
		"template": {"id": 3, "name": "Item %d" % identity, "type": "equipment", "slot_type": slot}}


func _settle(frames := 6) -> void:
	for frame in range(frames):
		await get_tree().process_frame


func _idle(scene: Fixture) -> void:
	for frame in range(60):
		await get_tree().process_frame
		if not scene._inventory_action_pending and scene._equipment_state_known:
			await _settle()
			return
	_check(false, "warehouse action settles")


func _fixture(stored: Dictionary) -> Fixture:
	AppState.set_user({"id": OWNER})
	AppState.set_active_hero_id(HERO)
	var scene := Fixture.new()
	get_tree().root.add_child(scene)
	scene.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	scene._build_ui()
	scene._selected_hero_id = HERO
	scene._heroes = [{"id": HERO, "name": "Fixture hero"}]
	scene.stored = stored
	await _settle()
	await scene._refresh_all()
	await _settle()
	return scene


## The middle of a screen place, measured from the panel and not from cell numbers.
func _spot(scene: Fixture, place: Vector2i) -> Vector2:
	var area := scene._grid.get_global_rect()
	var gap := scene._grid.get_theme_constant("h_separation")
	var step := Vector2((area.size.x + gap) / 20.0, (area.size.y + gap) / 5.0)
	return area.position + Vector2((place.x + 0.5) * step.x, (place.y + 0.5) * step.y) - Vector2(gap, gap) / 2.0


func _pointer(at: Vector2, held: bool) -> void:
	var motion := InputEventMouseMotion.new()
	motion.position = at
	motion.global_position = at
	motion.relative = Vector2(12, 12)
	motion.button_mask = MOUSE_BUTTON_MASK_LEFT if held else 0
	get_tree().root.push_input(motion, true)
	await get_tree().process_frame


func _press(at: Vector2, pressed: bool) -> void:
	var event := InputEventMouseButton.new()
	event.button_index = MOUSE_BUTTON_LEFT
	event.pressed = pressed
	event.button_mask = MOUSE_BUTTON_MASK_LEFT if pressed else 0
	event.position = at
	event.global_position = at
	get_tree().root.push_input(event, true)
	await get_tree().process_frame


func _drag(from: Vector2, to: Vector2) -> void:
	await _pointer(from, false)
	await _press(from, true)
	for step in range(1, 6):
		await _pointer(from.lerp(to, step / 5.0), true)
	await _press(to, false)


## Every item is where the server address says, and nothing else moved.
func _assert_screen(scene: Fixture, label: String) -> void:
	var expected := {}
	for place: Vector2i in scene.stored:
		expected[5 * place.y + place.x] = int(scene.stored[place].id)
	for row in range(5):
		for column in range(20):
			var number := 20 * row + column
			var cell: Control = scene._grid.get_child(number)
			_check(cell.slot_index == number and cell.get_global_rect().has_point(_spot(scene, Vector2i(column, row))), "%s: cell %d is in column %d, row %d" % [label, number, column, row])
			_check(int(cell.item.get("id", 0)) == int(expected.get(number, 0)), "%s: contents of cell %d" % [label, number])


func _test_numbers() -> void:
	var seen := {}
	for y in range(20):
		for x in range(5):
			var number := 5 * y + x
			_check(Fixture._warehouse_address(number) == {"warehouse_x": x, "warehouse_y": y}, "cell %d is x %d, y %d" % [number, x, y])
			seen[number] = true
	_check(seen.size() == 100 and seen.has(0) and seen.has(99), "100 cells have 100 different addresses")


func _test_moves() -> void:
	# Cell 42 and cell 67 have empty places all around them.
	var scene := await _fixture({Vector2i(2, 8): _item(HELMET), Vector2i(2, 13): _item(BOOTS, "boots")})
	_check(scene._grid.columns == 20 and scene._storage_visible_capacity == 100, "1920x1080 shows 20 columns and all 100 cells")
	_assert_screen(scene, "start")
	var from := Vector2i(2, 2)
	for place: Dictionary in PLACES:
		var before := scene.posts.size()
		await _drag(_spot(scene, from), _spot(scene, place.screen))
		await _idle(scene)
		var label := "dragged to cell %d" % place.cell
		_check(scene.posts.size() == before + 1, label + ": one request")
		if scene.posts.size() > before:
			var payload: Dictionary = scene.posts.back().payload
			_check(scene.posts.back().endpoint == "/inventory/move" and int(payload.item_instance_id) == HELMET, label + ": the dragged item moves")
			_check(payload.get("warehouse_x") == place.address.x and payload.get("warehouse_y") == place.address.y, label + ": sent x and y")
			_check(payload.size() == 4, label + ": no screen position in the request")
		_check(int(scene.stored.get(place.address, {}).get("id", 0)) == HELMET, label + ": the server keeps it at x %d, y %d" % [place.address.x, place.address.y])
		_check(int(scene.stored.get(Vector2i(2, 13), {}).get("id", 0)) == BOOTS, label + ": the other item stays")
		_assert_screen(scene, label)
		from = place.screen
	# A new game window reads the same places from the server.
	var fresh := await _fixture(scene.stored)
	scene.hide()
	_assert_screen(fresh, "reopened")
	scene.queue_free()
	fresh.queue_free()
	await _settle()


func _test_other_ways() -> void:
	for place: Dictionary in PLACES.slice(1):
		var scene := await _fixture({Vector2i(2, 13): _item(BOOTS, "boots")})
		var worn := _item(HELMET)
		scene.equipped = [{"hero_id": HERO, "slot": "helmet", "item_id": 3, "item_instance_id": HELMET, "item": worn.template, "item_instance": worn}]
		await scene._refresh_all()
		await _settle()
		await _drag(scene._equipment_slot_nodes["helmet"].get_global_rect().get_center(), _spot(scene, place.screen))
		await _idle(scene)
		var label := "taken off to cell %d" % place.cell
		_check(scene.posts.size() == 1 and scene.posts[0].endpoint == "/equipment/unequip", label + ": one request")
		_check(int(scene.stored.get(place.address, {}).get("id", 0)) == HELMET, label + ": the server keeps it at x %d, y %d" % [place.address.x, place.address.y])
		_assert_screen(scene, label)
		scene.queue_free()
		await _settle()
	# The first free cell is found by its number: here 0-4 are taken and 5 is free.
	var taken := {}
	for x in range(5):
		taken[Vector2i(x, 0)] = _item(600 + x)
	var full := await _fixture(taken)
	full.overflow = [_item(HELMET).merged({"item_instance_id": HELMET})]
	await full._refresh_all()
	full._on_overflow_selected(0)
	full._recover_selected_overflow()
	await _idle(full)
	_check(int(full.stored.get(Vector2i(0, 1), {}).get("id", 0)) == HELMET, "recovered item goes to cell 5, x 0, y 1")
	_assert_screen(full, "recovered")
	full.queue_free()
	await _settle()


func _test_sizes() -> void:
	var cases := [
		# Storage area inside the real game window at 1920x1080, 1366x768, 1280x720.
		{"view": Vector2(1492, 411), "columns": 20, "all": true},
		{"view": Vector2(938, 99), "columns": 20, "all": false},
		{"view": Vector2(852, 51), "columns": 20, "all": false},
		{"view": Vector2(700, 99), "columns": 10, "all": false},
	]
	for case: Dictionary in cases:
		var layout: Dictionary = Fixture._storage_layout(case.view, 10.0)
		var rows := 100 / int(layout.columns)
		var height := rows * int(layout.cell_height) + (rows - 1) * int(layout.gap)
		var width := floorf((case.view.x - (0.0 if case.all else 10.0) - (int(layout.columns) - 1) * int(layout.gap)) / int(layout.columns))
		_check(int(layout.columns) == case.columns, "%s: columns" % case.view)
		_check(width >= 40 and int(layout.cell_height) >= 40, "%s: cells are at least 40 pixels" % case.view)
		_check((height <= case.view.y) == case.all, "%s: all rows are visible without scrolling" % case.view)
	# The same open warehouse follows the window in both directions. The page ends
	# 310 pixels before the window; at 1024 the hero panel does not fit into it.
	var scene := await _fixture({Vector2i(4, 19): _item(HELMET)})
	for size: Vector2i in [Vector2i(1366, 600), Vector2i(1920, 1080), Vector2i(1024, 768), Vector2i(1280, 720), Vector2i(960, 720), Vector2i(1600, 900)]:
		get_tree().root.size = size
		await _settle(10)
		var view := scene._storage_scroll.get_global_rect()
		var cell: Vector2 = scene._grid.get_child(99).size
		_check(scene._grid.columns == (20 if size.x >= 1280 else 10) and cell.x >= 40 and cell.y >= 40, "%s: columns of at least 40 pixels, got %d of %s" % [size, scene._grid.columns, cell])
		_check(view.end.x <= size.x - 310 and scene._grid.get_global_rect().end.x <= view.end.x + 0.5, "%s: nothing leaves the panel sideways" % size)
		_check(view.end.x - scene._grid.get_global_rect().end.x <= 20, "%s: cells use the full width" % size)
		_check(not scene._storage_scroll.get_h_scroll_bar().visible and scene._storage_scroll.scroll_horizontal == 0, "%s: no horizontal scrolling" % size)
		_check(int(scene._grid.get_child(99).item.get("id", 0)) == HELMET, "%s: the item stays in cell 99" % size)
	scene.queue_free()
	await _settle()


func _run() -> void:
	get_tree().root.size = Vector2i(1920, 1080)
	_test_numbers()
	await _test_moves()
	await _test_other_ways()
	await _test_sizes()
	print("[WarehouseCellAddresses] checks=%d failures=%d" % [checks, failures.size()])
	get_tree().quit(0 if failures.is_empty() else 1)
