extends Button
## Private owner disclosure. All prices, eligibility, timing and scores come from
## the server; display-only polling never submits or retries a command.
const Words := preload("res://scripts/ui/components/LessonWords.gd")
const Experience := preload("res://scripts/ui/experience/ExperienceStyle.gd")
const Names := preload("res://scripts/ui/experience/ExperienceText.gd")
const Identity := preload("res://scripts/generation/GenerationOperation.gd")
const Stats := preload("res://scripts/ui/components/StatPresentation.gd")
const ACTIVE := ["QUEUED", "LEASED", "RUNNING"]
const TERMINAL := ["COMPLETED", "FAILED", "CANCELLED"]

signal updated

var _hero_id := 0
var _epoch := 0
var _hero_name := ""
var _scope: Array = []
var _revision := 0
var _busy := false
var _pending := {}
var _data := {}
var _message := ""
var _overlay: CanvasLayer
var _card: PanelContainer
var _content: VBoxContainer
var _toolbar: HFlowContainer
var _refresh_button: Button
var _timer: Timer


func _ready() -> void:
	name = "HeroLesson"
	custom_minimum_size.y = 44
	theme_type_variation = "CompactButton"
	add_theme_font_size_override("font_size", 14)
	pressed.connect(open_lesson)
	AppState.session_changed.connect(clear)
	AppState.tokens_changed.connect(_reauthenticated)
	ServerConfig.connection_changed.connect(clear)
	EventBus.active_hero_changed.connect(_selection_changed)
	visibility_changed.connect(_visibility_changed)
	_timer = Timer.new()
	_timer.one_shot = true
	_timer.timeout.connect(_refresh)
	add_child(_timer)
	set_process_unhandled_key_input(false)
	hide()


func _context() -> Array:
	return [ServerConfig.base_url(), AppState.user_id(), AppState.session_epoch(), AppState.active_hero_id()]


func _valid(ticket: int) -> bool:
	return is_inside_tree() and ticket == _revision and _hero_id > 0 and AppState.is_logged_in() and _scope == _context()


func _selection_changed(hid: int) -> void:
	if hid != _hero_id:
		clear()


func clear(_uid: int = 0) -> void:
	_revision += 1
	_busy = false
	_pending = {}
	_data = {}
	_scope = []
	_hero_id = 0
	_epoch = 0
	_hero_name = ""
	_message = ""
	text = ""
	tooltip_text = ""
	_close()
	hide()


func bind_hero(hero: Dictionary) -> void:
	clear()
	var uid := AppState.user_id()
	var hid := int(hero.get("id", 0))
	# HeroRead is owner-only and may omit owner_id. A mismatch still fails
	# closed, and no UI appears without the authenticated availability read.
	if uid <= 0 or hid <= 0 or not AppState.is_logged_in() or hero.get("owner_id",uid) != uid or AppState.active_hero_id() != hid:
		return
	if Stats.number(hero.get("owner_epoch")) == null or hero.owner_epoch < 1:
		return
	_scope = _context()
	_hero_id = hid
	_epoch = int(hero.owner_epoch)
	_hero_name = str(hero.get("name", ""))
	_refresh()


func _reauthenticated() -> void:
	if not _valid(_revision):
		clear()
		return
	# A refresh token may resolve while the original command awaits a reply.
	# Invalidate the reply, retain only the scoped intent, and reconcile by GET.
	_revision += 1
	_busy = false
	_data = {}
	_refresh.call_deferred()


func _path() -> String:
	return "/heroes/%d/training" % _hero_id


func _read(path: String) -> Dictionary:
	return await NetworkManager.get_json(path)


func _write(path: String, payload: Dictionary, key: String) -> Dictionary:
	return await NetworkManager.post_json(path, payload, PackedStringArray(["Idempotency-Key: " + key]))


func _matches_session(value: Variant) -> bool:
	return value is Dictionary and value.get("schema") == "lesson_v1" and value.get("hero_id") == _hero_id \
		and value.get("owner_epoch") == _epoch and value.get("id") is String and not value.id.is_empty() \
		and (value.get("state") in ACTIVE or value.get("state") in TERMINAL)


func _session() -> Dictionary:
	var value: Variant = _data.get("session")
	return value if _matches_session(value) else {}


