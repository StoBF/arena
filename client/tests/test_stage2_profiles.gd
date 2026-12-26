extends Node
## Scene-level tests using the real disclosure and the real presentation panels.
## "live" reads ONLY the explicitly supplied loopback API. No mutations here.
const ButtonScript := preload("res://scripts/ui/components/CombatProfileButton.gd")
const Profile := preload("res://scripts/ui/components/CombatProfile.gd")
const BoardScript := preload("res://scripts/arena/PreparationBoard.gd")
const Info := preload("res://scripts/ui/components/HeroInfoPanel.gd")
const BATTLE := "3e139a6a-c965-4dcf-9978-267cb21514be"
const HERO_NAME := "Олександра Кришталева · Aleksandra Najdłuższe Imię Bohaterki · The Unshaken"
const BASE := {"health": 100, "stamina": 100, "defense": 10, "vision": 10, "speed": 10, "agility": 20, "luck": 5, "willpower": 5}

class WarehouseFixture extends "res://scenes/warehouse/WarehouseScene.gd":
	func _load_initial_state() -> void: pass

class HeroFixture extends "res://scenes/hero/HeroScene.gd":
	func _load_data() -> void: pass

class ReplayFixture extends "res://scenes/debug/CombatReplayScene.gd":
	# Headless has no graphics frame_post_draw. Only skip the loading-cover
	# presentation wait; use the normal launch payload, HUD and controller.
	func _bootstrap_replay_source() -> void:
		_load_replay_source()
		get_node("ReplayLoadingCover").queue_free()

class ControlledButton extends "res://scripts/ui/components/CombatProfileButton.gd":
	signal release
	var reply: Dictionary
	var delayed := false
	var paths := []
	func _read(endpoint: String) -> Dictionary:
		paths.append(endpoint)
		var data := reply.duplicate(true)
		if delayed:
			await release
		return data


var checks := 0
var failures: Array[String] = []
var captures: Array = []
var live_profiles: Array = []
var out := OS.get_environment("ARENA_STAGE2_OUTPUT")
var run := OS.get_environment("ARENA_STAGE2_RUN")


func _ready() -> void:
	ChatManager.set_process(false)
	# This read-only UI probe does not request a chat ticket or open a socket.
	AppState.session_changed.disconnect(ChatManager._on_session_changed)
	_run.call_deferred()


func _check(ok: bool, note: String) -> void:
	checks += 1
	if not ok:
		failures.append(note)
		push_error("[Stage2] " + note)


func _frames(count := 3) -> void:
	for i in count:
		await get_tree().process_frame


func _run() -> void:
	var port := OS.get_environment("ARENA_QA_PORT") if run == "live" else "1"
	_check(ServerConfig.base_url() == "http://127.0.0.1:" + port and ServerConfig.snapshot().demo_override, "dedicated loopback")
	if failures.is_empty():
		if run == "live":
			await _live()
		elif run == "viewer":
			await _viewer()
		else:
			AppState.store_tokens("stage2-test-only", "")
			AppState.set_user({"id": 71})
			await _contracts()
			if run in ["render", "layout"]:
				if run == "layout":
					var pair := OS.get_environment("ARENA_STAGE2_SIZE").split("x")
					get_tree().root.size = Vector2i(int(pair[0]), int(pair[1]))
				for locale: String in ["uk", "pl", "en"]:
					await _render_locale(locale)
	AppState.clear_tokens()
	await _frames()
	var data := {"checks": checks, "failures": failures, "captures": captures, "live_profiles": live_profiles}
	if not out.is_empty():
		var file := FileAccess.open(out.path_join("checks.json"), FileAccess.WRITE)
		file.store_string(JSON.stringify(data, "  "))
		file.close()
	print("[Stage2] checks=%d failures=%d" % [checks, failures.size()])
	get_tree().quit(0 if failures.is_empty() else 1)


