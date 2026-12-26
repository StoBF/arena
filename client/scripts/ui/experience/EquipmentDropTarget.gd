extends Button
signal equipment_dropped(data: Dictionary)

func _can_drop_data(_position: Vector2, data: Variant) -> bool:
	if not data is Dictionary or str(data.get("kind", "")) != "inventory_item":
		return false
	var item: Variant = data.get("item", {})
	if not item is Dictionary:
		return false
	var template: Variant = item.get("template", {})
	return template is Dictionary and str(template.get("slot_type", "")) != "weapon" and str(template.get("type", "")) in ["equipment", "artifact"]

func _drop_data(_position: Vector2, data: Variant) -> void:
	if _can_drop_data(_position, data):
		equipment_dropped.emit((data as Dictionary).duplicate(true))
