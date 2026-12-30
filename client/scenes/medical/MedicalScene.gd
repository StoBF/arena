extends Control
## The existing M0/HP commands only. No injury, price, timer or recovery simulation.
## While HP persists after battles the server also sends its share, time and price.
const Stats := preload("res://scripts/ui/components/StatPresentation.gd")
const Words := preload("res://scripts/ui/experience/ExperienceText.gd")
const Style := preload("res://scripts/ui/experience/ExperienceStyle.gd")
const Sponsor := preload("res://scripts/ui/experience/SponsorPlacement.gd")
const HeroHp := preload("res://scripts/ui/components/HeroHp.gd")
var _selector: OptionButton
var _state: VBoxContainer
var _status: Label
var _note: Label
var _recovery_timer: Timer
var _refresh: Button
var _confirm: ConfirmationDialog
var _heroes: Array = []
var _hero_id := 0
var _revision := 0
var _pending := false
var _confirmation: Dictionary = {}
var _operation_keys: Dictionary = {}
var _last_operation_message := ""

func _ready() -> void:
	theme = ThemeController.grid_theme
	_build_ui()
	HeroManager.heroes_loaded.connect(_on_heroes_loaded)
	HeroManager.hero_load_failed.connect(_on_load_failed)
	_load_data()

func _build_ui() -> void:
	var background := ColorRect.new()
	background.name = "MedicalBackground"
	background.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	background.color = Style.BG
	add_child(background)
	var margin := MarginContainer.new()
	margin.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	for key: String in ["margin_left", "margin_right", "margin_top", "margin_bottom"]:
		margin.add_theme_constant_override(key, 14)
	add_child(margin)
	var root := VBoxContainer.new()
	root.add_theme_constant_override("separation", 10)
	margin.add_child(root)
	root.add_child(Style.header("medical"))
	var controls := HBoxContainer.new()
	root.add_child(controls)
	_selector = OptionButton.new()
	_selector.name = "MedicalHeroSelector"
	_selector.custom_minimum_size.y = 44
	_selector.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_selector.clip_text = true
	_selector.item_selected.connect(_on_selected)
	controls.add_child(_selector)
	_refresh = Style.button(Words.text("refresh"), _refresh_state)
	_refresh.name = "RefreshMedicalButton"
	controls.add_child(_refresh)
	controls.add_child(Style.button(Words.text("back"), func() -> void: UIManager.navigate_to("PlayerHub")))
	_note = Style.label(Words.text("medical_note"), 14)
	root.add_child(_note)
	_status = Style.label(Words.text("loading"), 14, Style.GOLD)
	_status.name = "MedicalStatus"
	root.add_child(_status)
	var scroll := ScrollContainer.new()
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	root.add_child(scroll)
	_state = VBoxContainer.new()
	_state.name = "MedicalState"
	_state.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_state.add_theme_constant_override("separation", 10)
	scroll.add_child(_state)
	var sponsor := Sponsor.new()
	root.add_child(sponsor)
	sponsor.configure("healing", "healing_banner")
	_confirm = ConfirmationDialog.new()
	_confirm.name = "ConfirmMedicalOperation"
	_confirm.title = Words.text("confirm")
	_confirm.min_size = Vector2i(520, 180)
	_confirm.confirmed.connect(_execute_confirmed)
	_confirm.canceled.connect(func() -> void: _confirmation.clear())
	add_child(_confirm)
	_recovery_timer = Timer.new()
	_recovery_timer.one_shot = true
	_recovery_timer.timeout.connect(_on_recovery_timer)
	add_child(_recovery_timer)

func _load_data() -> void:
	_on_heroes_loaded(HeroManager.get_heroes())
	HeroManager.load_heroes()