func _refresh() -> void:
	if _busy or not _valid(_revision):
		return
	_busy = true
	_revision += 1
	var ticket := _revision
	var current := _session()
	# Query a known active session first. A terminal transition needs a fresh
	# account entitlement and progress projection in the same display refresh.
	if current.get("state") in ACTIVE and _pending.is_empty():
		# Keep the current progress visible while polling, not a row of
		# loading text on every heartbeat. Never let a poll race a POST.
		if is_instance_valid(_overlay):
			_refresh_button.disabled = true
			for child in _toolbar.get_children():
				if child is Button:
					child.disabled = true
		var status := await _read("/training/" + str(current.id).uri_encode())
		if not _valid(ticket):
			return
		if status.get("ok") == true and _matches_session(status) and status.id == current.id and status.state in ACTIVE:
			_data.session = status
			_finish()
			return
	else:
		_render()
	var response := await _read(_path())
	if not _valid(ticket):
		return
	var code := int(response.get("_status_code", 0))
	if response.get("ok") != true:
		if code in [401, 403, 404]:
			clear()
			return
		_data = {}
		_finish("lost")
		return
	# The lesson switch and the learned-tactic switch are independent. If the
	# server returns progress only, the owner can still inspect or roll back.
	if not response.get("enabled") is bool or response.get("schema") != "training_v1" or response.get("hero_id") != _hero_id \
			or response.get("owner_epoch") != _epoch or response.get("mode") != "one_v_one" or response.get("capability") != "active_dodge" \
			or response.get("quota") not in ["AVAILABLE", "HELD", "CONSUMED"] or not response.get("progress") is Dictionary \
			or not response.get("sources") is Array or (response.get("session") != null and not _matches_session(response.session)):
		clear()
		return
	_data = response
	var session := _session()
	if not _pending.is_empty():
		if (_pending.kind == "accept" and not session.is_empty() and session.id != _pending.previous) \
				or (_pending.kind == "cancel" and session.get("id") == _pending.previous and session.state in TERMINAL) \
				or (_pending.kind == "policy" and _data.progress.get("policy_revision") == _pending.body.revision):
			_pending = {}
	_finish("lost" if not _pending.is_empty() else "")


func _finish(message: String = "") -> void:
	_busy = false
	_message = message
	if not _data.is_empty():
		var session := _session()
		text = Words.word("open" if _data.enabled else "progress_only")
		if session.get("state") in ACTIVE:
			text += " · " + Words.word(session.state)
		tooltip_text = Words.word("title") + " · " + Words.word(_data.quota)
		show()
	_render()
	if is_instance_valid(_overlay) and (_session().get("state") in ACTIVE or _message == "lost"):
		_timer.start(3.0)
	updated.emit()


func _command(kind: String, path: String, body: Dictionary) -> void:
	if _busy or not _pending.is_empty() or not _valid(_revision):
		return
	_pending = {"kind":kind, "path":path, "body":body.duplicate(true),
		"key":Identity.new_operation_id(), "previous":_session().get("id", "")}
	await _submit()


func _submit() -> void:
	if _pending.is_empty() or _busy or not _valid(_revision):
		return
	_timer.stop()
	_busy = true
	_revision += 1
	var ticket := _revision
	var command := _pending.duplicate(true)
	_render()
	var reply := await _write(command.path, command.body, command.key)
	if not _valid(ticket):
		return
	_busy = false
	var code := int(reply.get("_status_code", 0))
	if code in [401, 403, 404] and not reply.get("_auth_recovered", false):
		clear()
		return
	if reply.get("ok") == true and (command.kind == "policy" or _matches_session(reply)):
		_pending = {}
	elif code >= 400 and code < 500 and not reply.get("_auth_recovered", false) and code not in [408, 429]:
		_pending = {}
		_data = {}
		_finish("changed")
		return
	# Ambiguous transport results never generate a new key or an automatic POST.
	await _refresh()


func _visibility_changed() -> void:
	if not is_visible_in_tree():
		_close()


func _unhandled_key_input(event: InputEvent) -> void:
	if event.is_action_pressed("ui_cancel") and is_instance_valid(_overlay):
		get_viewport().set_input_as_handled()
		_close()


func _close() -> void:
	if is_instance_valid(_timer):
		_timer.stop()
	set_process_unhandled_key_input(false)
	if is_instance_valid(_overlay):
		_overlay.hide()
		_overlay.queue_free()
	_overlay = null
	_card = null
	_content = null
	_toolbar = null
	_refresh_button = null


