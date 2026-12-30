extends VBoxContainer
## Stable A/B seats, server-committed deployment, and expandable inspectors.
signal hero_selected(hero_id: int)
const Words := preload("res://scripts/arena/ArenaText.gd")
const Stats := preload("res://scripts/ui/components/StatPresentation.gd")
const HeroHp := preload("res://scripts/ui/components/HeroHp.gd")
const CombatProfileButton := preload("res://scripts/ui/components/CombatProfileButton.gd")
var _profile_mode := "one_v_one"
var _room: Dictionary = {}
var _heroes: Dictionary = {}
var _viewer := 0
var _capacity := 1
var _focus := {"a": 0, "b": 0}
var _inspectors: Dictionary = {}
var _signature := ""
var _state: Label
var _compact := false
var _hp_warning: Label
var _hp_views: Array = [] # [hero ID, bar fill or label] shown now.
static var _portraits: Dictionary = {}

class HeroChip extends Button:
	var payload: Dictionary = {}
	var accept_owner := 0
	signal dropped(hero_id: int)
	func _get_drag_data(_position: Vector2) -> Variant:
		if payload.is_empty() or disabled: return null
		var preview := Label.new()
		preview.text = text
		set_drag_preview(preview)
		return payload
	func _can_drop_data(_position: Vector2, data: Variant) -> bool:
		return not disabled and accept_owner > 0 and data is Dictionary and int(data.get("owner", 0)) == accept_owner
	func _drop_data(_position: Vector2, data: Variant) -> void:
		dropped.emit(int(data.hero_id))

func render(room: Dictionary, heroes: Array, viewer: int, mode: String) -> void:
	if _room.get("id") != room.get("id") or _viewer != viewer:
		_focus = {"a":0,"b":0}
	else:
		for side in ["a","b"]:
			if _room.get("team_"+side+"_hero_ids",[]) != room.get("team_"+side+"_hero_ids",[]):
				_focus[side] = 0
	_room = room
	_profile_mode = {"1v1": "one_v_one", "5v5": "five_v_five"}.get(mode, mode)
	_viewer = viewer
	_capacity = 5 if mode in ["five_v_five", "raid", "5v5"] else 1
	var stable := room.duplicate(true)
	# Every poll carries a new request id and countdown. Rebuilding for them
	# replaced all hero buttons every two seconds and swallowed clicks and drags.
	for key: Variant in stable.keys():
		if str(key).begins_with("_") or key == "planning_seconds_remaining": stable.erase(key)
	if stable.get("execution") is Dictionary:
		for key in ["queue_age_seconds","wait_seconds"]: stable.execution.erase(key)
	# Returning HP changes with every answer as well: it is written in place.
	var signature := str(hash(JSON.stringify([_without_hp(stable), _without_hp(heroes), viewer, mode, Words.current_locale()])))
	if signature == _signature:
		_state.text = _state_message(room)
		_collect_heroes(heroes, room)
		_show_hp()
		set_compact(_compact)
		return
	_signature = signature
	for node in get_children():
		remove_child(node)
		node.queue_free()
	_inspectors.clear()
	_hp_views.clear()
	_collect_heroes(heroes, room)
	theme = ThemeController.grid_theme
	size_flags_horizontal = Control.SIZE_EXPAND_FILL
	add_theme_constant_override("separation", 6)
	_state = _label("")
	_state.add_theme_color_override("font_color", Palette.CYAN)
	add_child(_state)
	_state.text = _state_message(room)
	_hp_warning = HeroHp.warning_label("BoardHpWarning")
	add_child(_hp_warning)
	set_compact(_compact)
	_add_roster("a")
	var middle := HBoxContainer.new()
	middle.add_theme_constant_override("separation", 10)
	add_child(middle)
	middle.add_child(_inspector("a"))
	var field := VBoxContainer.new()
	field.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	field.add_theme_constant_override("separation", 8)
	middle.add_child(field)
	for side: String in ["a", "b"]:
		field.add_child(_label(copy("DEPLOYMENT", "РОЗГОРТАННЯ", "ROZSTAWIENIE") + " / " + side.to_upper()))
		var row := HBoxContainer.new()
		row.name = "Deployment" + side.to_upper()
		field.add_child(row)
		var ids: Array = room.get("team_"+side+"_hero_ids", [])
		for slot in range(int(room.get("team_"+side+"_capacity",_capacity))):
			var preview := _chosen(side) if ids.is_empty() and slot == 0 else 0
			var id := int(ids[slot]) if slot < ids.size() else preview
			var hero: Dictionary = _heroes.get(id, {"id":id,"name":"#%d"%id})
			var chip := _chip(hero, side, true) if id > 0 else HeroChip.new()
			chip.name = "Slot_%s_%d" % [side,slot]
			chip.custom_minimum_size = Vector2(54, 62)
			chip.size_flags_horizontal = Control.SIZE_EXPAND_FILL
			if id == 0:
				chip.text = "◇ %d" % (slot+1)
				chip.tooltip_text = copy("Empty deployment slot · choose or drop your hero", "Вільне місце · оберіть або перетягніть свого героя", "Wolne miejsce · wybierz lub przeciągnij bohatera")
				chip.disabled = not _can_edit(side)
			elif preview > 0:
				chip.tooltip_text = Words.text("arena_hero_chosen")
			chip.accept_owner = viewer if _can_edit(side) else 0
			chip.dropped.connect(func(value: int) -> void: hero_selected.emit(value))
			row.add_child(chip)
	middle.add_child(_inspector("b"))
	_add_roster("b")
	for side: String in ["a","b"]:
		var ids: Array = room.get("team_"+side+"_hero_ids", [])
		var id := int(_focus[side])
		if not _heroes.has(id): id = int(ids[0]) if not ids.is_empty() else _chosen(side)
		_show_details(side, _heroes.get(id, {}))
	_show_hp()

