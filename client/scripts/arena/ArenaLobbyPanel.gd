extends VBoxContainer
## Real matchmaking controls; the caller owns room navigation, never the test driver.
const Text := preload("res://scripts/arena/ArenaText.gd")
const Stats := preload("res://scripts/ui/components/StatPresentation.gd")
const HeroHp := preload("res://scripts/ui/components/HeroHp.gd")
const CommandId := preload("res://scripts/generation/GenerationOperation.gd")
signal room_found(room: Dictionary)
signal resume_available(room: Dictionary)
signal feedback(key: String)
var hero_list: ItemList
var find_button: Button
var refresh_button: Button
var cancel_button: Button
var status_label: Label
var hp_warning: Label
var selected_hero_id := 0
var chosen_team: Array[int] = []
var approach: OptionButton
var approach_help: Label
var _approach_row: HBoxContainer
var _strategy := "pressure"
var _allowed := false
var _submitted := false
var _submitted_hero_id := 0
var _operation_key := ""
var _operation_supported := false
var _misses := 0
var _next_read_ms := 0
const MAX_UNCERTAIN_READS := 8
var _matched_room_id := 0
var _queue_id := 0
var waiting := false
var busy := false
var mode := "one_v_one"
var last_submit_response: Dictionary = {}
var _revision := 0
var _polling := false
var _timer: Timer
var _heroes: Array = []
var _available_by_id: Dictionary = {}

func _ready() -> void:
	name = "MatchmakingPanel"
	add_theme_constant_override("separation", 8)
	var title := Label.new()
	title.name = "QueueTitle"
	title.add_theme_font_size_override("font_size", 22)
	add_child(title)
	hero_list = ItemList.new()
	hero_list.name = "QueueHeroList"
	hero_list.custom_minimum_size.y = 108
	hero_list.item_selected.connect(_select_hero)
	hero_list.multi_selected.connect(_select_team_member)
	add_child(hero_list)
	hp_warning = HeroHp.warning_label("QueueHpWarning")
	add_child(hp_warning)
	_approach_row = HBoxContainer.new()
	add_child(_approach_row)
	approach = OptionButton.new()
	approach.name = "ArenaApproach"
	approach.custom_minimum_size = Vector2(188, 38)
	approach.item_selected.connect(func(index: int) -> void:
		if not waiting and not busy and _allowed:
			_strategy = str(approach.get_item_metadata(index))
			_update_approach()
	)
	_approach_row.add_child(approach)
	approach_help = Label.new()
	approach_help.name = "ArenaApproachHelp"
	approach_help.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	approach_help.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_approach_row.add_child(approach_help)
	_approach_row.hide()
	var actions := HBoxContainer.new()
	add_child(actions)
	find_button = Button.new()
	find_button.name = "FindBattleBtn"
	find_button.custom_minimum_size = Vector2(200, 42)
	find_button.pressed.connect(_find_battle)
	actions.add_child(find_button)
	refresh_button = Button.new()
	refresh_button.name = "QueueRefreshBtn"
	refresh_button.pressed.connect(_manual_reconcile)
	actions.add_child(refresh_button)
	cancel_button = Button.new()
	cancel_button.name = "QueueCancelBtn"
	cancel_button.pressed.connect(_cancel_queue)
	actions.add_child(cancel_button)
	status_label = Label.new()
	status_label.name = "QueueStatus"
	status_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	add_child(status_label)
	_timer = Timer.new()
	_timer.wait_time = 2.0
	_timer.timeout.connect(_poll_ticket)
	add_child(_timer)
	_timer.start()
	refresh_text()

func refresh_text() -> void:
	if hero_list == null:
		return
	$QueueTitle.text = Text.text("arena_select_heroes")
	_update_approach()
	find_button.text = Text.text("arena_find_battle")
	refresh_button.text = Text.text("arena_reconnect")
	cancel_button.text = Text.text("arena_cancel_search")
	status_label.text = Text.text("arena_queue_waiting" if waiting else ("arena_choose_hero" if mode == "one_v_one" else "arena_manual_five"))
	show_heroes(_heroes)
	_update_buttons()

