extends VBoxContainer
## Own-hero editor driven by canonical planning/options responses.
const Text := preload("res://scripts/arena/ArenaText.gd")
const HeroHp := preload("res://scripts/ui/components/HeroHp.gd")
signal edit_state_changed(dirty: bool, saving: bool)
signal feedback(key: String)
signal snapshot_received(value: Dictionary)
var hero_list: ItemList
var stance: OptionButton
var action: OptionButton
var target: OptionButton
var fallback: OptionButton
var trigger: OptionButton
var save_button: Button
var reload_button: Button
var status_label: Label
var timer_label: Label
var readiness_label: Label
var directive_label: Label
var last_saved_order: Dictionary = {}
var last_save_response: Dictionary = {}
var planning: Dictionary = {}
var options: Dictionary = {}
var room_id := 0
var hero_id := 0
var dirty := false
var saving := false
var loading := false
var frozen := false
var _request_serial := 0
var _owner_user := 0
var _owner_epoch := -1
var _owner_origin := ""
var _seconds := -1
var _received_msec := 0
var _order_version := "none"
var _plan_version := 0
var _editing := false
var _request_in_progress := false
var _acknowledged_revision := 0

func _ready() -> void:
	name = "TacticalOrders"
	add_theme_constant_override("separation", 6)
	var heading := Label.new()
	heading.name = "TacticsHeading"
	heading.add_theme_font_size_override("font_size", 22)
	add_child(heading)
	timer_label = Label.new()
	timer_label.name = "PlanningTimer"
	add_child(timer_label)
	readiness_label = Label.new()
	readiness_label.name = "ReadinessLabel"
	readiness_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	add_child(readiness_label)
	hero_list = ItemList.new()
	hero_list.name = "OrderHeroList"
	hero_list.custom_minimum_size.y = 68
	hero_list.item_selected.connect(_select_hero)
	add_child(hero_list)
	var grid := GridContainer.new()
	grid.name = "OrderFields"
	grid.columns = 2
	grid.add_theme_constant_override("h_separation", 10)
	grid.add_theme_constant_override("v_separation", 6)
	add_child(grid)
	stance = _field(grid, "StanceOption", "arena_stance")
	action = _field(grid, "ActionOption", "arena_action")
	target = _field(grid, "TargetOption", "arena_target")
	fallback = _field(grid, "FallbackOption", "arena_fallback")
	trigger = _field(grid, "TriggerOption", "arena_trigger")
	save_button = Button.new()
	save_button.name = "SaveOrderBtn"
	save_button.custom_minimum_size.y = 40
	save_button.pressed.connect(_save)
	add_child(save_button)
	reload_button = Button.new()
	reload_button.name = "ReloadOrderBtn"
	reload_button.pressed.connect(_reload_order)
	add_child(reload_button)
	status_label = Label.new()
	status_label.name = "OrderSaveStatus"
	status_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	add_child(status_label)
	directive_label = Label.new()
	directive_label.name = "TeamDirective"
	directive_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	add_child(directive_label)
	refresh_text()
	set_process(true)

func _field(grid: GridContainer, node_name: String, key: String) -> OptionButton:
	var label := Label.new()
	label.set_meta("arena_key", key)
	grid.add_child(label)
	var button := OptionButton.new()
	button.name = node_name
	button.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	button.fit_to_longest_item = false
	button.item_selected.connect(_changed)
	grid.add_child(button)
	return button

func refresh_text() -> void:
	if hero_list == null:
		return
	$TacticsHeading.text = Text.text("arena_tactical_orders")
	for node in $OrderFields.get_children():
		if node.has_meta("arena_key"):
			node.text = Text.text(node.get_meta("arena_key"))
	save_button.text = Text.text("arena_saving" if saving else "arena_save_order")
	reload_button.text = Text.text("arena_discard_reload")
	if not options.is_empty() and not dirty:
		_apply_options()
	_update_summary()
	_update_controls()