func _collect_heroes(heroes: Array, room: Dictionary) -> void:
	_heroes.clear()
	for source: Array in [heroes, room.get("team_a_heroes", []), room.get("team_b_heroes", [])]:
		for hero: Variant in source:
			if hero is Dictionary:
				var id := int(hero.get("id", hero.get("hero_id", 0)))
				var existing: Dictionary = _heroes.get(id, {}).duplicate()
				existing.merge(hero, true)
				_heroes[id] = existing

static func _without_hp(value: Variant) -> Variant:
	if value is Array: return value.map(_without_hp)
	if not value is Dictionary: return value
	var result := {}
	for key: Variant in value:
		if key == "hp_recovery" or key == "current_hp" and value.has("hp_recovery"): continue
		result[key] = _without_hp(value[key])
	return result

## The HP each hero would start with, and a warning about the viewer's own team.
func _show_hp() -> void:
	_hp_views = _hp_views.filter(func(view: Array) -> bool: return is_instance_valid(view[1]))
	for view: Array in _hp_views:
		var hero: Dictionary = _heroes.get(view[0], {})
		var kept := HeroHp.of(hero)
		if view[1] is Label:
			view[1].visible = not kept.is_empty()
			view[1].text = HeroHp.detail(hero)
			view[1].tooltip_text = view[1].text
			view[1].add_theme_color_override("font_color", HeroHp.color(hero))
		else:
			view[1].get_parent().visible = not kept.is_empty()
			view[1].anchor_right = HeroHp.percent(hero) / 100.0
			view[1].color = HeroHp.color(hero)
	var mine: Array = []
	for side: String in ["a", "b"]:
		for id: Variant in _room.get("team_"+side+"_hero_ids", []) + [_chosen(side)]:
			var hero: Dictionary = _heroes.get(int(id), {})
			if _viewer > 0 and int(hero.get("owner_id", hero.get("user_id", 0))) == _viewer: mine.append(hero)
	HeroHp.show_warning(_hp_warning, mine if str(_room.get("status", "")) in ["waiting", "planning"] or _room.get("hp_notice") == true else [])

