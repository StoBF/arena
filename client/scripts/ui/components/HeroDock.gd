extends HBoxContainer
class_name HeroDock
const Stats := preload("res://scripts/ui/components/StatPresentation.gd")
const Words := preload("res://scripts/ui/experience/ExperienceText.gd")

const DEFAULT_MIN_SLOTS := 5
const DEFAULT_BUTTON_SIZE := Vector2(142.0, 64.0)
const COLOR_GOLD := Palette.ORANGE
const COLOR_MUTED := Palette.TEXT_MUTED
const COLOR_SELECTED_BG := Palette.BTN_BG_PRESSED
const COLOR_SELECTED_BORDER := Palette.CYAN


static func render_into(
	row: HBoxContainer,
	heroes: Array,
	active_hero_id: int,
	source_scene: String,
	on_selected: Callable,
	min_slots: int = DEFAULT_MIN_SLOTS,
	selectable: bool = true,
	empty_text: String = "No heroes available."
) -> void:
	if row == null:
		return
	_clear_children(row)
	row.add_theme_constant_override("separation", 8)

	var rendered_count := 0
	for raw_hero in heroes:
		if not (raw_hero is Dictionary):
			continue
		var hero: Dictionary = raw_hero as Dictionary
		var hero_id := _safe_int(hero.get("id", hero.get("hero_id", 0)), 0)
		if hero_id <= 0:
			continue
		var button := Button.new()
		button.name = "HeroDock_%d" % hero_id
		button.custom_minimum_size = DEFAULT_BUTTON_SIZE
		button.text = _button_text(hero)
		button.tooltip_text = _tooltip_text(hero)
		button.disabled = not selectable or not _is_available(hero)
		button.set_meta("hero_id", hero_id)
		if selectable and _is_available(hero):
			button.pressed.connect(func() -> void:
				print("[HeroDock] selected hero_id=%d source=%s" % [hero_id, source_scene])
				if on_selected.is_valid():
					on_selected.call(hero_id)
			)
		_apply_button_state(button, hero_id == active_hero_id, not _is_available(hero))
		row.add_child(button)
		rendered_count += 1

	if rendered_count <= 0:
		var label := Label.new()
		label.name = "HeroDockEmpty"
		label.text = empty_text
		label.add_theme_color_override("font_color", COLOR_MUTED)
		label.add_theme_font_size_override("font_size", 12)
		row.add_child(label)
		return

	var filler_count := maxi(0, min_slots - rendered_count)
	for i in range(filler_count):
		var filler := Button.new()
		filler.name = "HeroDockEmpty_%d" % i
		filler.text = "-"
		filler.disabled = true
		filler.custom_minimum_size = DEFAULT_BUTTON_SIZE
		filler.add_theme_color_override("font_color", COLOR_MUTED)
		row.add_child(filler)


static func refresh_active(row: HBoxContainer, active_hero_id: int) -> void:
	if row == null:
		return
	for child in row.get_children():
		var button := child as Button
		if button == null:
			continue
		var hero_id := _safe_int(button.get_meta("hero_id", 0), 0)
		if hero_id > 0:
			_apply_button_state(button, hero_id == active_hero_id, button.disabled)


static func refresh_active_ids(row: HBoxContainer, active_hero_ids: Array) -> void:
	if row == null:
		return
	var selected_ids: Dictionary = {}
	for raw_id in active_hero_ids:
		var hero_id: int = _safe_int(raw_id, 0)
		if hero_id > 0:
			selected_ids[hero_id] = true
	for child in row.get_children():
		var button := child as Button
		if button == null:
			continue
		var hero_id := _safe_int(button.get_meta("hero_id", 0), 0)
		if hero_id > 0:
			_apply_button_state(button, selected_ids.has(hero_id), button.disabled)


static func _button_text(hero: Dictionary) -> String:
	var name := _short_name(_display_text(hero.get("name", hero.get("display_name", "Hero")), "Hero"))
	var role := Stats.role(hero.get("primary_role", hero.get("role")))
	var generation := _safe_int(hero.get("hero_generation_level", hero.get("generation_level", 1)), 1)
	return "%s\n%s | %s %d" % [name, role, Words.text("generation_short"), generation]


static func _tooltip_text(hero: Dictionary) -> String:
	var lines: Array[String] = [
		_display_text(hero.get("name", hero.get("display_name", "Hero")), "Hero"),
		"%s: %s" % [Words.text("role"), Stats.role(hero.get("primary_role", hero.get("role")))],
		"%s: %d" % [Words.text("generation_level"), _safe_int(hero.get("hero_generation_level", hero.get("generation_level", 1)), 1)],
	]
	lines.append(Stats.condition(hero.get("condition")))
	lines.append(Stats.hp_text(hero))
	if not _is_available(hero):
		lines.append(Words.text("unavailable"))
	return "\n".join(lines)


static func _short_name(value: String) -> String:
	var text := value.strip_edges()
	if text.length() <= 12:
		return text
	return text.substr(0, 11) + "."


static func _is_available(hero: Dictionary) -> bool:
	var value = hero.get("available_for_gameplay", hero.get("available", true))
	if value is bool:
		return value
	if value is int:
		return int(value) != 0
	if value is float:
		return float(value) != 0.0
	if value is String:
		var text := (value as String).strip_edges().to_lower()
		if text in ["false", "no", "0", "unavailable"]:
			return false
	return true


static func _apply_button_state(button: Button, selected: bool, unavailable: bool) -> void:
	if selected:
		button.add_theme_color_override("font_color", COLOR_GOLD)
		var selected_style := _selected_stylebox()
		button.add_theme_stylebox_override("normal", selected_style)
		button.add_theme_stylebox_override("hover", selected_style)
	elif unavailable:
		button.add_theme_color_override("font_color", COLOR_MUTED)
		button.remove_theme_stylebox_override("normal")
		button.remove_theme_stylebox_override("hover")
	else:
		button.remove_theme_color_override("font_color")
		button.remove_theme_stylebox_override("normal")
		button.remove_theme_stylebox_override("hover")


static func _selected_stylebox() -> StyleBoxFlat:
	var style := StyleBoxFlat.new()
	style.bg_color = COLOR_SELECTED_BG
	style.border_color = COLOR_SELECTED_BORDER
	style.set_border_width_all(1)
	style.corner_radius_top_left = 2
	style.corner_radius_top_right = 8
	style.corner_radius_bottom_left = 8
	style.corner_radius_bottom_right = 2
	style.content_margin_left = 18
	style.content_margin_right = 18
	style.content_margin_top = 14
	style.content_margin_bottom = 14
	style.shadow_color = Palette.GLOW_CYAN
	style.shadow_size = 2
	return style


static func _safe_int(value, fallback: int = 0) -> int:
	if value == null:
		return fallback
	if value is int:
		return int(value)
	if value is float:
		return int(value)
	if value is String:
		var text := (value as String).strip_edges()
		if text.is_valid_int():
			return text.to_int()
		if text.is_valid_float():
			return int(text.to_float())
	return fallback


static func _display_text(value, fallback: String = "--") -> String:
	if value == null:
		return fallback
	if value is Dictionary or value is Array:
		return fallback
	var text := str(value).strip_edges()
	return text if text != "" else fallback


static func _clear_children(node: Node) -> void:
	for child in node.get_children():
		node.remove_child(child)
		child.queue_free()