func _on_heroes_loaded(heroes: Array) -> void:
	var remembered := _hero_id if _hero_id > 0 else AppState.active_hero_id()
	_heroes.clear()
	_selector.clear()
	for raw: Variant in heroes:
		if not raw is Dictionary or int(raw.get("owner_id", AppState.user_id())) != AppState.user_id():
			continue
		_heroes.append(raw.duplicate(true))
		_selector.add_item(str(raw.get("name", "Hero")))
		_selector.set_item_metadata(_selector.item_count - 1, int(raw.get("id", 0)))
		if int(raw.get("id", 0)) == remembered:
			_selector.select(_selector.item_count - 1)
	if _selector.item_count == 0:
		_hero_id = 0
		_clear_state()
		_status.text = Words.text("select")
		_status.show()
		return
	var selected_id := int(_selector.get_item_metadata(maxi(0, _selector.selected)))
	# An unrelated roster refresh must not invalidate an open paid quote.
	# This scene fetches medical state on selection, explicit refresh and every
	# completed local command; same-ID roster updates only rebuild the selector.
	if selected_id != _hero_id or _hero_id <= 0:
		_on_selected(maxi(0, _selector.selected))

func _on_load_failed(error: String) -> void:
	_status.text = Words.text("network_error")
	_status.show()
	_status.tooltip_text = error

func _on_selected(index: int) -> void:
	if index < 0 or index >= _selector.item_count:
		return
	_hero_id = int(_selector.get_item_metadata(index))
	_last_operation_message = ""
	AppState.set_active_hero_id(_hero_id)
	_revision += 1
	_confirmation.clear()
	_confirm.hide()
	_refresh_state()

func _refresh_state() -> void:
	if _hero_id <= 0 or _pending:
		return
	_revision += 1
	var revision := _revision
	var request_user := AppState.user_id()
	var request_token := AppState.access_token()
	var request_hero := _hero_id
	_refresh.disabled = true
	_disable_state_actions()
	_status.text = Words.text("loading")
	_status.show()
	var hero: Dictionary = await NetworkManager.get_json(ApiRoutes.HEROES_BY_ID % request_hero)
	if not _current(revision, request_user, request_token, request_hero):
		return
	var medical: Dictionary = await NetworkManager.get_json("/healing/%d/status" % request_hero)
	if not _current(revision, request_user, request_token, request_hero):
		return
	_refresh.disabled = false
	if not hero.get("ok", false) or not medical.get("ok", false):
		_status.text = Words.text("network_error")
		_status.tooltip_text = str(medical.get("error", hero.get("error", "")))
		_clear_state()
		return
	_render_state(hero, medical)
	_status.text = _last_operation_message
	_status.tooltip_text = ""
	_status.visible = not _last_operation_message.is_empty()

func _current(revision: int, user: int, token: String, hero: int) -> bool:
	return is_inside_tree() and not is_queued_for_deletion() and revision == _revision and user == AppState.user_id() and token == AppState.access_token() and hero == _hero_id

func _clear_state() -> void:
	for child: Node in _state.get_children():
		_state.remove_child(child)
		child.queue_free()

func _disable_state_actions() -> void:
	for button: Button in _state.find_children("*", "Button", true, false):
		button.disabled = true