func _hp_bar(id: int) -> ColorRect:
	var bar := ColorRect.new()
	bar.name = "HpBar"
	bar.color = Palette.BORDER_NONE
	bar.mouse_filter = Control.MOUSE_FILTER_IGNORE
	bar.set_anchors_and_offsets_preset(Control.PRESET_BOTTOM_WIDE)
	bar.offset_top = -4
	bar.hide()
	var fill := ColorRect.new()
	fill.name = "Fill"
	fill.mouse_filter = Control.MOUSE_FILTER_IGNORE
	fill.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	bar.add_child(fill)
	_hp_views.append([id, fill])
	return bar

func set_compact(compact: bool) -> void:
	_compact = compact
	if is_instance_valid(_state):
		# The room heading already identifies the preparation view. Never
		# conceal queue, reconnect, failure or pending selection information.
		_state.visible = not compact or _state.text != copy("PREPARATION","ПІДГОТОВКА","PRZYGOTOWANIE")
	add_theme_constant_override("separation", 3 if compact else 6)

func _add_roster(side: String) -> void:
	var ready: Array = _room.get("ready_"+side, [])
	var owners: Array = _room.get("team_"+side+"_ids", [])
	var title := _label(copy("TEAM", "КОМАНДА", "DRUŻYNA") + " " + side.to_upper() + " / " + copy("ROSTER", "СКЛАД", "SKŁAD"))
	var team_badge := _profile_mode == "five_v_five" and owners.size() == 1
	if team_badge:
		# Consent belongs to the player, not to five separate heroes.
		var owner_id := int(owners[0])
		title.text += "  ·  #%d  ·  %s" % [owner_id, _ready_badge(ready, owner_id)]
		if _has_id(ready, owner_id):
			title.add_theme_color_override("font_color", Palette.CYAN)
	add_child(title)
	var scroll := ScrollContainer.new()
	scroll.custom_minimum_size.y = 56
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_AUTO
	scroll.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	add_child(scroll)
	var row := HBoxContainer.new()
	row.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	scroll.add_child(row)
	var ordered: Array = _heroes.keys()
	ordered.sort()
	for owner: Variant in owners:
		for id: Variant in ordered:
			var hero: Dictionary = _heroes[id]
			if int(hero.get("owner_id", hero.get("user_id", 0))) != int(owner): continue
			var chip := _chip(hero, side, false)
			chip.name = "Roster_%s_%d" % [side,id]
			chip.custom_minimum_size = Vector2(142, 54)
			chip.size_flags_horizontal = Control.SIZE_EXPAND_FILL
			var badge := _ready_badge(ready, int(owner))
			if _profile_mode == "one_v_one":
				badge = Words.text("arena_plan_accepted") if _has_id(_room.get("team_"+side+"_hero_ids"), id) else Words.text("arena_hero_chosen") if _chosen(side) == int(id) else Words.text("arena_select_first")
			var blocked := _blocked(hero)
			if not blocked.is_empty():
				badge = blocked
				chip.modulate.a = 0.6
			if not team_badge:
				chip.text += "\n#%d · %s" % [int(owner),badge]
			row.add_child(chip)
	if row.get_child_count() == 0:
		row.add_child(_label(copy("Waiting for players / hero data", "Очікування гравців / даних героїв", "Oczekiwanie na graczy / dane bohaterów")))

func _ready_badge(ready: Array, owner: int) -> String:
	return copy("✓ Ready", "✓ Готовий", "✓ Gotowy") if _has_id(ready,owner) else copy("○ Planning", "○ Планування", "○ Planowanie")