func _viewer() -> void:
	var raw: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(OS.get_environment("ARENA_STAGE2_REPLAY")))
	var initial: Dictionary = raw.manifest.initial_state
	var viewer := int(initial.participants[0].user_id)
	AppState.store_tokens("stage2-readonly-fixture", "")
	AppState.set_user({"id":viewer})
	for attempt in 2:
		AppState.set_replay_launch_payload({"data_source":"stage2-saved", "replay_inputs":raw.duplicate(true)})
		var scene: Control = load("res://scenes/debug/CombatReplayScene.tscn").instantiate()
		scene.set_script(ReplayFixture)
		add_child(scene)
		await _frames(4)
		var ctl: Node = scene._controller
		_check(ctl._events.size() == raw.events.size(), "historical scene retained manifest and events")
		_check(scene._battle_profile.visible and scene._battle_profile._binding.battle_uuid == initial.battle_uuid, "owner-only snapshot in the battle log")
		var stub := _place_stub(scene._battle_profile)
		scene._battle_profile = stub
		stub.bind_replay(initial, initial.battle_uuid)
		stub.reply = {"ok":false, "_status_code":404}
		stub.pressed.emit()
		_check(Profile.word("missing") in _labels(stub._body), "legacy history never falls back to current profile")
		stub._close()
		ctl.seek_to_event_index(raw.events.size() - 1)
		_check(ctl._applied_event_count == raw.events.size(), "end of saved battle reached")
		ctl.seek_to_event_index(0)
		_check(ctl._applied_event_count < raw.events.size(), "local rewind from end")
		scene.queue_free()
		await _frames(3)


func _live() -> void:
	var uid := int(OS.get_environment("ARENA_QA_USER"))
	var hid := int(OS.get_environment("ARENA_QA_HERO"))
	var token := OS.get_environment("ARENA_QA_TOKEN")
	_check(uid > 0 and hid > 0 and not token.is_empty(), "explicit credentials for an isolated account")
	if not failures.is_empty():
		return
	AppState.store_tokens(token, "")
	AppState.set_user({"id": uid})
	var health := await NetworkManager.get_json("/health/ready")
	_check(health.get("_status_code") == 200 and health.get("ready") == true, "ready API")
	var hero := await NetworkManager.get_json(ApiRoutes.HEROES_BY_ID % hid)
	var gear := await NetworkManager.get_json(ApiRoutes.EQUIPMENT_HERO % hid)
	_check(hero.get("ok") == true and hero.get("id") == hid, "owner hero detail")
	_check(gear.get("ok") == true and gear.get("items") is Array, "owner equipment")
	if not failures.is_empty():
		return
	var slots := {}
	for row: Dictionary in gear.items:
		slots[str(row.slot)] = row
	var info := Info.new()
	info.source_scene = "HeroScene"
	add_child(info)
	info.render(hero, slots)
	var button := info._combat_profile
	_check(button.is_visible_in_tree(), "real owner profile button")
	for mode: String in Profile.MODES:
		if not button.is_visible_in_tree():
			break
		if mode == "one_v_one":
			button.pressed.emit()
		else:
			button._change_mode(mode)
		var error: String = await button.resolved
		_check(error.is_empty(), "live profile " + mode + ": " + error)
		if error.is_empty():
			var cell := button._body.find_child("stamina_effective", true, false) as Label
			live_profiles.append({"mode": mode, "effective_sta": cell.text, "rows": _labels(button._body)})
	var battle := OS.get_environment("ARENA_QA_BATTLE")
	if not battle.is_empty():
		button.bind_replay({"battle_uuid": battle, "participants": [{"user_id":uid, "hero_id":hid}]}, battle)
		button.pressed.emit()
		var error: String = await button.resolved
		_check(error.is_empty(), "authorized battle profile: " + error)
		if error.is_empty():
			live_profiles.append({"mode":"locked", "rows":_labels(button._body)})
	info.queue_free()


func _labels(control: Control) -> Array:
	var result := []
	for label: Label in control.find_children("*", "Label", true, false):
		result.append(label.text)
	return result


func _gear() -> Dictionary:
	var slots := {}
	for slot: String in ["helmet", "shoulders", "chest", "gloves", "legs", "boots"]:
		var id := 100 + slots.size()
		slots[slot] = {"id": 50 + id, "item_instance_id":id, "hero_id":17, "slot":slot,
			"item_instance":{"id":id, "owner_user_id":71, "version":3, "property_revision":7, "template_item_id":id + 1, "location_type":"EQUIPPED", "stack_qty":1,
				"template":{"id":id + 1, "property_revision":9, "type":"equipment", "slot_type":slot, "name":"Velvet " + slot,
					"bonus_strength":5 if id == 100 else 0, "bonus_endurance":3 if id == 100 else 0}}}
	return slots


