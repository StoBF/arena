extends VBoxContainer
class_name HeroInfoPanel

const SLOT_TYPES: Array[String] = ["helmet", "shoulders", "chest", "gloves", "legs", "boots"]
const SLOT_ALIASES: Dictionary = {
	"helmet": ["helmet"],
	"shoulders": ["shoulders"],
	"chest": ["chest", "spacesuit", "armor"],
	"gloves": ["gloves", "gadget"],
	"legs": ["legs", "pants", "implant"],
	"boots": ["boots"],
	"artifact": ["artifact"],
	"utility_belt": ["utility_belt"],
	"shield": ["shield"],
}

@export var source_scene: String = "unknown"

const Words := preload("res://scripts/ui/experience/ExperienceText.gd")
const Stats := preload("res://scripts/ui/components/StatPresentation.gd")
const CombatProfileButton := preload("res://scripts/ui/components/CombatProfileButton.gd")
const PRIMARY_STATS := Stats.PRIMARY

var _hero_title: Label
var _name_label: Label
var _role_label: Label
var _condition_label: Label
var _hp_label: Label
var _generation_label: Label
var _coherence_label: Label
var _stability_label: Label
var _record_label: Label
var _stats_title: Label
var _stats_label: Label
var _equipment_title: Label
var _equipment_summary_label: Label
var _equipment_slots_label: Label
var _auction_title: Label
var _auction_label: Label
var _available_label: Label
var _content: VBoxContainer
var _derived_label: Label
var _equipment_stats_label: Label
var _skills_label: Label
var _body_label_node: Label
var _history_label: Label
var _stat_cells: Dictionary = {}
var _attack_cell: Label
var _details: Label
var _focus_help: Label
var _combat_profile: CombatProfileButton
var combat_mode := "one_v_one"


func _ready() -> void:
	_ensure_layout()


func render(hero: Dictionary, equipment_by_slot: Dictionary = {}, extra_lines: Array[String] = [], equipment_known: bool = true) -> void:
	_ensure_layout()
	if hero.is_empty():
		clear()
		return
	_name_label.text = "%s: %s" % [Words.text("name"), display_text(first_existing_value(hero, ["name", "display_name"]), "—")]
	_name_label.tooltip_text = _name_label.text
	_role_label.text = Stats.role(first_existing_value(hero, ["primary_role", "role"]))
	_role_label.tooltip_text = Words.text("role") + ": " + _role_label.text
	_condition_label.text = Stats.condition(first_existing_value(hero, ["condition", "status"]))
	_hp_label.text = Stats.hp_text(hero)
	_hp_label.tooltip_text = Stats.tooltip(hero, "current_hp") + "\n\n" + Stats.tooltip(hero, "max_hp")
	_generation_label.text = "%s %s" % [Words.text("generation_compact"), Stats.format_number(first_existing_value(hero, ["hero_generation_level", "generation_level"]))]
	_generation_label.tooltip_text = Words.text("generation_quality_note")
	for field: String in _stat_cells:
		var cell: Label = _stat_cells[field]
		cell.text = "%s %s" % [Stats.code(field), Stats.formatted_value(hero, field)]
		cell.tooltip_text = Stats.tooltip(hero, field)
	_attack_cell.visible = Stats.value(hero, "attack_power") != null
	_stats_label.text = Stats.primary_text(hero)
	var derived_lines: Array[String] = []
	for field: String in Stats.DERIVED:
		derived_lines.append("%s %s" % [Stats.code(field), Stats.formatted_value(hero, field)])
	_derived_label.text = " · ".join(derived_lines)
	_equipment_stats_label.text = equipment_stats_text(hero)
	_skills_label.text = skills_text(hero)
	_body_label_node.text = medical_text(hero)
	_history_label.text = history_text(hero)
	_equipment_summary_label.text = equipment_summary_text(equipment_by_slot) if equipment_known else Words.text("no_data")
	_equipment_slots_label.text = equipment_slots_text(equipment_by_slot) if equipment_known else "—"
	_auction_label.text = "%s: %s" % [Words.text("on_auction"), bool_text(first_existing_value(hero, ["is_on_auction", "on_auction"]), false)]
	_available_label.text = "%s: %s" % [Words.text("available"), bool_text(first_existing_value(hero, ["available_for_gameplay", "available"]), true)]
	_coherence_label.text = "%s: %s" % [Words.text("coherence"), display_text(first_existing_value(hero, ["hero_coherence", "coherence"]), "—")]
	_stability_label.text = "%s: %s" % [Words.text("stability"), display_text(first_existing_value(hero, ["stability", "hero_stability"]), "—")]
	_record_label.text = "W / L: %s / %s" % [display_text(first_existing_value(hero, ["arena_wins", "wins", "total_wins"]), "—"), display_text(first_existing_value(hero, ["arena_losses", "losses", "total_losses"]), "—")]
	var optional: Array[String] = [_skills_label.text, _body_label_node.text, _equipment_summary_label.text, _auction_label.text, _available_label.text]
	for line: String in extra_lines:
		if not line.strip_edges().is_empty():
			optional.append(line.strip_edges())
	var ability_names: Array[String] = []
	var skills: Variant = hero.get("skills", [])
	if skills is Array:
		for skill: Variant in skills:
			if skill is Dictionary:
				var catalog := as_dictionary(skill.get("catalog", {}))
				var title := Words.ability_text(str(skill.get("skill_code", "")), "name", display_text(catalog.get("display_name"), Words.text("skills")))
				ability_names.append(title)
	_details.text = "%s · %s" % [", ".join(ability_names.slice(0, 2)) if not ability_names.is_empty() else Words.text("no_recorded_skills"), Words.text("profile_details")]
	_details.tooltip_text = "\n\n".join(optional)
	_focus_help.text = Words.text("stat_focus_hint")
	if _combat_profile != null:
		if source_scene == "Arena":
			_combat_profile.bind_hero(hero, combat_mode, false)
		elif equipment_known:
			_combat_profile.bind_hero(hero, combat_mode, true, equipment_by_slot)
		else:
			_combat_profile._invalidate()