func set_mode(value: String) -> void:
	if mode != value:
		_revision += 1
		_polling = false
		busy = false
		selected_hero_id = 0
		chosen_team.clear()
	mode = value
	hero_list.select_mode = ItemList.SELECT_TOGGLE if mode == "five_v_five" else ItemList.SELECT_SINGLE
	find_button.visible = mode == "one_v_one"
	refresh_text()

func configure_approach(response: Dictionary) -> void:
	_operation_supported = response.get("ok",false) and response.get("queue_operation_supported", false)
	var choices: Variant = response.get("approaches")
	var was_allowed := _allowed
	_allowed = response.get("ok") == true and response.get("enabled") == true and choices is Array and choices.has("pressure") and choices.has("protect")
	if _allowed and not was_allowed and response.get("default") in ["pressure", "protect"]:
		_strategy = str(response.default)
	_update_approach()

func _update_approach() -> void:
	_approach_row.visible = _allowed
	approach.clear()
	for k in ["pressure", "protect"]:
		approach.add_item(Text.text("arena_press" if k == "pressure" else "arena_protect"))
		approach.set_item_metadata(approach.item_count - 1, k)
	approach.select(1 if _strategy == "protect" else 0)
	approach_help.text = Text.text("arena_protect_hint" if _strategy == "protect" else "arena_press_hint")
	approach.tooltip_text = Text.text("arena_first_plan") + " · " + approach_help.text

func attach_approach(body: Dictionary) -> void:
	if _allowed:
		body["arena_approach"] = _strategy

func selected_roster() -> Array[int]:
	if mode == "five_v_five":
		return chosen_team.duplicate()
	var result: Array[int] = []
	if selected_hero_id > 0:
		result.append(selected_hero_id)
	return result

func _select_team_member(index: int, selected: bool) -> void:
	if mode != "five_v_five" or busy or waiting or index < 0 or index >= hero_list.item_count:
		return
	var id := int(hero_list.get_item_metadata(index))
	if selected and _available_by_id.get(id, false) and not chosen_team.has(id) and chosen_team.size() < 5:
		chosen_team.append(id)
	elif not selected:
		chosen_team.erase(id)
	_update_buttons()

func show_heroes(heroes: Array) -> void:
	_heroes = heroes
	if hero_list == null:
		return
	hero_list.clear()
	_available_by_id.clear()
	var selection_valid := false
	for value in heroes:
		if not value is Dictionary:
			continue
		var hero: Dictionary = value
		# A cached list is still checked against the current authenticated account.
		if int(hero.get("owner_id", 0)) != AppState.user_id():
			continue
		var hero_id := int(hero.get("id", 0))
		if hero_id <= 0:
			continue
		var available := bool(hero.get("available_for_gameplay", hero.get("available", false)))
		_available_by_id[hero_id] = available
		var index := hero_list.item_count
		var label := str(hero.get("name", ""))
		var role: Variant = hero.get("primary_role", hero.get("role"))
		if role != null:
			label += " · " + Stats.role(role)
		if not HeroHp.of(hero).is_empty():
			label += " · " + HeroHp.badge(hero)
		if not available:
			var reason := Text.hero_block(hero, 0)
			label += " · " + (reason if not reason.is_empty() else Text.text("arena_hero_unavailable"))
		hero_list.add_item(label)
		hero_list.set_item_metadata(index, hero_id)
		hero_list.set_item_tooltip(index, label)
		hero_list.set_item_disabled(index, not available or busy or waiting)
		if selected_hero_id == hero_id and available:
			# A disabled ItemList cannot hold a selected row. Keep the valid
			# server-owned identity while queue controls are temporarily locked.
			selection_valid = true
	if not selection_valid:
		selected_hero_id = 0
	for id in chosen_team.duplicate():
		if not _available_by_id.get(id,false):
			chosen_team.erase(id)
	_update_buttons()

