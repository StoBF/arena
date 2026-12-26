extends Button
## Shared owner-only combat disclosure. Always reads one server document, never a
## mix of cached HeroRead, equipment, and today's version of a past encounter.
const Profile := preload("res://scripts/ui/components/CombatProfile.gd")
const Stats := preload("res://scripts/ui/components/StatPresentation.gd")
const Style := preload("res://scripts/ui/experience/ExperienceStyle.gd")

signal resolved(error_key: String)

var _binding: Dictionary = {}
var _generation := 0
var _selectable := false
var _overlay: CanvasLayer
var _body: VBoxContainer
var _selector: OptionButton
var _preview_mode := "one_v_one"
var _archive: Array[Dictionary] = []
var _title: Label
var _scroll: ScrollContainer
var _mode_buttons := {}


func _ready() -> void:
	name = "CombatProfileButton"
	clip_text = true
	custom_minimum_size = Vector2(158, 24)
	add_theme_font_size_override("font_size", 13)
	add_theme_color_override("font_color", Palette.CYAN)
	pressed.connect(open_profile)
	AppState.session_changed.connect(_invalidate)
	ServerConfig.connection_changed.connect(_invalidate)
	AppState.tokens_changed.connect(_tokens_changed)
	visibility_changed.connect(_visibility_changed)
	set_process_unhandled_key_input(false)
	visible = not _binding.is_empty()


func _context() -> Array:
	return [ServerConfig.base_url(), AppState.user_id(), AppState.session_epoch()]


func _invalidate(_user: int = 0) -> void:
	_close()
	_binding = {}
	_archive = []
	hide()


func _tokens_changed() -> void:
	if _binding.is_empty():
		return
	if _binding.context != _context():
		_invalidate()
	elif is_instance_valid(_overlay):
		# Same account reauthenticated. Never retain the pre-reconnect read.
		_refresh.call_deferred()


func _visibility_changed() -> void:
	if not is_visible_in_tree() and is_instance_valid(_overlay):
		_close()


func _unhandled_key_input(event: InputEvent) -> void:
	if event.is_action_pressed("ui_cancel") and is_instance_valid(_overlay):
		get_viewport().set_input_as_handled()
		_close()


func bind_hero(hero: Dictionary, mode: String, selectable: bool, equipment: Variant = null) -> void:
	var hero_id := int(hero.get("id", 0))
	var viewer := AppState.user_id()
	if hero_id < 1 or viewer < 1 or int(hero.get("owner_id", viewer)) != viewer or not AppState.is_logged_in() or mode not in Profile.MODES:
		_invalidate()
		return
	var candidate := {
		"context": _context(), "hero_id": hero_id, "hero_name": str(hero.get("name", "#%s" % hero_id)),
		"owner_epoch": int(hero.get("owner_epoch", 0)), "state_version": int(hero.get("state_version", 0)),
		"copies": Profile.expected_copies(equipment) if equipment is Dictionary else null,
		"mode": _preview_mode if selectable else mode, "battle_uuid": "",
	}
	if candidate == _binding and _selectable == selectable:
		return
	_invalidate()
	_binding = candidate
	_selectable = selectable
	_caption()
	show()


func bind_replay(initial: Dictionary, battle_uuid: String) -> void:
	_invalidate()
	if battle_uuid.is_empty() or initial.get("battle_uuid") != battle_uuid or not AppState.is_logged_in() or AppState.user_id() < 1:
		return
	for entry: Variant in initial.get("participants", []):
		if not entry is Dictionary or not Profile._integer(entry.get("hero_id")) or entry.get("user_id") != AppState.user_id():
			continue
		_archive.append({"context": _context(), "hero_id": int(entry.hero_id), "hero_name": str(entry.get("display_name", "#%s" % entry.hero_id)),
			"mode": str(initial.get("mode", "")), "battle_uuid": battle_uuid})
	if not _archive.is_empty():
		_binding = _archive[0]
		_selectable = false
		_caption()
		show()


func _caption() -> void:
	text = Profile.word("open") if _binding.battle_uuid.is_empty() else Profile.word("locked")
	tooltip_text = text
	if _binding.battle_uuid.is_empty():
		tooltip_text += " · " + Profile.word(_binding.mode)


func _close() -> void:
	_generation += 1
	set_process_unhandled_key_input(false)
	if is_instance_valid(_overlay):
		_overlay.hide()
		_overlay.queue_free()
		_overlay = null
		if is_visible_in_tree():
			grab_focus()
	_body = null
	_mode_buttons.clear()