func refresh(new_room_id: int) -> void:
	if new_room_id <= 0 or _request_in_progress:
		return
	if room_id != new_room_id or _owner_user != AppState.user_id() or _owner_epoch != AppState.session_epoch() or _owner_origin != ServerConfig.base_url():
		reset()
		room_id = new_room_id
		_owner_user = AppState.user_id()
		_owner_epoch = AppState.session_epoch()
		_owner_origin = ServerConfig.base_url()
	_request_in_progress = true
	var serial := _request_serial
	var acknowledged_revision := _acknowledged_revision
	var response: Dictionary = await _get_json(ApiRoutes.BATTLE_ROOM_PLANNING % room_id)
	if not _current(serial):
		return
	_request_in_progress = false
	if acknowledged_revision != _acknowledged_revision:
		# A GET begun before the save may still describe the previous order.
		# Re-read after the acknowledgement instead of rolling the editor back.
		await refresh(room_id)
		return
	if not response.get("ok", false):
		status_label.text = Text.text("arena_connection_retry")
		return
	apply_planning(response)
	snapshot_received.emit(response.duplicate(true))

func apply_planning(response: Dictionary) -> void:
	if int(response.get("room", {}).get("id", 0)) != room_id:
		return
	var revision := int(response.get("room", {}).get("state_version", response.get("state_version",0)))
	if revision > 0 and revision < int(planning.get("room",{}).get("state_version", planning.get("state_version",0))):
		return
	planning = response.duplicate(true)
	var timer: Dictionary = planning.get("timer", {})
	if timer.get("planning_seconds_remaining", null) != null:
		_seconds = int(timer.planning_seconds_remaining)
		_received_msec = Time.get_ticks_msec()
	var flags: Dictionary = planning.get("flags", {})
	var ready: Dictionary = planning.get("readiness", {})
	frozen = not bool(flags.get("orders_editable", false)) or bool(ready.get("viewer_ready", false)) or planning.has("execution")
	var allowed: Array = []
	for hero in planning.get("allied_heroes", []):
		if hero is Dictionary and int(hero.get("owner_id", 0)) == _owner_user:
			allowed.append(hero)
	hero_list.clear()
	var found := false
	for hero in allowed:
		var index := hero_list.item_count
		var label: String = str(hero.get("name", ""))
		if hero.get("current_hp", null) != null:
			var kept := HeroHp.badge(hero)
			label += " · " + (Text.text("arena_hp_value", {"hp": hero.current_hp}) if kept.is_empty() else kept)
		hero_list.add_item(label)
		hero_list.set_item_metadata(index, int(hero.id))
		hero_list.set_item_tooltip(index, label)
		if int(hero.id) == hero_id:
			hero_list.select(index)
			found = true
	if not found:
		hero_id = 0
		dirty = false
		options = {}
		if hero_list.item_count > 0:
			hero_list.select(0)
			_select_hero(0)
	elif not dirty and not saving:
		# Refresh only acknowledged state. A periodic GET must never overwrite a draft.
		_apply_options()
	if frozen and dirty:
		dirty = false
		_apply_options()
		status_label.text = Text.text("arena_plan_frozen")
	_update_summary()
	_update_controls()
	edit_state_changed.emit(dirty, saving)

func _select_hero(index: int) -> void:
	if saving or loading or index < 0 or index >= hero_list.item_count:
		return
	if dirty:
		# Keep the unsaved hero selected until save/discard is explicit.
		for i in range(hero_list.item_count):
			if int(hero_list.get_item_metadata(i)) == hero_id:
				hero_list.select(i)
		feedback.emit("arena_save_before_switch")
		return
	hero_id = int(hero_list.get_item_metadata(index))
	loading = true
	options = {}
	_update_controls()
	var requested_hero := hero_id
	var serial := _request_serial
	var response: Dictionary = await _get_json(ApiRoutes.BATTLE_ROOM_ORDER_OPTIONS % [room_id, hero_id])
	if not _current(serial) or hero_id != requested_hero:
		return
	loading = false
	if response.get("ok", false) and int(response.get("hero_id", 0)) == hero_id:
		options = response.duplicate(true)
		if response.has("current_order"):
			var current: Variant = response.get("current_order", null)
			var updated_orders: Array = []
			for order in planning.get("orders", []):
				if int(order.get("hero_id", 0)) != hero_id:
					updated_orders.append(order)
			if current is Dictionary:
				var authoritative: Dictionary = current.duplicate(true)
				authoritative["order_version"] = response.get("order_version", "none")
				updated_orders.append(authoritative)
			planning["orders"] = updated_orders
		if response.has("plan_version"):
			var governance: Dictionary = planning.get("governance", {}).duplicate(true)
			governance["plan_version_active"] = response.plan_version
			planning["governance"] = governance
		_apply_options()
	else:
		status_label.text = Text.text("arena_unable_load_orders")
	_update_controls()