func _hero(equipped: bool = true) -> Dictionary:
	var effective := BASE.duplicate()
	if equipped:
		effective.stamina = 108
	return {"id":17, "name":HERO_NAME, "owner_id":71, "owner_epoch":3, "state_version":7,
		"hero_generation_level":1, "primary_role":"VANGUARD", "condition":"healthy",
		"stats":BASE, "current_hp":140, "max_hp":140, "equipment_stats":{"effective":effective,
			"base":BASE, "equipment":{"stamina":8 if equipped else 0}, "pvp":{"attack_power":11 if equipped else 10}},
		"skills":[], "available_for_gameplay":true}


func _fixture(mode: String, equipped: bool = true, legacy: bool = false) -> Dictionary:
	var full := mode == "raid" and not legacy
	var profile := {"ok":true, "schema":"hero_combat_profile_v1", "hero_id":17, "owner_epoch":3,
		"state_version":7, "mode":mode, "ruleset":"raid_lock_v1_legacy" if legacy else ("raid_full_hero_v2" if full else "arena_v1"),
		"content_revision":"fixture:03", "fingerprint":"f".repeat(64), "advisory":true, "sources":[],
		"stats":{}, "resources":{"hp":{"current":140, "maximum":140, "starting":140},
			"stamina":{"current":null, "starting":108 if full and equipped else 100, "maximum":108 if full and equipped else 100}},
		"derived":{"accuracy":55, "evasion":0.1, "initiative":15, "critical_chance":4, "recovery_speed":2},
		"actions":[{"key":"dodge", "status":"executable", "reason":"ready", "cost":6, "cooldown_ticks":8,
			"labels":{"uk":"Активне ухилення","pl":"Aktywny unik","en":"Active dodge"}},
			{"key":"test", "status":"unavailable" if legacy else "blocked", "reason":"mode_excluded" if legacy else "insufficient_stamina",
			"labels":{"uk":"Перевірка обмеження дії","pl":"Test ograniczenia akcji","en":"Action restriction fixture"}}],
		"contributions":[]}
	for key: String in BASE:
		profile.stats[key] = {"base":BASE[key], "equipment":0, "perks":0, "effective":BASE[key]}
	if equipped:
		if not legacy:
			profile.stats.stamina.equipment = 8
			profile.stats.stamina.effective = 108
		profile.contributions = [{"source":"item", "stat":"stamina", "amount":8, "applied":not legacy}]
		profile.actions[0].merge({"target":"SELF", "source":"core", "minimum_stamina":10, "prerequisites":["observed_threat","posture","reaction_window"]})
		for row: Dictionary in _gear().values():
			profile.sources.append({"item_instance_id":row.item_instance_id, "ownership_version":3, "slot":row.slot,
				"template_item_id":row.item_instance_id + 1, "property_revision":7, "template_revision":9})
	if not legacy:
		profile.derived.attack_power = 11 if equipped else 10
	return profile