func open_profile() -> void:
	if _binding.is_empty() or _binding.context != _context() or not is_visible_in_tree():
		_invalidate()
		return
	_close()
	_overlay = CanvasLayer.new()
	_overlay.name = "CombatProfileLayer"
	_overlay.layer = 82
	add_child(_overlay)
	var shade := ColorRect.new()
	shade.color = Color(0.01, 0.025, 0.055, 0.90)
	shade.mouse_filter = Control.MOUSE_FILTER_STOP
	_overlay.add_child(shade)
	shade.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	var panel := PanelContainer.new()
	panel.name = "CombatProfileCard"
	panel.theme = ThemeController.grid_theme
	panel.add_theme_stylebox_override("panel", Style.panel(Palette.CYAN))
	shade.add_child(panel)
	var resize := func() -> void:
		panel.size = Vector2(minf(1070, shade.size.x - 48), minf(706, shade.size.y - 44))
		panel.position = ((shade.size - panel.size) * 0.5).floor()
	shade.resized.connect(resize)
	resize.call()
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 12)
	panel.add_child(box)
	var header := HBoxContainer.new()
	header.add_theme_constant_override("separation", 12)
	box.add_child(header)
	_title = _line(header, "", 21, Palette.TEXT_BRIGHT)
	_title.autowrap_mode = TextServer.AUTOWRAP_OFF
	_title.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	if _archive.size() > 1:
		_selector = OptionButton.new()
		_selector.fit_to_longest_item = false
		_selector.custom_minimum_size.x = 195
		for row: Dictionary in _archive:
			_selector.add_item(row.hero_name)
		_selector.select(_archive.find(_binding))
		_selector.item_selected.connect(func(index: int) -> void:
			_binding = _archive[index]
			_refresh()
		)
		header.add_child(_selector)
	header.add_child(Style.button(Profile.word("refresh"), _refresh))
	var close := Style.button(Profile.word("close"), _close)
	header.add_child(close)
	close.grab_focus()
	set_process_unhandled_key_input(true)
	if _selectable:
		var modes := HBoxContainer.new()
		modes.add_theme_constant_override("separation", 8)
		box.add_child(modes)
		for key: String in Profile.MODES:
			var option := Style.button(Profile.word(key), _change_mode.bind(key))
			option.toggle_mode = true
			option.name = "Mode_" + key
			option.size_flags_horizontal = Control.SIZE_EXPAND_FILL
			_mode_buttons[key] = option
			modes.add_child(option)
	_scroll = ScrollContainer.new()
	_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	_scroll.follow_focus = true
	box.add_child(_scroll)
	_body = VBoxContainer.new()
	_body.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_body.add_theme_constant_override("separation", 10)
	_scroll.add_child(_body)
	_refresh()


func _change_mode(value: String) -> void:
	if not _selectable or value not in Profile.MODES or _binding.is_empty():
		return
	_preview_mode = value
	_binding.mode = value
	_caption()
	_refresh()


func _read(endpoint: String) -> Dictionary:
	return await NetworkManager.get_json(endpoint)


func _refresh() -> void:
	if not is_instance_valid(_overlay) or _binding.is_empty():
		return
	_generation += 1
	var serial := _generation
	var request: Dictionary = _binding.duplicate(true)
	_title.text = "%s   /   %s" % [text, request.hero_name]
	_title.tooltip_text = _title.text
	for key: String in _mode_buttons:
		_mode_buttons[key].set_pressed_no_signal(key == request.mode)
	_clear_body()
	_line(_body, Profile.word("loading"), 16)
	var query := "mode=" + str(request.mode) if request.battle_uuid.is_empty() else "battle_uuid=" + str(request.battle_uuid).uri_encode()
	var response := await _read("/heroes/%d/combat-profile?%s" % [request.hero_id, query])
	if not is_inside_tree() or serial != _generation or request != _binding or not is_instance_valid(_overlay):
		return
	if request.context != _context() or not AppState.is_logged_in():
		_invalidate()
		return
	_clear_body()
	var reason := Profile.validate(response, request)
	if not reason.is_empty():
		_line(_body, Profile.word(reason), 17, Palette.ORANGE).name = "ProfileUnavailable"
	else:
		_draw_profile(response)
	resolved.emit(reason)


func _clear_body() -> void:
	_scroll.scroll_vertical = 0
	for node: Node in _body.get_children():
		_body.remove_child(node)
		node.queue_free()


static func _line(box: Control, value: String, points: int = 14, color: Color = Palette.TEXT_SECONDARY) -> Label:
	var label := Style.label(value, points, color)
	box.add_child(label)
	return label


func _block(parent: Control, accent: Color = Palette.BORDER_DIM) -> VBoxContainer:
	var panel := PanelContainer.new()
	panel.add_theme_stylebox_override("panel", Style.panel(accent))
	panel.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	parent.add_child(panel)
	var content := VBoxContainer.new()
	content.add_theme_constant_override("separation", 6)
	panel.add_child(content)
	return content