func _current(serial: int) -> bool:
	return is_inside_tree() and not is_queued_for_deletion() and serial == _request_serial and _owner_user == AppState.user_id() and _owner_epoch == AppState.session_epoch() and _owner_origin == ServerConfig.base_url()

func _authoritative_order() -> Dictionary:
	for order in planning.get("orders", []):
		if order is Dictionary and int(order.get("hero_id", 0)) == hero_id:
			return order
	return {"hero_id": hero_id, "stance": "attack", "primary_action": "basic_attack", "primary_target": null, "fallback_rule": null, "reactive_trigger": null, "order_version": "none"}

func _apply_options() -> void:
	if options.is_empty() or dirty or saving:
		return
	_editing = true
	var order := _authoritative_order()
	_order_version = str(order.get("order_version", options.get("order_version", "none")))
	_plan_version = int(planning.get("governance", {}).get("plan_version_active", 0))
	_fill(stance, options.get("stance_options", []), order.get("stance", "attack"))
	_fill(action, options.get("primary_actions", []), order.get("primary_action", "basic_attack"))
	var targets: Array = [{"id": null, "label_key": "arena_automatic"}]
	var presets: Dictionary = options.get("target_presets", {})
	for rule in presets.get("rules", []):
		targets.append(rule)
	for enemy in planning.get("enemy_heroes", []):
		if enemy is Dictionary and int(enemy.get("id", 0)) in presets.get("enemy_hero_ids", []):
			targets.append({"id": str(enemy.id), "name": str(enemy.get("name", enemy.id))})
	_fill(target, targets, order.get("primary_target", null))
	var fallbacks: Array = [{"id": null, "label_key": "arena_default_fallback"}]
	for item in options.get("fallback_rules", []):
		fallbacks.append(item)
	_fill(fallback, fallbacks, order.get("fallback_rule", null))
	var triggers: Array = [{"id": null, "label_key": "arena_no_trigger"}]
	triggers.append_array(options.get("reactive_presets", []))
	_fill(trigger, triggers, order.get("reactive_trigger", null))
	_editing = false

func _fill(button: OptionButton, values: Array, selected: Variant) -> void:
	button.clear()
	for value in values:
		var id: Variant = value.get("id", null) if value is Dictionary else value
		var key := "arena_option_" + str(id).replace(":", "_").replace("=", "_")
		var label := Text.text(key)
		if value is Dictionary and value.has("label_key"):
			label = Text.text(value.label_key)
		elif value is Dictionary and value.has("name"):
			label = str(value.name)
		elif label == key:
			label = str(value.get("label", id)) if value is Dictionary else str(id)
		button.add_item(label)
		button.set_item_metadata(button.item_count - 1, id)
		if id == selected or (id != null and selected != null and str(id) == str(selected)):
			button.select(button.item_count - 1)
	# Preserve existing server-supported values not advertised by the basic preset.
	var found := false
	for i in range(button.item_count):
		if button.get_item_metadata(i) == selected:
			found = true
	if not found and selected != null:
		button.add_item(Text.text("arena_existing_order", {"value": str(selected)}))
		button.set_item_metadata(button.item_count - 1, selected)
		button.select(button.item_count - 1)

func _changed(_index: int) -> void:
	if _editing or frozen or saving:
		return
	dirty = true
	status_label.text = Text.text("arena_unsaved_order")
	_update_controls()
	edit_state_changed.emit(dirty, saving)

func _value(button: OptionButton) -> Variant:
	return button.get_item_metadata(button.selected) if button.selected >= 0 else null