func _render_state(hero: Dictionary, medical: Dictionary) -> void:
	_clear_state()
	var unavailable := bool(hero.get("is_dead", false)) or bool(hero.get("is_permadead", false)) or bool(hero.get("is_on_auction", false)) or bool(hero.get("is_deleted", false))
	var summary := PanelContainer.new()
	summary.add_theme_stylebox_override("panel", Style.panel(Style.CYAN))
	_state.add_child(summary)
	var box := VBoxContainer.new()
	summary.add_child(box)
	box.add_child(Style.label(str(hero.get("name", "—")), 22, Style.GOLD))
	var hp_summary := Style.label("%s · %s" % [Stats.hp_text(hero), Stats.condition(medical.get("condition"))], 16, Style.CYAN)
	hp_summary.tooltip_text = Stats.tooltip(hero, "current_hp") + "\n\n" + Stats.tooltip(hero, "max_hp")
	hp_summary.name = "MedicalHPSummary"
	box.add_child(hp_summary)
	var kept := HeroHp.of(hero)
	_note.text = Words.text("medical_note") if kept.is_empty() else HeroHp.text("medical_note")
	var hp: Button
	if kept.is_empty():
		hp = Style.button(Words.text("restore_hp"), func() -> void: _request_confirmation("hp", {}, Words.text("medical_note")))
		hp.disabled = unavailable or _pending
	else:
		hp = _paid_restore(hero, kept, unavailable, box)
	hp.name = "RestoreHPButton"
	box.add_child(hp)
	var active_by_part: Dictionary = {}
	for raw: Variant in medical.get("active_heals", []):
		if raw is Dictionary:
			active_by_part[str(raw.get("part_name", ""))] = raw
	for raw: Variant in medical.get("body_parts", []):
		if not raw is Dictionary:
			continue
		var part: Dictionary = raw
		var code := str(part.get("part", ""))
		var panel := PanelContainer.new()
		panel.add_theme_stylebox_override("panel", Style.panel())
		_state.add_child(panel)
		var row := HBoxContainer.new()
		panel.add_child(row)
		var text := Style.label("%s · %s" % [Words.medical(code), Words.medical(part.get("status", "—"))], 14, Style.CYAN)
		text.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		row.add_child(text)
		if active_by_part.has(code):
			var order: Dictionary = active_by_part[code]
			text.text += "\n%s %s · %s" % [Words.scalar(order.get("remaining_sec")), Words.text("seconds_short"), str(order.get("completes_at", "—"))]
			var cost: Variant = order.get("speedup_gold_cost")
			if cost != null:
				var hours := ceili(float(order.get("remaining_sec", 0)) / 3600.0)
				var accelerate := Style.button("%s · %s %s" % [Words.text("speedup_treatment"), Words.scalar(cost), Words.text("gold")], func() -> void: _request_confirmation("speedup", {"order_id": int(order.get("order_id", 0)), "hours": maxi(1, hours)}, "%s %s · %s" % [Words.scalar(cost), Words.text("gold"), Words.medical(code)]))
				accelerate.name = "Speedup_%s" % code
				accelerate.disabled = unavailable or _pending
				row.add_child(accelerate)
		elif not bool(part.get("requires_review", true)) and part.get("heal_cost_gold") != null and part.get("heal_duration_sec") != null and str(part.get("status")) == "injured":
			var quote := "%s %s · %s %s" % [Words.scalar(part.get("heal_cost_gold")), Words.text("gold"), Words.scalar(part.get("heal_duration_sec")), Words.text("seconds_short")]
			var treat := Style.button("%s · %s" % [Words.text("treat"), quote], func() -> void: _request_confirmation("start", {"part_name": code}, "%s\n%s" % [Words.medical(code), quote]))
			treat.name = "Treat_%s" % code
			treat.disabled = unavailable or _pending
			row.add_child(treat)
		elif bool(part.get("requires_review", false)):
			text.text += " · " + Words.text("review")
	var history := Style.label(Words.text("history").to_upper(), 13, Style.GOLD)
	_state.add_child(history)
	for raw: Variant in medical.get("healing_history", []):
		if raw is Dictionary:
			_state.add_child(Style.label("#%s · %s · %s · %s %s\n%s%s" % [Words.scalar(raw.get("order_id")), Words.medical(raw.get("part_name", "—")), Words.medical(raw.get("status", "—")), Words.scalar(raw.get("gold_spent")), Words.text("gold"), str(raw.get("completes_at", "—")), " · " + Words.text("projected") if bool(raw.get("completion_projected", false)) else ""], 12))

func _paid_restore(hero: Dictionary, kept: Dictionary, unavailable: bool, box: VBoxContainer) -> Button:
	var line := Style.label(HeroHp.detail(hero), 16, HeroHp.color(hero))
	line.name = "MedicalHPRecovery"
	box.add_child(line)
	var price := int(kept.restore_gold) if kept.get("restore_gold") != null else 0
	if not HeroHp.partial(hero) or price <= 0:
		_recovery_timer.stop()
		var full := Style.button(HeroHp.text("restore_full") if not HeroHp.partial(hero) else Words.text("restore_hp"), func() -> void: pass)
		full.disabled = true
		# An unanswered payment is settled now; the next loss is a new purchase.
		for key: String in _operation_keys.keys():
			if key.begins_with("/healing/%d/restore-hp:" % _hero_id):
				_operation_keys.erase(key)
		return full
	# HP returns by itself: read it again in a minute, or as soon as it is full.
	_recovery_timer.start(clampf(float(kept.get("seconds_to_full", 60)) + 1.0, 5.0, 60.0))
	var restore := Style.button(HeroHp.text("restore") % price, func() -> void: _request_confirmation("hp_paid", {"max_gold": price}, HeroHp.text("restore_note") % price))
	restore.disabled = unavailable or _pending
	return restore