func _chip(hero: Dictionary, side: String, slot: bool) -> HeroChip:
	var chip := HeroChip.new()
	var id := int(hero.get("id", 0))
	var hero_name := str(hero.get("name", "#%d"%id))
	var marked := _has_id(_room.get("team_"+side+"_hero_ids"), id)
	var chosen := _chosen(side) == id and id > 0
	chip.text = ("◆ " if marked else "◇ " if chosen else "○ ") + hero_name
	chip.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	chip.add_theme_font_size_override("font_size", 13)
	chip.tooltip_text = hero_name + "\n" + copy("Click to inspect. Own heroes: click or drag to deploy.", "Огляд: натисніть. Власні герої: натисніть або перетягніть для вибору.", "Kliknij, aby obejrzeć. Własnych bohaterów wybierz kliknięciem lub przeciągnij.")
	if not _can_edit(side):
		chip.tooltip_text += "\n"+copy("Read only · awaiting editable, confirmed planning state.","Лише перегляд · потрібен підтверджений доступний стан планування.","Tylko podgląd · wymagany potwierdzony, dostępny stan planowania.")
	if marked or chosen:
		chip.add_theme_stylebox_override("normal", ThemeController.grid_theme.get_stylebox("pressed", "Button"))
	var portrait := str(hero.get("portrait_path", ""))
	if not portrait.is_empty() and ResourceLoader.exists(portrait):
		chip.icon = load(portrait)
	else:
		chip.icon = _portrait(id)
	chip.expand_icon = true
	chip.add_theme_constant_override("icon_max_width", 28)
	if slot:
		var portrait_view := TextureRect.new()
		portrait_view.texture = chip.icon
		portrait_view.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
		portrait_view.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
		portrait_view.mouse_filter = Control.MOUSE_FILTER_IGNORE
		portrait_view.set_anchors_and_offsets_preset(Control.PRESET_CENTER_TOP)
		portrait_view.position = Vector2(-14,4)
		portrait_view.size = Vector2(28,28)
		chip.add_child(portrait_view)
		chip.icon = null
		chip.text = ""
		var caption := _label(hero_name + (" · " + Words.text("arena_hero_chosen") if chosen else ""))
		caption.mouse_filter = Control.MOUSE_FILTER_IGNORE
		caption.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		caption.set_anchors_and_offsets_preset(Control.PRESET_BOTTOM_WIDE)
		caption.offset_left = 5
		caption.offset_right = -5
		caption.offset_top = -24
		caption.offset_bottom = -4
		chip.add_child(caption)
	if id > 0: chip.add_child(_hp_bar(id))
	var own := int(hero.get("owner_id", hero.get("user_id", 0))) == _viewer
	if own and _can_edit(side) and _blocked(hero).is_empty(): chip.payload = {"hero_id":id,"owner":_viewer}
	chip.pressed.connect(func() -> void:
		_focus[side] = id
		_show_details(side, hero)
		if own and _can_edit(side): hero_selected.emit(id)
	)
	return chip

static func _has_id(values: Variant, id: int) -> bool:
	# JSON decodes numbers as floats; Array.has/in uses strict Variant types.
	if values is Array:
		for value in values:
			if (value is int or value is float) and value == id:
				return true
	return false

# The viewer's own choice, shown before the server has confirmed it.
func _chosen(side: String) -> int:
	return int(_room.get("chosen_hero_id", 0)) if _has_id(_room.get("team_"+side+"_ids"), _viewer) and _room.get("team_"+side+"_hero_ids", []).is_empty() else 0

func _blocked(hero: Dictionary) -> String:
	if int(hero.get("owner_id", hero.get("user_id", 0))) != _viewer: return ""
	return Words.hero_block(hero, int(_room.get("id", 0)))

func _guide(room: Dictionary) -> String:
	if _profile_mode != "one_v_one" or str(room.get("status", "")) != "waiting": return ""
	for side: String in ["a", "b"]:
		if not _has_id(room.get("team_"+side+"_ids"), _viewer): continue
		if room.get("team_"+side+"_hero_ids", []).is_empty():
			return Words.text("arena_guide_confirm", {"button": Words.text("arena_commit_hero")}) if _chosen(side) > 0 else Words.text("arena_guide_choose")
		var rivals: Array = room.get("team_b_ids" if side == "a" else "team_a_ids", [])
		return Words.text("arena_duel_waiting" if rivals.is_empty() else "arena_guide_rival")
	return ""