func _select_hero(index: int) -> void:
	if busy or waiting or index < 0 or index >= hero_list.item_count or hero_list.is_item_disabled(index):
		return
	selected_hero_id = int(hero_list.get_item_metadata(index))
	_update_buttons()

func _update_buttons() -> void:
	approach.disabled = busy or waiting
	if mode == "five_v_five":
		$QueueTitle.text = Text.text("arena_five_pick", {"n":chosen_team.size()})
	for index in range(hero_list.item_count):
		var hero_id := int(hero_list.get_item_metadata(index))
		var available := bool(_available_by_id.get(hero_id, false))
		hero_list.set_item_disabled(index, not available or busy or waiting)
		if mode == "five_v_five":
			if chosen_team.has(hero_id) and available and not busy and not waiting:
				hero_list.select(index, false)
			else:
				hero_list.deselect(index)
		elif available and not busy and not waiting and hero_id == selected_hero_id:
			hero_list.select(index)
	find_button.disabled = busy or waiting or selected_hero_id <= 0 or mode != "one_v_one"
	HeroHp.show_warning(hp_warning, selected_roster().map(owned_hero))
	refresh_button.disabled = busy or _polling
	cancel_button.disabled = busy or not waiting or _queue_id <= 0

func owned_hero(id: int) -> Dictionary:
	for hero in _heroes:
		if hero is Dictionary and int(hero.get("id",0)) == id and int(hero.get("owner_id",0)) == AppState.user_id():
			return hero
	return {}

func _poll_ticket() -> void:
	# Entry and explicit refresh reconcile once. Idle browsing must not trigger
	# two authenticated GETs every two seconds on every connected client.
	if NetworkManager.polling_allowed() and (waiting or _submitted) and _misses < MAX_UNCERTAIN_READS and Time.get_ticks_msec() >= _next_read_ms:
		reconcile()

func _manual_reconcile() -> void:
	_misses = 0
	_next_read_ms = 0
	await reconcile()

func _find_battle() -> void:
	if busy or waiting or selected_hero_id <= 0 or mode != "one_v_one":
		return
	var owned := owned_hero(selected_hero_id)
	if int(owned.get("owner_id", 0)) != AppState.user_id() or not bool(owned.get("available_for_gameplay", false)):
		feedback.emit("arena_invalid_hero")
		return
	busy = true
	_submitted = true
	_submitted_hero_id = selected_hero_id
	_revision += 1
	_polling = false
	var user := AppState.user_id()
	var context := _context()
	_update_buttons()
	status_label.text = Text.text("arena_finding_battle")
	var admission := {"hero_id": selected_hero_id, "operation_key": CommandId.new_operation_id()}
	_operation_key = str(admission.operation_key)
	_misses = 0
	_next_read_ms = 0
	if _operation_supported:
		Text.remember_search(_operation_key, selected_hero_id)
	attach_approach(admission)
	if int(owned.get("owner_epoch", 0)) > 0:
		admission["expected_owner_epoch"] = int(owned.owner_epoch)
	var response: Dictionary = await _post_json(ApiRoutes.BATTLE_QUEUE_SUBMIT, admission)
	if not _current(context):
		return
	busy = false
	last_submit_response = response.duplicate(true)
	_queue_id = _positive_id(response.get("queue_id"))
	_matched_room_id = _positive_id(response.get("matched_room_id"))
	if response.get("ok", false):
		waiting = true
		status_label.text = Text.text("arena_queue_waiting")
	elif int(response.get("_status_code",0)) in [0,408,500,502,503,504]:
		# Network failure is not a rejection. Observe this operation; never
		# create a second ticket or infer cancellation from an empty queue.
		waiting = true
		status_label.text = Text.text("arena_queue_checking")
	elif int(response.get("_status_code", 0)) == 409:
		# A duplicate may already be matched; reconcile instead of posting again.
		_forget_operation()
		waiting = true
		status_label.text = Text.text("arena_queue_checking")
	else:
		_submitted = false
		_forget_operation()
		var key := Text.refusal(response, "arena_unable_join")
		feedback.emit(key)
		status_label.text = Text.text(key)
	_update_buttons()
	if user == AppState.user_id():
		await reconcile()