func clear() -> void:
	_ensure_layout()
	if _combat_profile != null:
		_combat_profile._invalidate()
	_name_label.text = "%s: —" % Words.text("name")
	_role_label.text = Words.text("role") + ": —"
	_condition_label.text = Words.text("condition") + ": —"
	_hp_label.text = Stats.hp_text({})
	_generation_label.text = Words.text("generation_compact") + " —"
	_generation_label.tooltip_text = Words.text("generation_quality_note")
	_stats_label.text = Words.text("no_stats")
	for field: String in _stat_cells:
		var cell: Label = _stat_cells[field]
		cell.text = "%s —" % Stats.code(field)
		cell.tooltip_text = Stats.tooltip({}, field)
	_attack_cell.hide()
	for target: Label in [_derived_label, _equipment_stats_label, _skills_label, _body_label_node, _history_label, _coherence_label, _stability_label, _record_label, _equipment_summary_label, _equipment_slots_label, _auction_label, _available_label]:
		target.text = Words.text("no_data")
	_details.text = Words.text("profile_details")
	_details.tooltip_text = Words.text("no_data")
	_focus_help.text = Words.text("stat_focus_hint")


func _ensure_layout() -> void:
	if _hero_title != null:
		return
	add_theme_constant_override("separation", 3)
	_content = self
	_hero_title = _section_label(Words.text("identity"))
	_name_label = _body_label("")
	_name_label.add_theme_font_size_override("font_size", 16)
	_name_label.autowrap_mode = TextServer.AUTOWRAP_OFF
	_name_label.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_name_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	var identity := HBoxContainer.new()
	identity.add_theme_constant_override("separation", 12)
	add_child(identity)
	_role_label = _inline_label(identity)
	_generation_label = _inline_label(identity)
	var condition_row := HBoxContainer.new()
	condition_row.add_theme_constant_override("separation", 12)
	add_child(condition_row)
	_condition_label = _inline_label(condition_row)
	_hp_label = _inline_label(condition_row)
	_stats_title = _section_label(Words.text("attributes"))
	_add_stat_grid(Stats.PRIMARY)
	_section_label(Words.text("combat_values"))
	var derived_fields: Array = Stats.DERIVED.duplicate()
	derived_fields.append("attack_power")
	_add_stat_grid(derived_fields)
	_attack_cell = _stat_cells["attack_power"]
	_details = _body_label(Words.text("profile_details"))
	_details.name = "ProfileDetails"
	_details.autowrap_mode = TextServer.AUTOWRAP_OFF
	_details.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_details.focus_mode = Control.FOCUS_ALL
	_details.mouse_filter = Control.MOUSE_FILTER_STOP
	_details.add_theme_color_override("font_color", Color(0.66, 0.92, 1.0))
	# Public lots, comparisons and retired heroes cannot fetch a private profile.
	if source_scene in ["HeroScene", "Warehouse", "Arena"]:
		var actions := HBoxContainer.new()
		add_child(actions)
		_details.reparent(actions)
		_details.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		_combat_profile = CombatProfileButton.new()
		actions.add_child(_combat_profile)
	_focus_help = _body_label(Words.text("stat_focus_hint"))
	_focus_help.name = "StatFocusExplanation"
	_focus_help.max_lines_visible = 2
	_focus_help.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_focus_help.add_theme_font_size_override("font_size", 11)
	_focus_help.theme_changed.connect(_update_focus_help_height)
	_update_focus_help_height()
	_details.focus_entered.connect(func() -> void: _focus_help.text = _details.tooltip_text.get_slice("\n", 0))
	# Retain full optional presentation data for existing callers, without a core-stat scroll.
	var optional := Control.new()
	optional.name = "OptionalHeroInformation"
	optional.hide()
	add_child(optional)
	var fields: Array[Label] = []
	for _index: int in range(14):
		var label := Label.new()
		optional.add_child(label)
		fields.append(label)
	_coherence_label = fields[0]
	_stability_label = fields[1]
	_record_label = fields[2]
	_stats_label = fields[3]
	_equipment_title = fields[4]
	_equipment_summary_label = fields[5]
	_equipment_slots_label = fields[6]
	_auction_title = fields[7]
	_auction_label = fields[8]
	_available_label = fields[9]
	_derived_label = fields[10]
	_equipment_stats_label = fields[11]
	_skills_label = fields[12]
	_body_label_node = fields[13]
	_history_label = Label.new()
	optional.add_child(_history_label)
	clear()