func _can_edit(side: String) -> bool:
	if _profile_mode == "one_v_one" and not _room.get("team_"+side+"_hero_ids", []).is_empty():
		return false
	if _profile_mode == "five_v_five" and str(_room.get("status", "")) == "waiting":
		return false
	return _has_id(_room.get("team_"+side+"_ids"), _viewer) and str(_room.get("status", "")) in ["waiting","planning"] and str(_room.get("execution",{}).get("state","")) == "" and not bool(_room.get("sync_unconfirmed",false)) and not bool(_room.get("pending",false)) and not _has_id(_room.get("ready_"+side), _viewer)

func _state_message(room: Dictionary) -> String:
	var execution: Dictionary = room.get("execution",{})
	var state := str(execution.get("state",""))
	var guide := _guide(room)
	var value := guide if not guide.is_empty() else copy("PREPARATION","ПІДГОТОВКА","PRZYGOTOWANIE")
	if room.get("execution_admission_error") == "EXECUTION_QUEUE_FULL":
		value = copy("SIMULATION QUEUE FULL · commitments retained","ЧЕРГА СИМУЛЯЦІЙ ЗАПОВНЕНА · вибір збережено","KOLEJKA SYMULACJI PEŁNA · wybór zachowany")
	elif state in ["QUEUED","RETRY_PENDING"]:
		value = Words.text("arena_execution_queued" if state == "QUEUED" else "arena_execution_retry")
		if execution.get("queue_position") != null:
			value += " · " + Words.text("arena_position", {"n":int(execution.queue_position)})
		if execution.get("queue_age_seconds") != null:
			value += " · %d s" % int(execution.queue_age_seconds)
	elif state == "RECOVERY_BLOCKED":
		value = copy("RECOVERY BLOCKED · roster locked","ВІДНОВЛЕННЯ ЗАБЛОКОВАНО · склад зафіксовано","ODZYSKIWANIE ZABLOKOWANE · skład zablokowany")
	elif state in ["LEASED","RUNNING","RESULT_READY"]:
		value = Words.text("arena_execution_running")
	elif bool(room.get("pending",false)):
		value = copy("SAVING SELECTION…","ЗБЕРЕЖЕННЯ ВИБОРУ…","ZAPISYWANIE WYBORU…")
	if bool(room.get("sync_unconfirmed",false)):
		value += "\n"+copy("RECONNECTING · last confirmed roster · selection paused","ВІДНОВЛЕННЯ З’ЄДНАННЯ · останній підтверджений склад · вибір призупинено","PONOWNE ŁĄCZENIE · ostatni potwierdzony skład · wybór wstrzymany")
	return value

static func _portrait(id: int) -> Texture2D:
	if _portraits.has(id): return _portraits[id]
	# Deterministic helmet portrait for heroes without authored portrait art.
	# Native vector geometry, cached once; names and state remain separate text.
	var visor := 9 + posmod(id,4)
	var svg := '<svg xmlns="http://www.w3.org/2000/svg" width="40" height="40" viewBox="0 0 40 40"><path d="M4 38v-8l9-5h14l9 5v8" fill="#17232d" stroke="#42d9ed"/><path d="M10 9l5-6h10l5 6v13l-6 7h-8l-6-7z" fill="#101820" stroke="#8de8f2" stroke-width="2"/><path d="M12 %dv6l8 3 8-3v-6z" fill="#2cbdd6"/><path d="M18 22h4v4h-4z" fill="#ffb34b"/></svg>' % visor
	var raster := Image.new()
	raster.load_svg_from_string(svg)
	var texture := ImageTexture.create_from_image(raster)
	_portraits[id] = texture
	return texture