func _save() -> void:
	if frozen or saving or loading or hero_id <= 0 or not dirty:
		return
	saving = true
	_update_controls()
	edit_state_changed.emit(dirty, saving)
	status_label.text = Text.text("arena_saving")
	var body := {"hero_id": hero_id, "stance": _value(stance), "primary_action": _value(action), "primary_target": _value(target), "fallback_rule": _value(fallback), "reactive_trigger": _value(trigger), "expected_order_version": _order_version}
	if _plan_version > 0:
		body["expected_plan_version"] = _plan_version
	var serial := _request_serial
	var requested_hero := hero_id
	var response: Dictionary = await _post_json(ApiRoutes.BATTLE_ROOM_ORDER % room_id, body)
	if not _current(serial) or requested_hero != hero_id:
		return
	saving = false
	last_save_response = response.duplicate(true)
	if response.get("ok", false) and int(response.get("hero_id", 0)) == hero_id:
		last_saved_order = response.duplicate(true)
		_acknowledged_revision += 1
		var updated_orders: Array = []
		for order in planning.get("orders", []):
			if int(order.get("hero_id", 0)) != hero_id:
				updated_orders.append(order)
		updated_orders.append(response.duplicate(true))
		planning["orders"] = updated_orders
		options["order_version"] = response.get("order_version", "none")
		if response.has("plan_version"):
			var governance: Dictionary = planning.get("governance", {}).duplicate(true)
			governance["plan_version_active"] = response.plan_version
			planning["governance"] = governance
		dirty = false
		_apply_options()
		status_label.text = Text.text("arena_order_saved")
		await refresh(room_id)
	else:
		var detail: Variant = response.get("detail", {})
		var code: String = str(detail.get("code", "")) if detail is Dictionary else ""
		if code in ["TACTICAL_ORDER_STALE", "TACTICAL_PLAN_STALE"]:
			# Keep the player's draft. Only an explicit reload adopts the newer plan.
			status_label.text = Text.text("arena_order_stale")
		elif code == "EXECUTION_PLANNING_FROZEN":
			await refresh(room_id)
			status_label.text = Text.text("arena_plan_frozen")
		else:
			status_label.text = Text.text("arena_order_rejected")
	_update_controls()

	edit_state_changed.emit(dirty, saving)

func _update_controls() -> void:
	if save_button == null:
		return
	var locked := frozen or saving or loading or options.is_empty()
	for button in [stance, action, target, fallback, trigger]:
		button.disabled = locked
	save_button.disabled = locked or not dirty
	reload_button.disabled = saving or loading or hero_id <= 0
	save_button.text = Text.text("arena_saving" if saving else "arena_save_order")
	hero_list.mouse_filter = Control.MOUSE_FILTER_IGNORE if saving or loading else Control.MOUSE_FILTER_STOP

func _reload_order() -> void:
	if saving or loading or hero_id <= 0:
		return
	dirty = false
	status_label.text = ""
	await refresh(room_id)
	for index in range(hero_list.item_count):
		if int(hero_list.get_item_metadata(index)) == hero_id:
			_select_hero(index)
	edit_state_changed.emit(dirty, saving)

func _update_summary() -> void:
	if readiness_label == null:
		return
	readiness_label.text = Text.text("arena_plan_frozen" if frozen else "arena_plan_editable")
	var directive: Dictionary = planning.get("ally_directive", {})
	var lines: Array[String] = [Text.text("arena_team_directive")]
	for key in ["opening_mode", "priority_target", "protected_ally", "control_target", "phase_trigger"]:
		if directive.get(key, null) != null and str(directive[key]) != "":
			lines.append(Text.text("arena_directive_" + key) + ": " + str(directive[key]))
	if lines.size() == 1:
		lines.append(Text.text("arena_default_directive"))
	directive_label.text = "\n".join(lines)
	_process(0)

func _process(_delta: float) -> void:
	if timer_label == null:
		return
	if _seconds < 0:
		timer_label.text = Text.text("arena_server_time_pending")
		return
	# Display interpolation only. Server flags/deadline always authorize edits/Ready.
	var remaining := maxi(0, _seconds - int((Time.get_ticks_msec() - _received_msec) / 1000))
	timer_label.text = Text.text("arena_planning_time", {"time": "%02d:%02d" % [remaining / 60, remaining % 60]})
	if remaining == 0 and not frozen:
		timer_label.text = Text.text("arena_waiting_server_lock")

func reset() -> void:
	_request_serial += 1
	_request_in_progress = false
	room_id = 0
	hero_id = 0
	planning = {}
	options = {}
	dirty = false
	saving = false
	loading = false
	frozen = false
	_seconds = -1
	last_saved_order = {}
	last_save_response = {}
	if hero_list != null:
		hero_list.clear()
		status_label.text = ""
	_update_controls()

func _get_json(path: String) -> Dictionary:
	return await NetworkManager.get_json(path)

func _post_json(path: String, body: Dictionary) -> Dictionary:
	return await NetworkManager.post_json(path, body)