func open_lesson() -> void:
	if not _valid(_revision) or not is_visible_in_tree():
		clear()
		return
	_close()
	_overlay = CanvasLayer.new()
	_overlay.name = "HeroLessonLayer"
	_overlay.layer = 84
	add_child(_overlay)
	var shade := ColorRect.new()
	shade.color = Color(0.01, 0.025, 0.055, 0.92)
	shade.mouse_filter = Control.MOUSE_FILTER_STOP
	_overlay.add_child(shade)
	shade.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_card = PanelContainer.new()
	_card.name = "LessonCard"
	_card.theme = ThemeController.grid_theme
	_card.add_theme_stylebox_override("panel", Experience.panel(Palette.CYAN))
	shade.add_child(_card)
	shade.resized.connect(_fit_card)
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 10)
	_card.add_child(box)
	var name_label := Experience.label(_hero_name, 18, Palette.TEXT_BRIGHT)
	name_label.name = "LessonHero"
	name_label.autowrap_mode = TextServer.AUTOWRAP_OFF
	name_label.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	name_label.tooltip_text = _hero_name
	box.add_child(name_label)
	box.add_child(Experience.label(Words.word("title"), 21, Palette.CYAN))
	var scroll := ScrollContainer.new()
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	box.add_child(scroll)
	_content = VBoxContainer.new()
	_content.add_theme_constant_override("separation", 9)
	_content.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	scroll.add_child(_content)
	_content.minimum_size_changed.connect(_fit_card, CONNECT_DEFERRED)
	var controls := HBoxContainer.new()
	controls.add_theme_constant_override("separation", 10)
	box.add_child(controls)
	_toolbar = HFlowContainer.new()
	_toolbar.add_theme_constant_override("h_separation", 10)
	_toolbar.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	controls.add_child(_toolbar)
	_refresh_button = Experience.button(Words.word("refresh"), _refresh)
	_refresh_button.name = "LessonRefresh"
	controls.add_child(_refresh_button)
	var close := Experience.button(Words.word("close"), _close)
	close.name = "LessonClose"
	controls.add_child(close)
	set_process_unhandled_key_input(true)
	close.grab_focus()
	_render()
	_fit_card()
	_refresh()


func _fit_card() -> void:
	if not is_instance_valid(_card) or not is_instance_valid(_content):
		return
	var available := (_card.get_parent() as Control).size
	# Fit the body after localization and wrapping. The controls stay outside
	# the vertical scroll area even when the owner has many equipment sources.
	var height := maxf(290.0, _card.get_combined_minimum_size().y + _content.get_combined_minimum_size().y + 16.0)
	if _busy:
		height = maxf(height, _card.size.y)
	_card.size = Vector2(minf(760.0, available.x - 48.0), minf(height, available.y - 44.0))
	_card.position = ((available - _card.size) * 0.5).floor()


func _line(value: String, color := Palette.TEXT_SECONDARY, tag: String = "") -> void:
	var line := Experience.label(value, 16, color)
	if not tag.is_empty():
		line.name = tag
	_content.add_child(line)


func _button(key: String, node_name: String, action: Callable) -> void:
	# A deferred pressed signal must never submit the old hero's offer
	# from a replacement panel or a later server response.
	var ticket := _revision
	var view := _overlay
	var guarded := func() -> void:
		if _valid(ticket) and is_instance_valid(view) and view == _overlay:
			action.call()
	var button := Experience.button(Words.word(key), guarded, true)
	button.name = node_name
	_toolbar.add_child(button)