func _context() -> Array:
	return [AppState.user_id(), AppState.session_epoch(), ServerConfig.base_url(), _revision, mode]

func _current(context: Array) -> bool:
	return is_inside_tree() and not is_queued_for_deletion() and context == _context()

func detach() -> void:
	_revision += 1
	busy = false
	_polling = false
	_submitted = false
	_matched_room_id = 0
	_update_buttons()

func _positive_id(value: Variant) -> int:
	if (value is int or value is float) and value > 0 and value <= 9007199254740991 and int(value) == value:
		return int(value)
	return 0

func _contains_id(ids: Variant, expected: int) -> bool:
	if ids is Array and expected > 0:
		for value in ids:
			if _positive_id(value) == expected:
				return true
	return false

func _forget_operation() -> void:
	Text.forget_search(_operation_key)
	_operation_key = ""
	_misses = 0
	_next_read_ms = 0

func _uncertain() -> void:
	waiting = true
	_misses += 1
	_next_read_ms = Time.get_ticks_msec() + mini(12000, 2000 * _misses)
	status_label.text = Text.text("arena_connection_retry" if _misses >= MAX_UNCERTAIN_READS else "arena_queue_checking")

func _read_operation(context: Array) -> bool:
	var receipt: Dictionary = await _get_json(ApiRoutes.BATTLE_QUEUE_OPERATION % _operation_key)
	if not _current(context):
		return true
	if not receipt.get("ok", false):
		if int(receipt.get("_status_code",0)) in [404,405]:
			# Older installations have only pending-for-me and the queue list.
			_operation_supported = false
			_forget_operation()
			return false
		_uncertain()
		return true
	var state := str(receipt.get("state",""))
	var hero_id := _positive_id(receipt.get("hero_id"))
	var ticket_id := _positive_id(receipt.get("queue_id"))
	if state == "PENDING" or hero_id != _submitted_hero_id or ticket_id == 0 or (_queue_id > 0 and ticket_id != _queue_id):
		_uncertain()
		return true
	match state:
		"WAITING":
			_queue_id = ticket_id
			waiting = true
			_misses = 0
			_next_read_ms = 0
			status_label.text = Text.text("arena_queue_waiting")
		"CANCELLED":
			_forget_operation()
			_submitted = false
			_queue_id = 0
			waiting = false
			status_label.text = Text.text("arena_search_cancelled")
		"ASSIGNED":
			var room_id := _positive_id(receipt.get("room_id"))
			if room_id <= 0:
				_uncertain()
				return true
			_queue_id = 0
			_matched_room_id = room_id
			Text.remember_room(AppState.user_id(), room_id)
			return false
		_:
			_uncertain()
	return true

func recover_navigation() -> void:
	if _polling or busy or _submitted or AppState.user_id() <= 0:
		return
	var saved := Text.pending_search()
	if saved.is_empty():
		return
	_operation_key = saved.key
	_submitted_hero_id = saved.hero_id
	_operation_supported = true
	waiting = true
	await reconcile(true)