func _on_recovery_timer() -> void:
	# An open question or a command under way must keep the quote it was given.
	if _pending or not _confirmation.is_empty() or not NetworkManager.polling_allowed():
		_recovery_timer.start(10.0)
	else:
		_refresh_state()

func _request_confirmation(kind: String, payload: Dictionary, description: String) -> void:
	if _pending or _refresh.disabled or _hero_id <= 0:
		return
	_confirmation = {"kind": kind, "payload": payload.duplicate(true), "hero_id": _hero_id, "user_id": AppState.user_id(), "token": AppState.access_token(), "revision": _revision}
	_confirmation["owner_epoch"] = int(HeroManager.find_hero(_hero_id).get("owner_epoch", 0))
	_confirm.dialog_text = "%s\n\n%s" % [description, Words.text("operation_note")]
	_confirm.popup_centered()

func _execute_confirmed() -> void:
	var command := _confirmation.duplicate(true)
	_confirmation.clear()
	if command.is_empty() or _pending or not _current(int(command.revision), int(command.user_id), str(command.token), int(command.hero_id)):
		return
	_pending = true
	_status.text = Words.text("loading")
	_status.show()
	_selector.disabled = true
	_refresh.disabled = true
	_disable_state_actions()
	var kind := str(command.kind)
	var payload: Dictionary = command.payload
	var path := "/heroes/%d/heal" % _hero_id
	if kind == "start":
		path = "/healing/%d/start" % _hero_id
	elif kind == "hp_paid":
		path = "/healing/%d/restore-hp" % _hero_id
	elif kind == "speedup":
		path = "/healing/orders/%d/speedup" % int(payload.order_id)
		payload.erase("order_id")
	if int(command.owner_epoch) > 1:
		if kind == "hp":
			path += "?expected_owner_epoch=%d" % int(command.owner_epoch)
		else:
			payload["expected_owner_epoch"] = int(command.owner_epoch)
	var key := "%s:%s" % [path, JSON.stringify(payload)]
	if not _operation_keys.has(key):
		_operation_keys[key] = "godot-medical-%d-%d" % [AppState.user_id(), Time.get_ticks_usec()]
	if kind != "hp":
		payload["operation_id"] = str(_operation_keys[key])
	var result: Dictionary = await NetworkManager.post_json(path, payload)
	if not _current(int(command.revision), int(command.user_id), str(command.token), int(command.hero_id)):
		return
	_status.show()
	_last_operation_message = str(result.get("error", Words.text("operation_failed"))) if not result.get("ok", false) else Words.text("operation_confirmed")
	if kind == "hp_paid" or not HeroHp.refusal(result).is_empty():
		_last_operation_message = _restore_message(result)
	_status.text = _last_operation_message
	if result.get("ok", false):
		_operation_keys.erase(key)
		HeroManager.load_heroes()
		var me: Dictionary = await NetworkManager.get_json(ApiRoutes.AUTH_ME)
		if not _current(int(command.revision), int(command.user_id), str(command.token), int(command.hero_id)):
			return
		if me.get("ok", false):
			AppState.consume_authenticated_me_response(me)
	# Keep actions locked through the follow-up account read. Releasing them
	# earlier lets a new quote race this command's own authoritative refresh.
	_pending = false
	_selector.disabled = false
	_refresh_state()

func _restore_message(result: Dictionary) -> String:
	if result.get("ok", false):
		return HeroHp.text("restored") % int(result.get("charged_gold", 0))
	var reason := HeroHp.refusal(result)
	return reason if not reason.is_empty() else Words.text("operation_failed")

func _exit_tree() -> void:
	_revision += 1
	if HeroManager.heroes_loaded.is_connected(_on_heroes_loaded):
		HeroManager.heroes_loaded.disconnect(_on_heroes_loaded)
	if HeroManager.hero_load_failed.is_connected(_on_load_failed):
		HeroManager.hero_load_failed.disconnect(_on_load_failed)