func _update_focus_help_height() -> void:
	if not is_instance_valid(_focus_help):
		return
	var font: Font = _focus_help.get_theme_font("font")
	var font_size: int = _focus_help.get_theme_font_size("font_size")
	# Two visible lines include the font's actual height and the theme's spacing.
	_focus_help.custom_minimum_size.y = ceilf(font.get_height(font_size) * 2.0 + float(_focus_help.get_theme_constant("line_spacing")))


func _add_stat_grid(fields: Array) -> void:
	var grid := GridContainer.new()
	grid.name = "PrimaryAttributeGrid" if fields.has("health") else "DerivedAttributeGrid"
	grid.columns = 4
	grid.add_theme_constant_override("h_separation", 8)
	grid.add_theme_constant_override("v_separation", 2)
	add_child(grid)
	for field: String in fields:
		var label := Label.new()
		label.name = "Stat_" + Stats.code(field)
		label.custom_minimum_size = Vector2(78, 20)
		label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		label.add_theme_font_size_override("font_size", 13)
		label.focus_mode = Control.FOCUS_ALL
		label.mouse_filter = Control.MOUSE_FILTER_STOP
		label.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
		grid.add_child(label)
		_stat_cells[field] = label
		label.focus_entered.connect(func() -> void:
			var parts := label.tooltip_text.split("\n")
			var summary := parts[0] + " · " + parts[1] if parts.size() > 1 else parts[0]
			if parts.size() > 2 and (Stats.PRIMARY.has(field) or Stats.DERIVED.has(field)):
				summary += "\n" + parts[parts.size() - 1]
			_focus_help.text = summary
		)


func _section_label(text_value: String) -> Label:
	var label := _body_label(text_value)
	label.add_theme_font_size_override("font_size", 10)
	label.add_theme_color_override("font_color", Color(0.66, 0.92, 1.0))
	return label


func _inline_label(parent: HBoxContainer) -> Label:
	var label := Label.new()
	label.add_theme_font_size_override("font_size", 12)
	label.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	parent.add_child(label)
	return label


func _body_label(text_value: String) -> Label:
	var label := Label.new()
	label.text = text_value
	label.add_theme_font_size_override("font_size", 13)
	label.add_theme_color_override("font_color", Color(0.74, 0.80, 0.88))
	label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_content.add_child(label)
	return label