func _contracts() -> void:
	var button := ControlledButton.new()
	add_child(button)
	button.bind_hero(_hero(), "one_v_one", true, _gear())
	var request: Dictionary = button._binding.duplicate(true)
	var fixture := _fixture("one_v_one")
	_check(Profile.validate(fixture, request) == "", "valid owner projection")
	var through_json: Dictionary = JSON.parse_string(JSON.stringify(fixture))
	_check(Profile.validate(through_json, request) == "", "JSON numbers and versions")
	for change: Dictionary in [{"schema":"future"}, {"hero_id":18}, {"owner_epoch":4}, {"state_version":8},
			{"mode":"raid"}, {"advisory":false}, {"sources":[]}, {"stats":{}}, {"fingerprint":""}, {"actions":[{"status":"unknown"}]}]:
		_check(not Profile.validate(fixture.merged(change,true), request).is_empty(), "refuse mismatched " + str(change.keys()))
	var twin := fixture.duplicate(true)
	twin.sources[0].item_instance_id = 990
	_check(Profile.validate(twin, request) == "stale", "reject a substituted copy")
	twin.sources[0] = {"item_instance_id":100,"ownership_version":4}
	_check(Profile.validate(twin, request) == "stale", "reject a changed version")
	for change: Dictionary in [{"property_revision":8}, {"template_revision":10}, {"template_item_id":999}, {"slot":"boots"}]:
		var changed := fixture.duplicate(true)
		changed.sources[0].merge(change, true)
		_check(Profile.validate(changed, request) == "stale", "same ownership version, changed " + str(change.keys()))
	var old_gear := _gear()
	old_gear.helmet.item_instance.erase("property_revision")
	old_gear.helmet.item_instance.template.erase("property_revision")
	var legacy_request := request.merged({"copies":Profile.expected_copies(old_gear)}, true)
	_check(Profile.validate(fixture, legacy_request) == "", "legacy DTO does not invent a property revision")
	var missing := fixture.duplicate(true)
	missing.sources[0].erase("template_revision")
	_check(Profile.validate(missing, request) == "stale", "known template revision must not disappear")
	button.reply = fixture
	button.delayed = true
	button.pressed.emit()
	button.bind_hero(_hero().merged({"id":18}, true), "one_v_one", true)
	button.release.emit()
	await _frames()
	_check(not is_instance_valid(button._overlay), "late response after selection")
	button.bind_hero(_hero(), "one_v_one", true, _gear())
	button.pressed.emit()
	button.delayed = false
	button.reply = _fixture("five_v_five")
	button._change_mode("five_v_five")
	button.release.emit()
	await _frames()
	_check(button._body.find_child("ModeIdentity",true,false).text.begins_with(Profile.word("five_v_five")), "late old mode cannot replace the selected profile")
	_check(button._body.find_child("stamina_effective", true, false).text == "108", "single effective STA")
	_check("100 / 100" in _labels(button._body) and "11" in _labels(button._body), "current PvP starting pool and attack")
	button.reply = {"ok":false,"_status_code":403}
	button._refresh()
	_check(button._body.find_child("stamina_effective",true,false) == null, "sale or permission denial erases details")
	button.bind_replay({"battle_uuid":BATTLE, "participants":[{"user_id":72,"hero_id":17}]}, BATTLE)
	_check(not button.visible, "opponent has no private shortcut")
	button.bind_replay({"battle_uuid":BATTLE, "participants":[{"user_id":71,"hero_id":17}]}, BATTLE)
	button.pressed.emit()
	_check(button.paths.back().ends_with("?battle_uuid=" + BATTLE), "archive URL never asks for current gear")
	_check(Profile.word("missing") in _labels(button._body), "missing historical data explicitly unavailable")
	button.reply = _fixture("raid").merged({"battle_uuid": BATTLE, "advisory":false, "owner_epoch":1},true)
	button._refresh()
	_check("108 / 108" in _labels(button._body), "full raid historical resources")
	button.reply.battle_uuid = "wrong"
	button._refresh()
	_check(Profile.word("missing") in _labels(button._body), "another battle is not this snapshot")
	ServerConfig.connection_changed.emit()
	_check(not button.visible and button._binding.is_empty() and not is_instance_valid(button._overlay), "server switch clears historical state")
	AppState.store_tokens("stage2-test-only", "")
	AppState.set_user({"id":71})
	button.bind_hero(_hero(), "raid", false)
	button.reply = _fixture("raid", true, true)
	button.pressed.emit()
	_check(Profile.word("legacy") in _labels(button._body), "legacy Raid preserves its own projection")
	_check(" ".join(_labels(button._body)).contains(Profile.word("excluded")), "legacy contributions explicitly excluded")
	_check(button._body.find_child("stamina_effective",true,false).text == "100", "restricted Raid value not overwritten by management gear")
	button.reply = {"ok":false, "_status_code":403}
	AppState.store_tokens("stage2-test-only-refreshed", "", true)
	await _frames()
	_check(not "108 / 108" in _labels(button._body) and Profile.word("failed") in _labels(button._body), "reconnected session rechecks permission before showing details")
	AppState.set_user({"id":72})
	_check(not button.visible and button._binding.is_empty(), "account switch clears binding")
	AppState.set_user({"id":71})
	button.bind_hero(_hero(), "raid", false)
	AppState.clear_tokens()
	_check(not button.visible and button._binding.is_empty(), "logout clears binding")
	button.queue_free()
	AppState.store_tokens("stage2-test-only", "")
	AppState.set_user({"id":71})
	var raid := preload("res://scripts/raid/RaidClientFlow.gd")
	var historical := {"sim_version":"raid-combat-v2-adapter-1", "mode":"one_v_one",
		"arena_id":"arena_skirmish_v2", "arena_version":1, "arena_checksum":"fixture", "room_id":123,
		"snapshot_checksum":"snapshot", "team_directives":{"a":{"raid_category":"SOLO"}, "b":{"actor_type":"raid_boss"}},
		"participants":[{"team_id":"a"}, {"team_id":"b","combatant_id":"raid-boss:old", "snapshot_diagnostics":{"actor_type":"raid_boss"}}]}
	_check(raid._raid_history_contract(historical,historical), "explicit legacy Raid markers")
	_check(not raid._raid_history_contract(historical,historical.merged({"arena_checksum":"changed"}, true)), "reject altered legacy arena identity")
	_check(not raid._raid_history_contract(historical,historical.merged({"participants":[{"team_id":"a"},{"team_id":"b"}]}, true)), "no generic PvP substitution for Raid")
	await _frames()


