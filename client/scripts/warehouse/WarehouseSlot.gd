extends PanelContainer
const Presentation := preload("res://scripts/warehouse/EquipmentPresentation.gd")
const Words := preload("res://scripts/ui/experience/ExperienceText.gd")
const OperationalWords := preload("res://scripts/ui/experience/OperationalText.gd")

signal selected(slot_index: int, item: Dictionary)
signal drop_item(slot_index: int, drag_data: Dictionary)
signal keyboard_activated(slot_index: int, item: Dictionary)
signal keyboard_cancelled

const MIN_SIZE := 40

var slot_index: int = -1
var item: Dictionary = {}
var filtered_out: bool = false
var _action_pending := false

var _icon_texture: TextureRect
var _placeholder: ColorRect
var _initials_label: Label
var _name_label: Label
var _qty_label: Label


func _ready() -> void:
	_build_ui()
	_refresh()
	for child in find_children("*", "Control", true, false):
		child.mouse_filter = Control.MOUSE_FILTER_IGNORE
	mouse_exited.connect(_clear_drop_highlight)


func setup(index: int, item_data: Dictionary, icon_info: Dictionary, is_filtered_out: bool) -> void:
	slot_index = index
	item = item_data.duplicate(true)
	filtered_out = is_filtered_out
	if not is_inside_tree():
		call_deferred("_apply_setup", icon_info)
		return
	_apply_setup(icon_info)


func _apply_setup(icon_info: Dictionary) -> void:
	_build_ui()
	_apply_icon(icon_info)
	_refresh()


func _gui_input(event: InputEvent) -> void:
	if filtered_out:
		return
	if event.is_action_pressed("ui_accept") and not event.is_echo():
		keyboard_activated.emit(slot_index, item.duplicate(true))
		accept_event()
		return
	if event.is_action_pressed("ui_cancel") and not event.is_echo():
		keyboard_cancelled.emit()
		accept_event()
		return
	var mouse_event: InputEventMouseButton = event as InputEventMouseButton
	if mouse_event == null:
		return
	if mouse_event.button_index == MOUSE_BUTTON_LEFT and mouse_event.pressed:
		selected.emit(slot_index, item.duplicate(true))


func _get_drag_data(_at_position: Vector2) -> Variant:
	if item.is_empty() or filtered_out or _action_pending:
		return null
	var preview: Control = _drag_preview()
	set_drag_preview(preview)
	return {
		"kind": "inventory_item",
		"slot_index": slot_index,
		"item": item.duplicate(true),
	}


func _can_drop_data(_at_position: Vector2, data: Variant) -> bool:
	if slot_index < 0 or filtered_out or not (data is Dictionary) or _action_pending:
		return false
	var drag_data: Dictionary = data as Dictionary
	var kind := str(drag_data.get("kind", ""))
	var compatible := (kind == "inventory_item" and (item.is_empty() or int(drag_data.get("slot_index", -1)) == slot_index)) or (kind == "equipped_item" and item.is_empty())
	add_theme_stylebox_override("panel", _slot_style(Color("123b46") if compatible else Color("3d1b22"), Color("74edff") if compatible else Color("ee6a78")))
	return compatible


func _clear_drop_highlight() -> void:
	add_theme_stylebox_override("panel", _slot_style(Color("10151e"), Color("304356")))


func _notification(what: int) -> void:
	if what == NOTIFICATION_DRAG_END:
		_clear_drop_highlight()


func set_action_pending(value: bool) -> void:
	_action_pending = value


func _drop_data(_at_position: Vector2, data: Variant) -> void:
	if not (data is Dictionary):
		return
	drop_item.emit(slot_index, (data as Dictionary).duplicate(true))