func reconcile(resume_only := false) -> void:
	if _polling or busy or not is_inside_tree() or (not resume_only and not is_visible_in_tree()) or AppState.user_id() <= 0:
		return
	_polling = true
	_update_buttons()

	var user := AppState.user_id()
	var context := _context()
	if _matched_room_id <= 0 and _operation_supported and not _operation_key.is_empty():
		var done := await _read_operation(context)
		if not _current(context):
			return
		if done:
			_polling = false
			_update_buttons()
			return
	var response: Dictionary = await _get_json(ApiRoutes.BATTLE_ROOM_BY_ID % _matched_room_id if _matched_room_id > 0 else ApiRoutes.BATTLE_ROOM_PENDING)
	if not _current(context):
		return
	var pending: Dictionary = response.get("room", response)
	var matches := _submitted and str(pending.get("mode", "")) == mode
	if _matched_room_id > 0:
		# Settlement releases the hero IDs. Exact signed-ticket assignment
		# plus team membership is still sufficient to reopen the recording.
		var belongs := _contains_id(pending.get("team_a_ids"), user) or _contains_id(pending.get("team_b_ids"), user)
		if not response.get("ok",false) or not belongs or _positive_id(pending.get("id")) != _matched_room_id or str(pending.get("mode","")) != "one_v_one":
			_uncertain()
			_polling = false
			_update_buttons()
			return
		Text.remember_room(user, _matched_room_id)
		if resume_only or not matches:
			waiting = false
			_matched_room_id = 0
			_queue_id = 0
			_forget_operation()
			_polling = false
			_update_buttons()
			resume_available.emit(pending)
			return
	if matches and _matched_room_id == 0:
		var side := "a" if _contains_id(pending.get("team_a_ids"), user) else "b"
		matches = _contains_id(pending.get("team_" + side + "_ids"), user) and _contains_id(pending.get("team_" + side + "_hero_ids"), _submitted_hero_id)
	if response.get("ok", false) and matches:
		_forget_operation()
		waiting = false
		_queue_id = 0
		_submitted = false
		_matched_room_id = 0
		if is_visible_in_tree():
			room_found.emit(response)
	elif response.get("ok", false) or int(response.get("_status_code", 0)) == 404:
		if response.get("ok", false):
			resume_available.emit(pending)
		# Queue status is read only. Never display other players' queue identities.
		var queue: Dictionary = await _get_json(ApiRoutes.BATTLE_QUEUE)
		if not _current(context):
			return
		if queue.get("ok", false):
			waiting = false
			_queue_id = 0
			for item in queue.get("items", queue.get("data", [])):
				if item is Dictionary and int(item.get("player_id", 0)) == user:
					waiting = true
					_queue_id = int(item.get("id", 0))
			status_label.text = Text.text("arena_queue_waiting" if waiting else ("arena_choose_hero" if mode == "one_v_one" else "arena_manual_five"))
		else:
			status_label.text = Text.text("arena_connection_retry")
	elif not response.get("ok", false) and int(response.get("_status_code", 0)) != 404:
		status_label.text = Text.text("arena_connection_retry")
	_polling = false
	_update_buttons()

func _cancel_queue() -> void:
	if busy or not waiting or _queue_id <= 0:
		return
	busy = true
	_revision += 1
	_polling = false
	_update_buttons()
	var context := _context()
	var response: Dictionary = await _post_json(ApiRoutes.BATTLE_QUEUE_CANCEL, {"queue_id": _queue_id})
	if not _current(context):
		return
	busy = false
	if response.get("ok", false):
		waiting = false
		_queue_id = 0
		if int(response.get("cancelled_count", 1)) > 0:
			_forget_operation()
			_submitted = false
		status_label.text = Text.text("arena_search_cancelled")
	else:
		status_label.text = Text.text("arena_cancel_unavailable" if int(response.get("_status_code", 0)) == 503 else "arena_connection_retry")
	_update_buttons()
	# A matching COMMIT may have won the race. Never cancel that room implicitly.
	await reconcile()

func reset() -> void:
	detach()
	_allowed = false
	_strategy = "pressure"
	_heroes = []
	_submitted_hero_id = 0
	_operation_key = ""
	_operation_supported = false
	_misses = 0
	_next_read_ms = 0
	chosen_team.clear()
	waiting = false
	selected_hero_id = 0
	_queue_id = 0
	last_submit_response = {}
	refresh_text()

func _get_json(path: String) -> Dictionary:
	return await NetworkManager.get_json(path)

func _post_json(path: String, body: Dictionary) -> Dictionary:
	return await NetworkManager.post_json(path, body)