func _place_stub(spot: ButtonScript) -> ControlledButton:
	# Change transport in the fixture, preserving real host, geometry and input.
	var host := spot.get_parent()
	var index := spot.get_index()
	host.remove_child(spot)
	spot.free()
	var stub := ControlledButton.new()
	host.add_child(stub)
	host.move_child(stub, index)
	return stub


func _capture(label: String) -> void:
	await _frames(5)
	if run == "layout":
		var bounds := get_viewport().get_visible_rect()
		_check("%dx%d" % [bounds.size.x,bounds.size.y] == OS.get_environment("ARENA_STAGE2_SIZE"), label + ": headless size")
		var layout := []
		for node: Node in find_children("*", "Control",true,false):
			var control := node as Control
			if not control.is_visible_in_tree() or not (str(control.name) in ["CombatProfileButton", "CombatProfileCard", "stamina_effective", "ModeIdentity", "HeroEquipmentPanel", "HeroIconBar", "StatFocusExplanation", "Mode_raid", "Mode_five_v_five", "Mode_one_v_one"]):
				continue
			var rect := control.get_global_rect()
			layout.append({"id":control.name,"rect":[rect.position.x,rect.position.y,rect.size.x,rect.size.y]})
			_check(bounds.grow(1.0).encloses(rect), label + ": " + str(control.name) + " within requested viewport")
		captures.append({"layout_only":label,"controls":layout})
		return
	await RenderingServer.frame_post_draw
	var image := get_viewport().get_texture().get_image()
	var size := Vector2i(image.get_width(), image.get_height())
	_check(size == get_tree().root.size, label + ": full viewport dimensions")
	_check("%dx%d" % [size.x,size.y] == OS.get_environment("ARENA_STAGE2_SIZE"), label + ": requested render dimensions")
	var file := label + ".png"
	_check(image.save_png(out.path_join(file)) == OK, "saved " + file)
	captures.append({"file":file, "width":size.x, "height":size.y})


func _visible(button: Control) -> bool:
	return button.is_visible_in_tree() and get_viewport().get_visible_rect().encloses(button.get_global_rect()) and button.size.x > 0 and button.size.y > 0


func _click(button: Button) -> void:
	var pos := button.get_global_rect().get_center()
	var motion := InputEventMouseMotion.new()
	motion.position = pos
	motion.global_position = pos
	Input.parse_input_event(motion)
	await _frames(1)
	for pressed: bool in [true, false]:
		var click := InputEventMouseButton.new()
		click.button_index = MOUSE_BUTTON_LEFT
		click.pressed = pressed
		click.position = pos
		click.global_position = pos
		Input.parse_input_event(click)
		await _frames(1)


