extends Node
const Stats := preload("res://scripts/ui/components/StatPresentation.gd")
const Info := preload("res://scripts/ui/components/HeroInfoPanel.gd")
const Words := preload("res://scripts/ui/experience/ExperienceText.gd")
const Equipment := preload("res://scripts/warehouse/EquipmentPresentation.gd")
var checks := 0
var failures: Array[String] = []

func _ready() -> void:
	_run.call_deferred()

func check(value: bool, message: String) -> void:
	checks += 1
	if not value:
		failures.append(message)
		push_error("[StatPresentationTest] " + message)

func _run() -> void:
	var hero := {
		"name": "A long verified hero name", "primary_role": "VANGUARD", "condition": "healthy", "hero_generation_level": 10,
		"current_hp": 250, "stats": {"health": 100, "stamina": 90, "defense": 20, "vision": 10, "speed": 11, "agility": 12, "luck": 13, "willpower": 14},
		"derived_stats": {"max_hp": 300, "accuracy": 10, "critical_chance": 4},
		"equipment_stats": {"base": {"health": 100, "defense": 20}, "equipment": {"health": 5, "defense": 3}, "effective": {"health": 105, "defense": 23},
			"derived": {"max_hp": 999, "accuracy": 321, "evasion": 543, "initiative": 789, "critical_chance": 24.5, "critical_resistance": 12.25, "armor_efficiency": 0.2345, "recovery_speed": 33.2, "trauma_resistance": 88.75}, "pvp": {"attack_power": 47}},
		"skills": [],
	}
	check(Stats.replay_hp_text({}) == "CHP — / MHP — · STA —", "replay missing hit points are not fabricated")
	check(Stats.replay_posture_text({"posture_current": 50, "posture_max": 100}) == "CPS 50 / MPS 100", "additional real replay fields use three-letter codes")
	check(Stats.format_number(162.0) == "162" and Stats.format_number(0.2345) == "0.2345", "JSON whole-number floats are compact without losing fractional precision")
	var before := hero.duplicate(true)
	check(Stats.CODES.size() == 21 and Stats.code("strength").is_empty(), "only verified fields are mapped; strength is not invented")
	for field: String in Stats.CODES:
		check(Stats.code(field).length() == 3 and Stats.code(field) == Stats.code(field).to_upper() and Stats.code(field).is_valid_identifier(), field + " has invariant three-letter code")
	check(Stats.value(hero, "health") == 105 and Stats.value(hero, "defense") == 23, "effective primaries are used without adding equipment twice")
	check(Stats.value(hero, "accuracy") == 321, "equipment-aware authoritative derived projection is used")
	check(Stats.value(hero, "max_hp") == 300 and Stats.value(hero, "max_hp") != Stats.value(hero, "health"), "management MHP remains separate from HLT and equipment preview HP")
	check(Stats.value({"stats": {"health": 111}}, "max_hp") == null, "missing maximum never falls back to primary health")
	check(Stats.formatted_value({}, "defense") == "—" and Stats.formatted_value({"derived_stats": {"accuracy": null}}, "accuracy") == "—", "missing values remain missing")
	check(Stats.formatted_value(hero, "accuracy") == "321" and not Stats.formatted_value(hero, "accuracy").contains("%"), "accuracy score is not mislabeled percent")
	check(Stats.formatted_value(hero, "critical_chance") == "24.5%" and Stats.formatted_value(hero, "armor_efficiency") == "0.2345", "percentage and ratio keep actual units and precision")
	check(Stats.fields(hero).has("attack_power") and not Stats.fields({}).has("attack_power"), "attack power appears only when supplied")
	check(Equipment.modifiers({"bonus_defense": 3}).contains("DEF") and not Equipment.modifiers({"bonus_strength": 2}).contains("STR"), "equipment uses the same canonical stat codes")
	for locale: String in ["uk", "pl", "en"]:
		Words.Language.set_locale(locale)
		var panel := Info.new()
		panel.custom_minimum_size = Vector2(420, 285)
		panel.size = Vector2(420, 306)
		add_child(panel)
		panel.render(hero)
		for frame: int in range(4):
			await get_tree().process_frame
		check(panel.find_children("*", "ScrollContainer", true, false).is_empty(), locale + " core stats have no scroll container")
		check(panel.get_combined_minimum_size().y <= 306 and panel.get_combined_minimum_size().x <= 420, locale + " compact core minimum fits 420x306")
		for field: String in Stats.PRIMARY + Stats.DERIVED:
			var cell: Label = panel._stat_cells[field]
			check(cell.text.begins_with(Stats.code(field)) and cell.tooltip_text.contains(Stats.full_name(field)), locale + " code and full localized tooltip " + field)
			check(panel.get_global_rect().encloses(cell.get_global_rect()), locale + " core stat remains inside panel " + field)
		check(panel._condition_label.text != "healthy" and not panel._role_label.text.contains("VANGUARD"), locale + " role and condition are localized")
		check(panel._hp_label.text == "CHP 250 / MHP 300", locale + " hit point labels remain separate")
		check(panel._stat_cells.defense.tooltip_text.contains("20") and panel._stat_cells.defense.tooltip_text.contains("3") and panel._stat_cells.defense.tooltip_text.contains("23"), locale + " equipment contribution uses authoritative values")
		panel._stat_cells.accuracy.grab_focus()
		await get_tree().process_frame
		check(panel._focus_help.text.contains(Stats.full_name("accuracy")), locale + " keyboard focus exposes full name and units")
		for warehouse_width: float in [636.0, 1190.0]:
			panel.size = Vector2(warehouse_width, 308)
			for field: String in ["health", "defense", "accuracy"]:
				panel._stat_cells[field].grab_focus()
				for frame: int in range(3):
					await get_tree().process_frame
				var help: Label = panel._focus_help
				check(help.get_line_count() == 2 and help.get_visible_line_count() >= 2, "%s %s full focused name/units and equipment contribution are visibly rendered in two lines at width %s" % [locale, field, warehouse_width])
				check(panel.get_global_rect().encloses(help.get_global_rect()) and panel.get_combined_minimum_size().y <= 308, "%s %s focus explanation stays inside 308-pixel hero area at width %s" % [locale, field, warehouse_width])
		var help: Label = panel._focus_help
		var previous_height: float = help.custom_minimum_size.y
		help.add_theme_font_size_override("font_size", 12)
		for frame: int in range(3):
			await get_tree().process_frame
		check(help.custom_minimum_size.y > previous_height and help.get_visible_line_count() >= 2, locale + " font/theme changes preserve two visible focus lines")
		help.add_theme_font_size_override("font_size", 11)
		for frame: int in range(3):
			await get_tree().process_frame
		check(help.custom_minimum_size.y == previous_height and panel.get_combined_minimum_size().y <= 308, locale + " original typography restores compact height")
		panel.render({"name": "Partial", "condition": "wounded"})
		check(panel._stat_cells.health.text == "HLT —" and panel._hp_label.text == "CHP — / MHP —", locale + " partial payload does not fabricate values")
		check(not panel._attack_cell.visible, locale + " partial payload does not invent attack power")
		panel.queue_free()
		await get_tree().process_frame
	check(hero == before, "presentation never mutates authoritative values")
	print("[StatPresentationTest] checks=%d failures=%d" % [checks, failures.size()])
	get_tree().quit(0 if failures.is_empty() else 1)
