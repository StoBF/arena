extends PanelContainer

signal selected(slot_key: String, item: Dictionary)
signal drop_item(slot_key: String, drag_data: Dictionary)
signal unequip_requested(slot_key: String)

var slot_key: String = ""
var slot_label: String = ""
var equipment: Dictionary = {}

var _title_label: Label
var _icon_texture: TextureRect
var _placeholder: ColorRect
var _initials_label: Label
var _item_label: Label
var _bonus_label: Label
var _unequip_button: Button


func _ready() -> void:
	_build_ui()
	_refresh()


func setup(key: String, label: String, equipment_data: Dictionary, icon_info: Dictionary) -> void:
	slot_key = key
	slot_label = label
	equipment = equipment_data.duplicate(true)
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
		selected.emit(slot_key, equipment.duplicate(true))


func _can_drop_data(_at_position: Vector2, data: Variant) -> bool:
	if not (data is Dictionary):
		return false
	var drag_data: Dictionary = data as Dictionary
	return str(drag_data.get("kind", "")) == "inventory_item"


func _drop_data(_at_position: Vector2, data: Variant) -> void:
	if not (data is Dictionary):
		return
	drop_item.emit(slot_key, (data as Dictionary).duplicate(true))


func _build_ui() -> void:
	if _title_label != null:
		return
	custom_minimum_size = Vector2(250, 82)
	mouse_filter = Control.MOUSE_FILTER_STOP
	add_theme_stylebox_override("panel", _slot_style(Color(0.052, 0.062, 0.080, 0.98), Color(0.24, 0.31, 0.40, 1.0)))

	var row: HBoxContainer = HBoxContainer.new()
	row.name = "EquipmentSlotRow"
	row.add_theme_constant_override("separation", 8)
	add_child(row)

	var icon_root: Control = Control.new()
	icon_root.name = "IconRoot"
	icon_root.custom_minimum_size = Vector2(52, 52)
	row.add_child(icon_root)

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

	var text_box: VBoxContainer = VBoxContainer.new()
	text_box.name = "TextBox"
	text_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	text_box.add_theme_constant_override("separation", 1)
	row.add_child(text_box)

	_title_label = Label.new()
	_title_label.name = "SlotTitle"
	_title_label.add_theme_font_size_override("font_size", 11)
	text_box.add_child(_title_label)

	_item_label = Label.new()
	_item_label.name = "ItemLabel"
	_item_label.add_theme_font_size_override("font_size", 10)
	text_box.add_child(_item_label)

	_bonus_label = Label.new()
	_bonus_label.name = "BonusLabel"
	_bonus_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_bonus_label.add_theme_font_size_override("font_size", 9)
	text_box.add_child(_bonus_label)

	_unequip_button = Button.new()
	_unequip_button.name = "UnequipButton"
	_unequip_button.text = "Unequip"
	_unequip_button.custom_minimum_size = Vector2(72, 36)
	_unequip_button.pressed.connect(_on_unequip_pressed)
	row.add_child(_unequip_button)


func _apply_icon(icon_info: Dictionary) -> void:
	var has_texture: bool = bool(icon_info.get("has_texture", false))
	_icon_texture.visible = has_texture
	_placeholder.visible = not has_texture
	_initials_label.visible = not has_texture
	if has_texture:
		_icon_texture.texture = icon_info.get("texture", null) as Texture2D
	else:
		_placeholder.color = icon_info.get("color", Color(0.18, 0.21, 0.26, 1.0)) as Color
		_initials_label.text = str(icon_info.get("initials", "?"))


func _refresh() -> void:
	if _title_label == null:
		return
	_title_label.text = slot_label
	if equipment.is_empty():
		_item_label.text = "Empty"
		_bonus_label.text = "Drop compatible equipment here"
		_unequip_button.disabled = true
		_icon_texture.visible = false
		_placeholder.visible = true
		_placeholder.color = Color(0.08, 0.09, 0.12, 1.0)
		_initials_label.visible = false
		tooltip_text = "%s slot is empty" % slot_label
		return

	var template: Dictionary = _equipment_template()
	var item_name: String = str(template.get("name", "Item #%d" % int(equipment.get("item_id", 0))))
	_item_label.text = item_name
	_bonus_label.text = _bonus_text(template)
	_unequip_button.disabled = false
	tooltip_text = "%s\n%s\n%s" % [
		item_name,
		str(template.get("description", "")),
		_bonus_text(template),
	]


func _equipment_template() -> Dictionary:
	var item_candidate: Variant = equipment.get("item", {})
	if item_candidate is Dictionary:
		return item_candidate as Dictionary
	var instance_candidate: Variant = equipment.get("item_instance", {})
	if instance_candidate is Dictionary:
		var instance: Dictionary = instance_candidate as Dictionary
		var template_candidate: Variant = instance.get("template", {})
		if template_candidate is Dictionary:
			return template_candidate as Dictionary
	return {}


func _bonus_text(template: Dictionary) -> String:
	var parts: Array[String] = []
	for key: String in ["bonus_health", "bonus_defense", "bonus_speed", "bonus_agility", "bonus_luck", "bonus_strength", "bonus_endurance", "bonus_intelligence"]:
		var value: int = int(template.get(key, 0))
		if value != 0:
			parts.append("%s %+d" % [key.replace("bonus_", "").to_upper(), value])
	return ", ".join(parts) if not parts.is_empty() else "No stat bonuses"


func _on_unequip_pressed() -> void:
	unequip_requested.emit(slot_key)


func _slot_style(bg: Color, border: Color) -> StyleBoxFlat:
	var style: StyleBoxFlat = StyleBoxFlat.new()
	style.bg_color = bg
	style.border_color = border
	style.set_border_width_all(1)
	style.corner_radius_top_left = 5
	style.corner_radius_top_right = 5
	style.corner_radius_bottom_left = 5
	style.corner_radius_bottom_right = 5
	style.set_content_margin_all(6)
	return style