func _build_ui() -> void:
	if _name_label != null:
		return
	# The warehouse shares its width between the cells and sets their height.
	custom_minimum_size = Vector2(MIN_SIZE, MIN_SIZE)
	size_flags_horizontal = Control.SIZE_EXPAND_FILL
	size_flags_vertical = Control.SIZE_SHRINK_BEGIN
	mouse_filter = Control.MOUSE_FILTER_STOP
	focus_mode = Control.FOCUS_ALL
	add_theme_stylebox_override("panel", _slot_style(Color("10151e"), Color("304356")))
	add_theme_stylebox_override("focus", _slot_style(Color(0, 0, 0, 0), Color("f2c15a")))
	var icon_root := Control.new()
	icon_root.name = "IconRoot"
	add_child(icon_root)
	_placeholder = ColorRect.new()
	_placeholder.name = "Placeholder"
	_placeholder.set_anchors_preset(Control.PRESET_FULL_RECT)
	icon_root.add_child(_placeholder)
	_icon_texture = TextureRect.new()
	_icon_texture.name = "IconTexture"
	_icon_texture.set_anchors_preset(Control.PRESET_FULL_RECT)
	_icon_texture.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	_icon_texture.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	icon_root.add_child(_icon_texture)
	_initials_label = Label.new()
	_initials_label.name = "TypeSilhouette"
	_initials_label.set_anchors_preset(Control.PRESET_FULL_RECT)
	_initials_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_initials_label.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	_initials_label.add_theme_font_size_override("font_size", 25)
	icon_root.add_child(_initials_label)
	_name_label = Label.new()
	_name_label.name = "NameLabel"
	_name_label.hide()
	icon_root.add_child(_name_label)
	_qty_label = Label.new()
	_qty_label.name = "QtyLabel"
	_qty_label.set_anchors_preset(Control.PRESET_FULL_RECT)
	_qty_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	_qty_label.vertical_alignment = VERTICAL_ALIGNMENT_BOTTOM
	_qty_label.add_theme_font_size_override("font_size", 12)
	_qty_label.add_theme_color_override("font_shadow_color", Color.BLACK)
	_qty_label.add_theme_constant_override("shadow_offset_x", 1)
	_qty_label.add_theme_constant_override("shadow_offset_y", 1)
	icon_root.add_child(_qty_label)


func _apply_icon(icon_info: Dictionary) -> void:
	if _icon_texture == null:
		return
	var has_texture := bool(icon_info.get("has_texture", false))
	_icon_texture.visible = has_texture
	_placeholder.visible = not has_texture and not item.is_empty()
	_initials_label.visible = not has_texture and not item.is_empty()
	if has_texture:
		_icon_texture.texture = icon_info.get("texture", null) as Texture2D
	else:
		_placeholder.color = icon_info.get("color", Color("263a4b")) as Color
		# Type silhouettes are presentation, never template/debug abbreviations.
		_initials_label.text = {"equipment": "◇", "artifact": "◈", "material": "◆", "resource": "◆", "consumable": "●"}.get(str(_template().get("type", "")), "▤")


func _refresh() -> void:
	if _name_label == null:
		return
	modulate = Color(1.0, 1.0, 1.0, 0.35) if filtered_out else Color.WHITE
	_name_label.text = ""
	_qty_label.text = ""
	if item.is_empty():
		_icon_texture.hide()
		_placeholder.hide()
		_initials_label.hide()
		tooltip_text = ""
		return
	var template := _template()
	var item_name := str(template.get("name", ""))
	var qty := maxi(1, int(item.get("stack_qty", 1)))
	_qty_label.text = str(qty) if qty > 1 else ""
	var lines: Array[String] = [item_name]
	var description := str(template.get("description", "")).strip_edges()
	if not description.is_empty():
		lines.append(description)
	var slot := str(template.get("slot_type", ""))
	if str(template.get("type", "")) in ["equipment", "artifact"] and not slot.is_empty():
		lines.append(Words.equipment_slot(slot))
	var modifiers := _bonus_text(template)
	if not modifiers.is_empty():
		lines.append(modifiers)
	var rarity := str(template.get("rarity", "")).strip_edges()
	if not rarity.is_empty():
		lines.append(preload("res://scripts/arena/ArenaText.gd").text("item_rarity", {"value": rarity}))
	tooltip_text = "\n".join(lines)


func _drag_preview() -> Control:
	if _icon_texture != null and _icon_texture.visible and _icon_texture.texture != null:
		var icon := TextureRect.new()
		icon.texture = _icon_texture.texture
		icon.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
		icon.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
		icon.custom_minimum_size = Vector2(44, 44)
		icon.modulate = Color(1.0, 1.0, 1.0, 0.8)
		return icon
	var label: Label = Label.new()
	label.text = _short_name(str(_template().get("name", "Item")))
	label.add_theme_font_size_override("font_size", 12)
	label.modulate = Color(1.0, 1.0, 1.0, 0.86)
	return label


func _template() -> Dictionary:
	var template_candidate: Variant = item.get("template", {})
	if template_candidate is Dictionary:
		return template_candidate as Dictionary
	return {}


func _bonus_text(template: Dictionary) -> String:
	return Presentation.modifier_tooltip(template)

func _short_name(value: String) -> String:
	var text: String = value.strip_edges()
	if text.length() <= 18:
		return text
	return "%s..." % text.substr(0, 15)


func _slot_style(bg: Color, border: Color) -> StyleBoxFlat:
	var style: StyleBoxFlat = StyleBoxFlat.new()
	style.bg_color = bg
	style.border_color = border
	style.set_border_width_all(1)
	style.corner_radius_top_left = 5
	style.corner_radius_top_right = 5
	style.corner_radius_bottom_left = 5
	style.corner_radius_bottom_right = 5
	style.set_content_margin_all(4)
	return style