func _render() -> void:
	if not is_instance_valid(_overlay):
		return
	for parent: Control in [_content, _toolbar]:
		for child in parent.get_children():
			parent.remove_child(child)
			child.queue_free()
	_refresh_button.disabled = _busy
	if _busy:
		_line(Words.word("loading"), Palette.CYAN)
		return
	if not _message.is_empty():
		_line(Words.word(_message), Palette.ORANGE)
	if not _pending.is_empty():
		_button("retry", "LessonRetry", _submit)
	if _data.is_empty():
		return
	var gear := PackedStringArray()
	for source: Dictionary in _data.sources:
		gear.append("%s #%s" % [Names.equipment_slot(str(source.get("slot",""))), str(source.get("item_instance_id","—"))])
	var reason := str(_data.get("reason", "unavailable")).to_lower()
	var quota := Words.word(_data.quota)
	if reason not in ["held","consumed"]:
		quota += " · " + Words.word(reason)
	elif _session().is_empty():
		quota = Words.word(reason)
	_line(quota, Palette.CYAN, "LessonQuota")
	_line("%s: %s" % [Words.word("gear"), ", ".join(gear) if not gear.is_empty() else Words.word("none")])
	var progress: Dictionary = _data.progress
	_line("%s: %s · %s: %s · %s: %s" % [
		Words.word("xp"), Stats.format_number(progress.get("battle_xp")),
		Words.word("mastery"), Stats.format_number(progress.get("mastery")),
		Words.word("revision"), _revision_label(int(progress.get("policy_revision",0)))], Palette.TEXT_BRIGHT, "LessonProgress")
	var session := _session()
	if not session.is_empty():
		_status(session)
	if not _pending.is_empty():
		return
	if _data.enabled and _data.get("eligible") == true and _data.quota == "AVAILABLE" and _data.get("offer") is Dictionary:
		var offer: Dictionary = _data.offer
		if offer.get("id") is String and not offer.id.is_empty():
			_line(Words.word("terms"))
			_line((Words.word("offer") % [int(offer.get("blocks", 0)), _timestamp(offer.get("expires_at"))]) + " · " + Words.word("pending"))
			_button("accept", "LessonAccept", _command.bind("accept", _path()+"/accept", {"offer_id":offer.id}))
	if session.get("state") in ACTIVE:
		if session.state in ["QUEUED", "LEASED"] and session.get("started_at") == null:
			_button("cancel", "LessonCancel", _command.bind("cancel", "/training/"+str(session.id).uri_encode()+"/cancel", {}))
		return
	if _data.reason == "busy" or not progress.get("approved_revisions") is Array:
		return
	var revisions := OptionButton.new()
	revisions.name = "LessonRevisions"
	for revision: Variant in progress.approved_revisions:
		if Stats.number(revision) != null and int(revision) != int(progress.get("policy_revision", 0)):
			revisions.add_item(_revision_label(int(revision)), int(revision))
	if revisions.item_count == 0:
		revisions.free()
		return
	_toolbar.add_child(revisions)
	_line(Words.word("no_award"))
	_button("restore", "LessonRestore", func() -> void:
		_command("policy", _path()+"/policy", {"revision":revisions.get_selected_id(), "owner_epoch":_epoch}))


func _revision_label(revision: int) -> String:
	return Words.word("original") if revision == 0 else "v%d" % revision


func _timestamp(value: Variant) -> String:
	if value == null:
		return "—"
	return str(value).replace("T", " ").replace("+00:00"," UTC").replace("Z"," UTC")


func _status(session: Dictionary) -> void:
	_line("%s · %s %d / %d" % [Words.word(session.state), Words.word("blocks"),
		int(session.get("block", 0)), int(session.get("blocks", 0))], Palette.CYAN, "LessonState")
	if session.get("started_at") != null:
		_line(Words.word("started") + ": " + _timestamp(session.started_at))
	if session.state in ["QUEUED", "LEASED"]:
		var waiting := str(session.get("wait_reason", ""))
		_line(Words.word("battle" if waiting in ["combat", "battle", "arena", "raid"] else "wait") + (" · " + Words.word("pending") if session.get("started_at") == null else ""))
	if session.get("completed_at") != null:
		_line(Words.word("completed") + ": " + _timestamp(session.completed_at))
	# Only while the free lesson is really back: another hero may have used it since.
	if session.state == "FAILED" and _data.quota == "AVAILABLE":
		_line(Words.word("failed_few" if session.get("wait_reason") == "NO_VERIFIED_OPPORTUNITIES" else "failed_other"), Palette.ORANGE, "LessonFailure")
	var report: Variant = session.get("report")
	if session.state != "COMPLETED" or not report is Dictionary:
		return
	_line(Words.word("details"), Palette.CYAN)
	_line("%s: %s / %s · %s: %s / %s" % [
		Words.word("before"), Stats.format_number(report.before.successes), Stats.format_number(report.before.opportunities),
		Words.word("after"), Stats.format_number(report.after.successes), Stats.format_number(report.after.opportunities)], Palette.TEXT_BRIGHT, "LessonComparison")
	for pair: Array in [["opportunities","attempts"], ["successes","false_reactions"], ["late","insufficient_stamina"]]:
		_line("%s: %s · %s: %s" % [Words.word(pair[0]), Stats.format_number(report.get(pair[0])),
			Words.word(pair[1]), Stats.format_number(report.get(pair[1]))])
	_line(Words.word("gain") % Stats.format_number(report.mastery), Palette.TEXT_BRIGHT, "LessonMastery")
	_line(Words.word("accepted" if report.get("promoted") == true else str(report.get("reason","no_benefit")).to_lower()), Palette.TEXT_SUCCESS if report.get("promoted") == true else Palette.ORANGE, "LessonDecision")
