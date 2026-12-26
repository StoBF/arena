extends SceneTree
## Engine-level source regression. Synthetic Input.parse_input_event is NOT
## native pointer acceptance. force_drag starts the actual Viewport drag state.

var checks: Array[Dictionary] = []
var failures: Array[String] = []
var events: Array[Dictionary] = []
var positive_control_events: Array[Dictionary] = []
var host: Control
var source: Control
var equipped: Control
var target: Control


func _initialize() -> void:
	call_deferred("_run")


func _check(value: bool, label: String) -> void:
	checks.append({"label": label, "passed": value})
	if not value:
		failures.append(label)
		push_error(label)


func _settle() -> void:
	for frame in range(3):
		await process_frame


func _pointer(point: Vector2, pressed: bool) -> void:
	var button := InputEventMouseButton.new()
	button.position = point
	button.global_position = point
	button.button_index = MOUSE_BUTTON_LEFT
	button.button_mask = MOUSE_BUTTON_MASK_LEFT if pressed else 0
	button.pressed = pressed
	Input.parse_input_event(button)


func _escape() -> void:
	for pressed: bool in [true, false]:
		var key := InputEventKey.new()
		key.keycode = KEY_ESCAPE
		key.physical_keycode = KEY_ESCAPE
		key.pressed = pressed
		Input.parse_input_event(key)
		await process_frame


func _case(label: String, drag_source: Control, payload: Dictionary) -> void:
	var before := events.size()
	var source_point := drag_source.get_global_rect().get_center()
	_pointer(source_point, true)
	await process_frame
	var preview := Label.new()
	preview.text = label
	drag_source.force_drag(payload, preview)
	await _settle()
	_check(root.gui_is_dragging(), label + ": force_drag enters actual Viewport drag state")
	await _escape()
	await _settle()
	var cancelled := not root.gui_is_dragging()
	_check(cancelled, label + ": Escape clears actual Viewport drag state before release")
	var target_point := target.get_global_rect().get_center()
	var motion := InputEventMouseMotion.new()
	motion.position = target_point
	motion.global_position = target_point
	motion.button_mask = MOUSE_BUTTON_MASK_LEFT
	Input.parse_input_event(motion)
	await process_frame
	_pointer(target_point, false)
	await _settle()
	_check(events.size() == before, label + ": release over valid target after Escape emits no drop signal")
	_check(not root.gui_is_dragging(), label + ": no drag survives final release")


func _positive_control(label: String, drag_source: Control, payload: Dictionary) -> void:
	var before := events.size()
	_pointer(drag_source.get_global_rect().get_center(), true)
	await process_frame
	drag_source.force_drag(payload, Label.new())
	await _settle()
	_check(root.gui_is_dragging(), label + ": positive control enters Viewport drag state")
	var target_point := target.get_global_rect().get_center()
	var motion := InputEventMouseMotion.new()
	motion.position = target_point
	motion.global_position = target_point
	motion.button_mask = MOUSE_BUTTON_MASK_LEFT
	Input.parse_input_event(motion)
	await process_frame
	_pointer(target_point, false)
	await _settle()
	_check(events.size() == before + 1 and events.back().cell == 6, label + ": without Escape same target receives exactly one real engine drop")
	_check(not root.gui_is_dragging(), label + ": positive control settles drag state")


func _run() -> void:
	root.size = Vector2i(320, 220)
	var slot_script: Script = load("res://scripts/warehouse/WarehouseSlot.gd")
	var equipment_script: Script = load("res://scripts/warehouse/EquipmentSlot.gd")
	var item := {"id": 701, "owner_user_id": 71, "version": 3, "stack_qty": 1,
		"location_type": "WAREHOUSE", "template_item_id": 3,
		"template": {"id": 3, "name": "Synthetic helmet", "type": "equipment", "slot_type": "helmet"}}
	host = Control.new()
	host.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	root.add_child(host)
	source = slot_script.new()
	host.add_child(source)
	source.position = Vector2(10, 10)
	source.setup(23, item, {}, false)
	target = slot_script.new()
	host.add_child(target)
	target.position = Vector2(90, 10)
	target.setup(6, {}, {}, false)
	target.drop_item.connect(func(index: int, data: Dictionary) -> void: events.append({"cell": index, "payload": data.duplicate(true)}))
	equipped = equipment_script.new()
	host.add_child(equipped)
	equipped.position = Vector2(10, 90)
	equipped.setup("helmet", "Helmet", {"hero_id": 701, "item_instance_id": 701,
		"item": item.template.duplicate(true), "item_instance": item.duplicate(true)}, {})
	await _settle()
	_check(not root.gui_is_dragging(), "fixture starts without a Viewport drag")
	var inventory_payload := {"kind": "inventory_item", "slot_index": 23, "item": item.duplicate(true)}
	var equipped_payload := {"kind": "equipped_item", "hero_id": 701,
		"slot_key": "helmet", "item_instance_id": 701}
	await _positive_control("inventory", source, inventory_payload)
	await _positive_control("equipped", equipped, equipped_payload)
	positive_control_events = events.duplicate(true)
	events.clear()
	await _case("inventory", source, inventory_payload)
	await _case("equipped", equipped, equipped_payload)
	var result := {"passed": failures.is_empty(), "checks": checks, "failures": failures,
		"drop_signal_count": events.size(), "drop_events": events,
		"positive_control_drop_signal_count": positive_control_events.size(),
		"manual_mouse": false, "native_pointer": false, "real_api": false,
		"engine": Engine.get_version_info(),
		"scope": "Headless Godot Viewport force_drag + synthetic KEY_ESCAPE + pointer release on actual WarehouseSlot and EquipmentSlot; no direct drop handler invocation"}
	var output := OS.get_environment("ARENA_WAREHOUSE_ESCAPE_OUTPUT")
	if not output.is_empty():
		var file := FileAccess.open(output, FileAccess.WRITE)
		if file != null:
			file.store_string(JSON.stringify(result, "\t"))
	print("[WarehouseEscapeDrag] checks=%d failures=%d drop_signals=%d" % [checks.size(), failures.size(), events.size()])
	host.queue_free()
	await _settle()
	quit(0 if failures.is_empty() else 1)