static func skills_text(hero: Dictionary) -> String:
	var lines: Array[String] = []
	var skills: Variant = hero.get("skills", [])
	if skills is Array:
		for raw: Variant in skills:
			if not raw is Dictionary:
				continue
			var catalog := as_dictionary(raw.get("catalog", {}))
			var code := str(raw.get("skill_code", ""))
			var title := Words.ability_text(code, "name", display_text(catalog.get("display_name"), Words.text("skills")))
			var description := Words.text("skill_execution_unverified")
			var effects: Variant = raw.get("effects", [])
			var supported_pulse := _has_saved_pulse_effect(raw, catalog)
			if supported_pulse:
				description = Words.ability_text(code, "description")
			elif effects is Array and effects.is_empty():
				description = Words.text("skill_no_saved_effect")
			var details: Array[String] = [title, description]
			if supported_pulse:
				details.append(Words.text("skill_target_one_enemy"))
			# These are HeroSkill instance values. Catalogue bases are never a fallback.
			details.append(Words.text("skill_saved_power") % _saved_skill_number(raw, "power_value"))
			details.append(Words.text("skill_saved_stamina") % _saved_skill_number(raw, "stamina_cost_value"))
			details.append(Words.text("skill_saved_cooldown") % _saved_skill_number(raw, "cooldown_value"))
			lines.append("\n".join(details))
	return "\n\n".join(lines) if not lines.is_empty() else Words.text("no_recorded_skills")


static func _saved_skill_number(skill: Dictionary, key: String) -> String:
	var value: Variant = skill.get(key)
	if not (value is int or value is float) or not is_finite(float(value)) or float(value) < 0:
		return "—"
	return str(value)


static func _has_saved_pulse_effect(skill: Dictionary, catalog: Dictionary) -> bool:
	if not Words.ABILITY_LABELS.has(str(skill.get("skill_code", ""))):
		return false
	for field: String in ["skill_family", "target_team", "target_type", "cast_type"]:
		if str(catalog.get(field, "")).to_upper() != {"skill_family": "COMBAT", "target_team": "ENEMY", "target_type": "SINGLE", "cast_type": "INSTANT"}[field]:
			return false
	var effects: Variant = skill.get("effects", [])
	if not effects is Array or effects.is_empty():
		return false
	for effect: Variant in effects:
		if not effect is Dictionary or str(effect.get("effect_type", "")).to_lower() != "damage" or str(effect.get("effect_target", "")).to_lower() != "health":
			return false
		var amount: Variant = effect.get("effect_value")
		if not (amount is int or amount is float) or not is_finite(float(amount)) or float(amount) <= 0:
			return false
	return true


static func medical_text(hero: Dictionary) -> String:
	var lines: Array[String] = []
	var parts: Variant = hero.get("body_parts", [])
	if parts is Array:
		for raw: Variant in parts:
			if raw is Dictionary:
				lines.append("%s: %s · %s / %s" % [Words.medical(raw.get("part_name")), Words.medical(raw.get("status")), display_text(raw.get("current_hp")), display_text(raw.get("max_hp"))])
	return "\n".join(lines) if not lines.is_empty() else Words.text("no_data")


static func history_text(hero: Dictionary) -> String:
	var lines: Array[String] = []
	for raw: Variant in hero.get("titles", []):
		if raw is Dictionary:
			lines.append(display_text(raw.get("title_name", raw.get("title_code"))))
	var history: Variant = hero.get("history", [])
	if history is Array:
		for raw: Variant in history.slice(maxi(0, history.size() - 8)):
			if raw is Dictionary:
				lines.append("%s · %s" % [display_text(raw.get("created_at")), display_text(raw.get("event_type"))])
	return "\n".join(lines) if not lines.is_empty() else Words.text("no_data")


static func hero_hp_text(hero: Dictionary) -> String:
	return Stats.hp_text(hero)


static func combat_stats_text(hero: Dictionary) -> String:
	var parts: Array[String] = []
	for field: String in Stats.fields(hero):
		parts.append("%s %s" % [Stats.code(field), Stats.formatted_value(hero, field)])
	var lines: Array[String] = []
	for index: int in range(0, parts.size(), 4):
		lines.append(" · ".join(parts.slice(index, mini(index + 4, parts.size()))))
	return "\n".join(lines)


