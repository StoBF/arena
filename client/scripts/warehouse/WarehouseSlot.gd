extends PanelContainer

signal selected(slot_index: int, item: Dictionary)

var slot_index: int = -1
var item: Dictionary = {}
var filtered_out: bool = false

var _icon_texture: TextureRect
var _placeholder: ColorRect
var _initials_label: Label
var _name_label: Label
var _qty_label: Label


func _ready() -> void:
	_build_ui()
	_refresh()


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
	var mouse_event: InputEventMouseButton = event as InputEventMouseButton
	if mouse_event == null:
		return
	if mouse_event.button_index == MOUSE_BUTTON_LEFT and mouse_event.pressed:
		selected.emit(slot_index, item.duplicate(true))


func _get_drag_data(_at_position: Vector2) -> Variant:
	if item.is_empty() or filtered_out:
		return null
	var preview: Control = _drag_preview()
	set_drag_preview(preview)
	return {
		"kind": "inventory_item",
		"slot_index": slot_index,
		"item": item.duplicate(true),
	}


func _build_ui() -> void:
	if _name_label != null:
		return
	custom_minimum_size = Vector2(74, 82)
	mouse_filter = Control.MOUSE_FILTER_STOP
	add_theme_stylebox_override("panel", _slot_style(Color(0.045, 0.055, 0.075, 0.96), Color(0.20, 0.28, 0.35, 1.0)))

	var box: VBoxContainer = VBoxContainer.new()
	box.name = "SlotBox"
	box.alignment = BoxContainer.ALIGNMENT_CENTER
	box.add_theme_constant_override("separation", 2)
	add_child(box)

	var icon_root: Control = Control.new()
	icon_root.name = "IconRoot"
	icon_root.custom_minimum_size = Vector2(44, 44)
	box.add_child(icon_root)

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
	_initials_label.name = "Initials"
	_initials_label.set_anchors_preset(Control.PRESET_FULL_RECT)
	_initials_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_initials_label.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	_initials_label.add_theme_font_size_override("font_size", 12)
	icon_root.add_child(_initials_label)

	_name_label = Label.new()
	_name_label.name = "NameLabel"
	_name_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_name_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_name_label.add_theme_font_size_override("font_size", 9)
	box.add_child(_name_label)

	_qty_label = Label.new()
	_qty_label.name = "QtyLabel"
	_qty_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_qty_label.add_theme_font_size_override("font_size", 9)
	box.add_child(_qty_label)


func _apply_icon(icon_info: Dictionary) -> void:
	if _icon_texture == null:
		return
	var has_texture: bool = bool(icon_info.get("has_texture", false))
	_icon_texture.visible = has_texture
	_placeholder.visible = not has_texture
	_initials_label.visible = not has_texture
	if has_texture:
		_icon_texture.texture = icon_info.get("texture", null) as Texture2D
	else:
		_placeholder.color = icon_info.get("color", Color(0.2, 0.24, 0.30, 1.0)) as Color
		_initials_label.text = str(icon_info.get("initials", "?"))


func _refresh() -> void:
	if _name_label == null:
		return
	modulate = Color(1.0, 1.0, 1.0, 0.32) if filtered_out else Color.WHITE
	if item.is_empty():
		_name_label.text = "Empty"
		_qty_label.text = "#%02d" % max(0, slot_index)
		_icon_texture.visible = false
		_placeholder.visible = true
		_placeholder.color = Color(0.08, 0.09, 0.11, 1.0)
		_initials_label.visible = false
		tooltip_text = "Empty slot #%d" % slot_index
		return

	var template: Dictionary = _template()
	var item_name: String = str(template.get("name", "Item"))
	var qty: int = max(1, int(item.get("stack_qty", 1)))
	_name_label.text = _short_name(item_name)
	_qty_label.text = "x%d" % qty if qty > 1 or bool(item.get("synthetic_resource", false)) else "#%d" % int(item.get("id", 0))
	tooltip_text = "%s\n%s\n%s" % [
		item_name,
		str(template.get("description", "")),
		_bonus_text(template),
	]


func _drag_preview() -> Control:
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
	var parts: Array[String] = []
	for key: String in ["bonus_health", "bonus_defense", "bonus_speed", "bonus_agility", "bonus_luck", "bonus_strength", "bonus_endurance", "bonus_intelligence"]:
		var value: int = int(template.get(key, 0))
		if value != 0:
			parts.append("%s %+d" % [key.replace("bonus_", "").to_upper(), value])
	return "Bonuses: %s" % ", ".join(parts) if not parts.is_empty() else "No stat bonuses"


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