func _inspector(side: String) -> PanelContainer:
	var panel := PanelContainer.new()
	panel.custom_minimum_size.x = 180
	var box := VBoxContainer.new()
	panel.add_child(box)
	_inspectors[side] = box
	return panel

func _show_details(side: String, hero: Dictionary) -> void:
	var box: VBoxContainer = _inspectors[side]
	for child in box.get_children():
		box.remove_child(child)
		child.queue_free()
	box.add_child(_label(copy("INSPECTOR", "ОГЛЯД", "PODGLĄD")+" / "+side.to_upper()))
	if hero.is_empty():
		box.add_child(_label(copy("Select a hero", "Оберіть героя", "Wybierz bohatera")))
		return
	var name_label := _label(str(hero.get("name", "")))
	name_label.custom_minimum_size.x = 150
	name_label.tooltip_text = name_label.text
	box.add_child(name_label)
	if hero.get("primary_role") != null:
		box.add_child(_label(Stats.role(hero.primary_role)))
	var hp := _label("")
	hp.name = "InspectorHp"
	hp.hide()
	box.add_child(hp)
	_hp_views.append([int(hero.get("id", 0)), hp])
	_show_hp()
	var approach := str(_room.get("arena_approaches",{}).get(str(int(hero.get("id",0))),""))
	if approach in ["pressure","protect"]:
		box.add_child(_label(Words.text("arena_plan_accepted") + " · " + Words.text("arena_press" if approach=="pressure" else "arena_protect")))
	var owner: Variant = hero.get("owner_id", hero.get("user_id"))
	if owner != null:
		box.add_child(_label(copy("Owner", "Власник", "Właściciel")+" #%d" % int(owner)))
	var stats: Dictionary = hero.get("stats", {})
	var captions := {"health":copy("Health","Здоров’я","Zdrowie"), "stamina":copy("Stamina","Витривалість","Wytrzymałość"), "defense":copy("Defense","Захист","Obrona")}
	for key: String in ["health","stamina","defense"]:
		var stat: Variant = stats.get(key,hero.get(key,"—"))
		box.add_child(_label("%s  %s" % [captions[key], String.num(stat) if stat is float else str(stat)]))
	var details := Button.new()
	details.text = copy("Equipment / skills ⓘ", "Спорядження / уміння ⓘ", "Wyposażenie / umiejętności ⓘ")
	details.add_theme_font_size_override("font_size", 12)
	details.tooltip_text = copy("Equipment", "Спорядження", "Wyposażenie")+":\n"+_names(hero.get("equipment",[]))+"\n\n"+copy("Skills", "Уміння", "Umiejętności")+":\n"+_names(hero.get("skills",[]))
	details.pressed.connect(func() -> void:
		var popup := AcceptDialog.new()
		popup.title = str(hero.get("name",""))
		popup.dialog_text = details.tooltip_text
		popup.size = Vector2i(500,300)
		popup.confirmed.connect(popup.queue_free)
		add_child(popup)
		popup.popup_centered()
	)
	box.add_child(details)
	if _viewer > 0 and int(hero.get("owner_id", hero.get("user_id", 0))) == _viewer:
		var profile := CombatProfileButton.new()
		box.add_child(profile)
		profile.bind_hero(hero, _profile_mode, false)

func _label(value: String) -> Label:
	var label := Label.new()
	label.text = value
	label.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	label.add_theme_font_size_override("font_size", 13)
	return label

static func copy(en: String, uk: String, pl: String) -> String:
	return {"en":en,"uk":uk,"pl":pl}.get(Words.current_locale(),en)

func _names(value: Variant) -> String:
	var names := PackedStringArray()
	if value is Array:
		for item: Variant in value:
			names.append(str(item.get("name",item.get("display_name",item.get("skill_code","—"))))) if item is Dictionary else names.append(str(item))
	elif value is Dictionary:
		for key: Variant in value: names.append(str(key)+": "+str(value[key]))
	return "\n".join(names) if not names.is_empty() else "—"