func _draw_profile(data: Dictionary) -> void:
	var hp: Dictionary = data.resources.hp
	var sta: Dictionary = data.resources.stamina
	var mode: String = Profile.word(data.mode)
	_line(_body, mode + "  ·  " + Profile.word("preview" if data.advisory else "frozen"), 16, Palette.CYAN).name = "ModeIdentity"
	var metrics := HBoxContainer.new()
	metrics.add_theme_constant_override("separation", 9)
	_body.add_child(metrics)
	for pair: Array in [[Profile.word("current"), Stats.format_number(hp.current)],
			["HP  ·  " + Profile.word("start"), Profile.resource_text(hp)],
			["STA  ·  " + Profile.word("start"), Profile.resource_text(sta)],
			[Profile.word("attack"), Stats.format_number(data.derived.get("attack_power"))]]:
		var metric := _block(metrics)
		_line(metric, pair[0], 14)
		_line(metric, pair[1], 23, Palette.TEXT_BRIGHT)
	if data.ruleset == "raid_lock_v1_legacy":
		_line(_body, Profile.word("legacy"), 15, Palette.ORANGE)
	elif data.stats.stamina.effective != sta.starting:
		_line(_body, Profile.word("stamina_note"), 15, Palette.ORANGE)
	var columns := GridContainer.new()
	columns.columns = 2 if get_viewport_rect().size.x >= 970 else 1
	columns.add_theme_constant_override("h_separation", 10)
	_body.add_child(columns)
	var left := _block(columns)
	var table := GridContainer.new()
	table.columns = 5
	table.add_theme_constant_override("h_separation", 13)
	table.add_theme_constant_override("v_separation", 6)
	left.add_child(table)
	for key: String in ["attribute", "base", "equipment", "perks", "effective"]:
		_cell(table, Profile.word(key), key == "attribute", Palette.CYAN)
	for field: String in Stats.PRIMARY:
		var stat: Dictionary = data.stats[field]
		var label := _cell(table, Stats.code(field) + "   " + Stats.full_name(field), true, Palette.TEXT_BRIGHT)
		label.tooltip_text = Stats.full_name(field)
		for key: String in ["base", "equipment", "perks", "effective"]:
			var value := _cell(table, Stats.format_number(stat[key]), false, Palette.CYAN if key == "effective" else Palette.TEXT_SECONDARY)
			value.name = field + "_" + key
	var derived := PackedStringArray()
	for field: String in Stats.DERIVED:
		var percent := field in ["critical_chance", "critical_resistance", "trauma_resistance"]
		var key := field + "_pct" if percent else field
		if Stats.number(data.derived.get(key)) != null:
			derived.append(Stats.full_name(field) + ": " + Stats.format_number(data.derived[key]) + ("%" if percent else ""))
	if not derived.is_empty():
		_line(left, Profile.word("derived").to_upper(), 13, Palette.CYAN)
		_line(left, "   ·   ".join(derived))
	var right := _block(columns)
	_line(right, Profile.word("actions").to_upper(), 14, Palette.CYAN)
	if data.actions.is_empty():
		_line(right, Profile.word("no_actions"))
	for action: Dictionary in data.actions:
		var title := str(action.labels.get(Profile.Language.current_locale(), action.key))
		_line(right, title, 16, Palette.TEXT_BRIGHT)
		_line(right, Profile.action_text(action), 14, Palette.TEXT_SUCCESS if action.status == "executable" else Palette.ORANGE)
		var terms := PackedStringArray()
		if action.get("source") is String and not action.source.is_empty():
			terms.append(Profile.word(action.source) if Profile.WORDS.has(action.source) else action.source)
		if action.get("target") is String and Profile.WORDS.has(action.target):
			terms.append(Profile.word(action.target))
		if action.get("prerequisites") is Array:
			for requirement: Variant in action.prerequisites:
				if Profile.WORDS.has(requirement):
					terms.append(Profile.word(requirement))
		if not terms.is_empty():
			_line(right, "  ·  ".join(terms), 13)
	if not data.contributions.is_empty():
		_line(left, Profile.word("sources").to_upper(), 13, Palette.CYAN)
		for row: Variant in data.contributions:
			if row is Dictionary and row.get("stat") in Stats.PRIMARY and row.get("source") is String:
				var source := Profile.word(row.source) if Profile.WORDS.has(row.source) else str(row.source)
				var excluded := "  ·  " + Profile.word("excluded") if row.get("applied", true) == false else ""
				_line(left, "%s  ·  %s  %s%s" % [source, Stats.code(row.stat), Stats.format_number(row.get("amount")), excluded])
	var versions := "%s: %s    ·    %s: %s    ·    %s: %s" % [Profile.word("version"), data.ruleset, Profile.word("content"), data.content_revision, Profile.word("fingerprint"), data.fingerprint]
	_line(_body, versions, 13).name = "ProfileVersions"


static func _cell(table: GridContainer, value: String, first: bool, color: Color) -> Label:
	var cell := _line(table, value, 14, color)
	if first:
		cell.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		cell.custom_minimum_size.x = 100
	else:
		cell.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
		cell.autowrap_mode = TextServer.AUTOWRAP_OFF
	return cell
