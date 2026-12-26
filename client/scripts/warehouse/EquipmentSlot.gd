extends PanelContainer
const Presentation := preload("res://scripts/warehouse/EquipmentPresentation.gd")
const Words := preload("res://scripts/ui/experience/ExperienceText.gd")
const OperationalWords := preload("res://scripts/ui/experience/OperationalText.gd")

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
var _action_pending := false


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


func _get_drag_data(_at_position: Vector2) -> Variant:
	if equipment.is_empty() or _action_pending or Presentation.instance_id(equipment) <= 0:
		return null
	var preview: Control
	if _icon_texture != null and _icon_texture.visible and _icon_texture.texture != null:
		var icon := TextureRect.new()
		icon.texture = _icon_texture.texture
		icon.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
		icon.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
		icon.custom_minimum_size = Vector2(44, 44)
		icon.modulate = Color(1.0, 1.0, 1.0, 0.8)
		preview = icon
	else:
		var label := Label.new()
		label.text = slot_label + " · " + str(_equipment_template().get("name", ""))
		preview = label
	set_drag_preview(preview)
	return {"kind": "equipped_item", "hero_id": int(equipment.get("hero_id", 0)),
		"slot_key": slot_key, "item_instance_id": Presentation.instance_id(equipment)}


func _can_drop_data(_at_position: Vector2, data: Variant) -> bool:
	var compatible: bool = false
	if data is Dictionary and str(data.get("kind", "")) == "inventory_item" and not _action_pending:
		var item: Dictionary = data.get("item", {})
		var template: Dictionary = item.get("template", {})
		compatible = str(template.get("type", "")).to_lower() in ["equipment", "artifact", "weapon", "armor", "helmet"] and str(template.get("slot_type", "")).to_lower() == slot_key
	_set_drop_highlight(compatible)
	if not compatible and data is Dictionary and not _action_pending:
		add_theme_stylebox_override("panel", _slot_style(Color("3d1b22"), Color("ee6a78")))
	return compatible


func _set_drop_highlight(compatible: bool) -> void:
	add_theme_stylebox_override("panel", _slot_style(Color("123b46") if compatible else Color("10151e"), Color("74edff") if compatible else Color("3d4f66")))


func _notification(what: int) -> void:
	if what == NOTIFICATION_DRAG_END:
		_set_drop_highlight(false)


func _drop_data(_at_position: Vector2, data: Variant) -> void:
	if not (data is Dictionary):
		return
	drop_item.emit(slot_key, (data as Dictionary).duplicate(true))


func _build_ui() -> void:
	if _title_label != null:
		return
	custom_minimum_size = Vector2(52, 52)
	size_flags_horizontal = Control.SIZE_SHRINK_BEGIN
	size_flags_vertical = Control.SIZE_SHRINK_BEGIN
	mouse_filter = Control.MOUSE_FILTER_STOP
	_set_drop_highlight(false)
	var icon_root := Control.new()
	icon_root.name = "EquipmentIconRoot"
	icon_root.custom_minimum_size = Vector2(44, 44)
	add_child(icon_root)
	_title_label = Label.new()
	_title_label.hide()
	icon_root.add_child(_title_label)
	_placeholder = ColorRect.new()
	_placeholder.set_anchors_preset(Control.PRESET_FULL_RECT)
	icon_root.add_child(_placeholder)
	_icon_texture = TextureRect.new()
	_icon_texture.set_anchors_preset(Control.PRESET_FULL_RECT)
	_icon_texture.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	_icon_texture.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	icon_root.add_child(_icon_texture)
	_initials_label = Label.new()
	_initials_label.set_anchors_preset(Control.PRESET_FULL_RECT)
	_initials_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_initials_label.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	_initials_label.add_theme_font_size_override("font_size", 25)
	icon_root.add_child(_initials_label)
	_item_label = Label.new()
	_item_label.hide()
	icon_root.add_child(_item_label)
	_unequip_button = Button.new()
	_unequip_button.name = "UnequipButton"
	_unequip_button.text = "↩"
	_unequip_button.tooltip_text = Words.text("unequip")
	_unequip_button.set_anchors_preset(Control.PRESET_BOTTOM_RIGHT)
	_unequip_button.offset_left = -20
	_unequip_button.offset_top = -20
	_unequip_button.add_theme_font_size_override("font_size", 11)
	_unequip_button.pressed.connect(_on_unequip_pressed)
	icon_root.add_child(_unequip_button)
	_bonus_label = Label.new()
	_bonus_label.hide()
	icon_root.add_child(_bonus_label)
	for child in find_children("*", "Control", true, false):
		if child != _unequip_button:
			child.mouse_filter = Control.MOUSE_FILTER_IGNORE


func _apply_icon(icon_info: Dictionary) -> void:
	var has_texture := bool(icon_info.get("has_texture", false)) and not equipment.is_empty()
	_icon_texture.visible = has_texture
	_placeholder.visible = not has_texture
	_initials_label.visible = not has_texture
	if has_texture:
		_icon_texture.texture = icon_info.get("texture", null) as Texture2D
	else:
		_placeholder.color = icon_info.get("color", Color("1d2b39")) as Color
		_initials_label.text = {"helmet": "⌒", "spacesuit": "▣", "gadget": "⌘", "implant": "Ⅱ", "boots": "⌞", "utility_belt": "═", "artifact": "◈", "shield": "◇"}.get(slot_key, "◇")


func _refresh() -> void:
	if _title_label == null:
		return
	_title_label.text = ""
	_item_label.text = ""
	_bonus_label.text = ""
	_unequip_button.visible = not equipment.is_empty()
	_unequip_button.disabled = _action_pending or equipment.is_empty()
	if equipment.is_empty():
		_icon_texture.hide()
		_placeholder.show()
		_placeholder.color = Color("101823")
		_initials_label.show()
		_initials_label.modulate = Color(0.5, 0.61, 0.7, 0.45)
		tooltip_text = slot_label
		return
	_initials_label.modulate = Color.WHITE
	var template := _equipment_template()
	tooltip_text = "%s\n%s\n%s\n%s" % [slot_label, str(template.get("name", "")), str(template.get("description", "")), _bonus_text(template)]


func _equipment_template() -> Dictionary:
	return Presentation.template(equipment)

func _bonus_text(template: Dictionary) -> String:
	return Presentation.modifier_tooltip(template)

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
	style.set_content_margin_all(4)
	return style


func set_action_pending(value: bool) -> void:
	_action_pending = value
	if _unequip_button != null:
		_unequip_button.disabled = value or equipment.is_empty()