func _check_card(button: ControlledButton, label: String) -> void:
	await _frames(5)
	_check(is_instance_valid(button._overlay), label + ": click opened card")
	if not is_instance_valid(button._overlay):
		return
	var card: PanelContainer = button._overlay.find_child("CombatProfileCard", true, false)
	_check(_visible(card), label + ": fully visible panel")
	_check(not button._scroll.get_h_scroll_bar().visible, label + ": no horizontal clipping")
	var stamina: Label = button._body.find_child("stamina_effective", true, false)
	_check(stamina != null and _visible(stamina), label + ": effective STA visible")
	for key: String in button._mode_buttons:
		_check(_visible(button._mode_buttons[key]), label + ": selector " + key)
	_check(button._title.tooltip_text.contains(HERO_NAME), label + ": unabridged name on hover")


func _render_locale(locale: String) -> void:
	Profile.Language.set_locale(locale)
	var warehouse := WarehouseFixture.new()
	add_child(warehouse)
	warehouse.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	warehouse._equipment_state_known = true
	warehouse._heroes = [_hero()]
	warehouse._selected_hero_id = 17
	warehouse._selected_hero = _hero()
	warehouse._equipment_by_slot = _gear()
	for i in 100:
		var item := {"id": 1000+i, "owner_user_id":71, "version":3, "location_type":"WAREHOUSE",
			"stack_qty":1, "template":{"id":i+1, "name":"Velvet helmet", "slot_type":"helmet", "type":"equipment"}}
		warehouse._inventory_slots.append({"slot_index":i, "item":item})
	var control := _place_stub(warehouse._hero_info_panel._combat_profile)
	warehouse._hero_info_panel._combat_profile = control
	control.reply = _fixture("one_v_one")
	warehouse._render_everything()
	await _frames(6)
	_check(warehouse._grid.get_child_count() == 100 and warehouse._storage_occupied_count == 100, locale + ": full 100 cells")
	_check(_visible(control), locale + ": Warehouse shortcut visible")
	await _capture(locale + "-warehouse")
	await _click(control)
	await _check_card(control, locale + "-arena-profile")
	await _capture(locale + "-arena-profile")
	if is_instance_valid(control._overlay):
		control.reply = _fixture("raid", true, true)
		await _click(control._mode_buttons.raid)
		await _check_card(control, locale + "-legacy-raid")
		_check(Profile.word("legacy") in _labels(control._body), "visible mode switch " + locale)
		await _capture(locale + "-legacy-raid")
		control._close()
	warehouse.queue_free()
	await _frames(3)
	var page: Control = load("res://scenes/hero/HeroScene.tscn").instantiate()
	page.set_script(HeroFixture)
	add_child(page)
	page.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	page._current_hero = _hero(false)
	page._equipment_loaded = true
	page._set_hero_loading(false)
	var empty := _place_stub(page._hero_info_panel._combat_profile)
	page._hero_info_panel._combat_profile = empty
	empty.reply = _fixture("one_v_one", false)
	page._update_hero_panels()
	page._build_hero_strip([_hero(false)])
	page._load_hero_model()
	await _frames(5)
	_check(_visible(empty), locale + ": no gear shortcut")
	await _capture(locale + "-hero")
	await _click(empty)
	await _check_card(empty, locale + "-no-gear")
	await _capture(locale + "-no-gear")
	empty._close()
	page.queue_free()
	await _frames(3)
	for mode: String in ["five_v_five","raid"]:
		var board := BoardScript.new()
		add_child(board)
		board.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
		board.render({"team_a_ids":[71], "team_b_ids":[72], "team_a_hero_ids":[17], "team_b_hero_ids":[18], "status":"planning"},
			[_hero(),_hero().merged({"owner_id":72,"id":18,"name":"Opponent"},true)], 71, mode)
		await _frames(4)
		var original: ButtonScript = board.find_child("CombatProfileButton",true,false)
		_check(original != null and _visible(original), mode + " inspector shortcut")
		_check(board.find_children("CombatProfileButton", "Button",true,false).size() == 1, mode + ": private shortcut on own side only")
		if original != null:
			var stub := _place_stub(original)
			stub.bind_hero(_hero(), mode, false)
			stub.reply = _fixture(mode)
			await _frames(5)
			await _click(stub)
			await _check_card(stub, mode)
			await _capture(locale + "-" + mode)
			stub._close()
		board.queue_free()
		await _frames(3)