static func equipment_summary_text(equipment_by_slot: Dictionary) -> String:
	var equipped: Array[String] = []
	for slot_name: String in SLOT_TYPES + ["artifact", "utility_belt", "shield"]:
		var equipment: Dictionary = equipment_for_slot(equipment_by_slot, slot_name)
		if not equipment.is_empty():
			equipped.append("%s: %s" % [Words.equipment_slot(slot_name), equipment_display_name(equipment)])
	return ", ".join(equipped) if not equipped.is_empty() else Words.text("none")


static func equipment_slots_text(equipment_by_slot: Dictionary) -> String:
	var lines: Array[String] = []
	for slot_name: String in SLOT_TYPES + ["artifact", "utility_belt", "shield"]:
		var equipment: Dictionary = equipment_for_slot(equipment_by_slot, slot_name)
		if equipment.is_empty():
			lines.append("%s: (%s)" % [Words.equipment_slot(slot_name), Words.text("empty")])
		else:
			lines.append("%s: %s" % [Words.equipment_slot(slot_name), equipment_display_name(equipment)])
	return "\n".join(lines)


static func equipment_for_slot(equipment_by_slot: Dictionary, canonical_slot: String) -> Dictionary:
	var aliases: Array = SLOT_ALIASES.get(canonical_slot, [canonical_slot])
	for alias in aliases:
		if equipment_by_slot.has(str(alias)):
			return as_dictionary(equipment_by_slot.get(str(alias), {}))
	return {}


static func equipment_display_name(equipment: Dictionary) -> String:
	var presentation := preload("res://scripts/warehouse/EquipmentPresentation.gd")
	var template_data: Dictionary = presentation.template(equipment)
	if not template_data.is_empty():
		return presentation.name(template_data)
	if equipment.is_empty():
		return "(empty)"
	for key: String in ["item_name", "display_name", "name", "template_name", "title"]:
		var value: Variant = equipment.get(key)
		if value != null and str(value).strip_edges() != "":
			return str(value)
	var item: Dictionary = as_dictionary(equipment.get("item", {}))
	if item.is_empty():
		var instance: Dictionary = as_dictionary(equipment.get("item_instance", {}))
		item = as_dictionary(instance.get("template", {}))
	for key: String in ["display_name", "name", "template_name", "title"]:
		var nested_value: Variant = item.get(key)
		if nested_value != null and str(nested_value).strip_edges() != "":
			return str(nested_value)
	return Words.text("equipment")


static func equipment_stats_text(hero: Dictionary) -> String:
	var lines: Array[String] = []
	for field: String in Stats.PRIMARY:
		lines.append(Stats.tooltip(hero, field))
	return "\n\n".join(lines)


static func first_existing_value(source: Dictionary, keys: Array) -> Variant:
	for key: Variant in keys:
		if source.has(key):
			var value: Variant = source.get(key)
			if value != null:
				return value
	return null


static func safe_int_value(value: Variant, fallback: int = 0) -> int:
	if value == null:
		return fallback
	if value is int:
		return int(value)
	if value is float:
		return int(value)
	if value is String:
		var text: String = (value as String).strip_edges()
		if text.is_valid_int():
			return text.to_int()
		if text.is_valid_float():
			return int(text.to_float())
	return fallback


static func display_text(value: Variant, fallback: String = "--") -> String:
	if value == null:
		return fallback
	if value is Dictionary or value is Array:
		return fallback
	var text: String = str(value).strip_edges()
	return text if text != "" else fallback


static func bool_text(value: Variant, fallback: bool = false) -> String:
	var resolved: bool = fallback
	if value is bool:
		resolved = value
	elif value is int:
		resolved = int(value) != 0
	elif value is float:
		resolved = float(value) != 0.0
	elif value is String:
		var text: String = (value as String).strip_edges().to_lower()
		if text in ["true", "yes", "1", "available"]:
			resolved = true
		elif text in ["false", "no", "0", "unavailable"]:
			resolved = false
	return Words.text("yes") if resolved else Words.text("no")


static func as_dictionary(value: Variant) -> Dictionary:
	if value is Dictionary:
		return value
	return {}
