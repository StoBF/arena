extends Node
## Controlled transport fixtures. No HTTP, grants, database or combat execution.
const Words := preload("res://scripts/ui/experience/ExperienceText.gd")
const Presentation := preload("res://scripts/warehouse/EquipmentPresentation.gd")
const Info := preload("res://scripts/ui/components/HeroInfoPanel.gd")
const Stats := preload("res://scripts/ui/components/StatPresentation.gd")
const OWNER := 71
const HERO := 701

class CraftTransportFixture extends "res://autoload/NetworkManager.gd":
	var craft_posts: Array[Dictionary] = []
	var craft_jobs: Array[Dictionary] = []
	var commit_craft := true
	var lose_craft_response := true
	func post_json(endpoint: String, payload: Dictionary, headers: PackedStringArray = PackedStringArray()) -> Dictionary:
		craft_posts.append({"endpoint": endpoint, "payload": payload.duplicate(true), "headers": headers})
		for frame in range(3):
			await get_tree().process_frame
		if commit_craft and endpoint == "/craft/start":
			var key := str(payload.get("operation_key", ""))
			if not craft_jobs.any(func(row: Dictionary): return row.operation_key == key):
				craft_jobs.append({"id": 901, "user_id": 71, "recipe_id": payload.recipe_id, "operation_key": key, "status": "IN_PROGRESS", "ready_at": "2099-01-01T00:00:00", "completes_at": "2099-01-01T00:00:00"})
		if endpoint == "/craft/finish" and not lose_craft_response:
			craft_jobs[0].status = "COMPLETED"
			return {"ok": true, "id": 902, "user_id": 71, "recipe_id": 1, "output_item_instance_id": 903, "source_craft_job_id": payload.queue_id}
		return {"ok": false, "_status_code": 0} if lose_craft_response else craft_jobs.back().merged({"ok": true})

class HeroEquipmentFixture extends "res://scenes/hero/HeroScene.gd":
	var origin := "http://127.0.0.1:1"
	var update_count := 0
	func _ready() -> void:
		pass
	func _hero_request_origin() -> String:
		return origin
	func _hero_detail_get(_endpoint: String) -> Dictionary:
		await get_tree().process_frame
		return {"ok": true, "items": [{"hero_id": 701, "slot": "helmet", "item_instance_id": 11}]}
	func _update_equipment_slot_ui() -> void:
		update_count += 1

class WarehouseFixture extends "res://scenes/warehouse/WarehouseScene.gd":
	var posts: Array[Dictionary] = []
	var gets: Array[String] = []
	var warehouse: Array[Dictionary] = []
	var equipped: Array[Dictionary] = []
	var overflow: Array[Dictionary] = []
	var fail_overflow := false
	var reject := ""
	var lose_response := false
	var fail_reads := false
	var fail_ownership := false
	var value_hero := 701
	func _ready() -> void:
		pass
	func _render_hero_model() -> void:
		pass
	func _equipment_get(endpoint: String) -> Dictionary:
		gets.append(endpoint)
		await get_tree().process_frame
		if fail_reads:
			return {"ok": false, "error": "controlled unavailable read"}
		if endpoint.begins_with("/inventory/ownership/"):
			if fail_ownership:
				return {"ok": false, "error": "controlled ownership lookup failure"}
			var physical := int(endpoint.get_slice("/", 3))
			for row: Dictionary in equipped:
				if int(row.item_instance_id) == physical:
					return {"ok": true, "item_instance_id": physical, "owner_user_id": 71, "location_type": "EQUIPPED", "hero_id": 701, "equipment_slot": row.slot, "version": row.item_instance.version}
			return {"ok": false, "error": "controlled absent item"}
		if endpoint.begins_with("/equipment/hero/"):
			var rows := []
			for row: Dictionary in equipped:
				if int(row.hero_id) == int(endpoint.get_slice("/", 3)):
					rows.append(row.duplicate(true))
			return {"ok": true, "items": rows}
		if endpoint == "/inventory/overflow":
			return {"ok": false} if fail_overflow else {"ok": true, "items": overflow.duplicate(true)}
		if endpoint == "/inventory/grid":
			var slots := []
			for index: int in warehouse.size():
				slots.append({"slot_index": index, "item": warehouse[index].duplicate(true)})
			return {"ok": true, "slots": slots}
		if endpoint == "/craft/queue" and NetworkManager is CraftTransportFixture:
			return {"ok": true, "items": NetworkManager.craft_jobs.duplicate(true)}
		if endpoint.begins_with("/heroes/"):
			return _hero_payload()
		return {"ok": true, "items": []}
	func _hero_payload() -> Dictionary:
		var bonus := {"defense": 0, "luck": 0}
		for row: Dictionary in equipped:
			if int(row.hero_id) != value_hero:
				continue
			bonus.defense += int(row.item.get("bonus_defense", 0))
			bonus.luck += int(row.item.get("bonus_luck", 0))
		var base := {"health": 90, "stamina": 100, "defense": 14, "vision": 10, "speed": 7, "agility": 8, "luck": 6, "willpower": 9}
		var effective := base.duplicate()
		effective.defense += bonus.defense
		effective.luck += bonus.luck
		return {"ok": true, "id": value_hero, "name": "Fixture hero", "stats": base, "skills": [], "equipment_stats": {"base": base.duplicate(), "equipment": bonus, "effective": effective, "pvp": {"armor_efficiency": 0.2, "critical_chance_pct": 10.5, "critical_resistance_pct": 2.1, "move_speed_cm_per_tick": 24}}}
	func _equipment_post(endpoint: String, payload: Dictionary) -> Dictionary:
		posts.append({"endpoint": endpoint, "payload": payload.duplicate(true)})
		await get_tree().process_frame
		if not reject.is_empty():
			return {"ok": false, "error": reject, "_status_code": 409}
		if endpoint == "/equipment/":
			for index: int in warehouse.size():
				var item: Dictionary = warehouse[index]
				if int(item.id) == int(payload.item_instance_id):
					item.version += 1
					item.location_type = "EQUIPPED"
					equipped.append({"hero_id": 701, "slot": payload.slot, "item_id": item.template.id, "item_instance_id": item.id, "item": item.template.duplicate(true), "item_instance": item.duplicate(true)})
					warehouse.remove_at(index)
					break
		elif endpoint == "/inventory/move":
			for index: int in overflow.size():
				if int(overflow[index].item_instance_id) == int(payload.item_instance_id):
					var item := overflow[index].duplicate(true)
					item.id = item.item_instance_id
					item.version += 1
					warehouse.append(item)
					overflow.remove_at(index)
					break
		elif endpoint == "/equipment/unequip":
			for index: int in equipped.size():
				if int(equipped[index].item_instance_id) == int(payload.item_instance_id):
					var item: Dictionary = equipped[index].item_instance.duplicate(true)
					item.version += 1
					item.location_type = "WAREHOUSE"
					warehouse.append(item)
					equipped.remove_at(index)
					break
		return {"ok": false, "_status_code": 0, "error": "controlled lost response"} if lose_response else {"ok": true}

var checks := 0
var failures: Array[String] = []


func _ready() -> void:
	call_deferred("_run")


func _check(condition: bool, label: String) -> void:
	checks += 1
	if not condition:
		failures.append(label)
		push_error(label)


func _item(physical := 101, slot := "helmet") -> Dictionary:
	return {"id": physical, "owner_user_id": OWNER, "version": 1, "location_type": "WAREHOUSE", "template": {"id": 1 if slot == "helmet" else 3, "name": "DEMO // Graphite helmet 2772ac56" if slot == "helmet" else "DEMO // Resonance token 2772ac56", "type": "equipment" if slot == "helmet" else "artifact", "slot_type": slot, "bonus_defense": 3 if slot == "helmet" else 0, "bonus_luck": 0 if slot == "helmet" else 1}}


func _fixture() -> WarehouseFixture:
	get_tree().root.get_node("AppState").set_user({"id": OWNER})
	get_tree().root.get_node("AppState").set_active_hero_id(HERO)
	var scene := WarehouseFixture.new()
	get_tree().root.add_child(scene)
	scene.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	scene._build_ui()
	scene._selected_hero_id = HERO
	scene._heroes = [{"id": HERO, "name": "Fixture hero"}, {"id": HERO + 1, "name": "Other hero"}]
	scene.warehouse = [_item(), _item(102, "artifact")]
	return scene


func _idle(scene: WarehouseFixture) -> void:
	for frame in range(45):
		await get_tree().process_frame
		if not scene._inventory_action_pending:
			return
	_check(false, "controlled equipment request settles")


func _run() -> void:
	get_tree().root.size = Vector2i(1280, 720)
	var scene := _fixture()
	await scene._refresh_all()
	_check(scene._equipment_state_known and scene._selected_hero.id == HERO, "normal guarded read assembles selected owned hero")
	for frame in range(3):
		await get_tree().process_frame
	var equip_rect := scene._equip_selected_button.get_global_rect()
	_check(Rect2(Vector2.ZERO, Vector2(get_tree().root.size)).encloses(equip_rect), "explicit Equip control fits 1280x720 viewport")
	for locale: String in ["en", "uk", "pl"]:
		Words.Language.set_locale(locale)
		_check(Presentation.modifiers({"bonus_strength": 2, "bonus_endurance": 3, "bonus_intelligence": 4}) == Words.text("equipment_modifier") % ["STA", 5] + ", " + Words.text("equipment_modifier") % ["WIL", 4], "legacy columns map to canonical attributes once in " + locale)
		_check(Presentation.modifiers({"bonus_defense": 3}).contains("DEF"), "real armor bonus label in " + locale)
		_check(scene._equipment_error({"error": "Warehouse full"}) == Words.text("equipment_warehouse_full"), "full Warehouse error in " + locale)
		_check(scene._equipment_error({"error": "item version conflict"}) == Words.text("equipment_not_available"), "stale physical item error in " + locale)
		_check(scene._equipment_error({"error": "slot occupied"}) == Words.text("equipment_slot_occupied"), "occupied slot error in " + locale)
		var text := Info.equipment_stats_text(scene._selected_hero)
		_check(text.contains(Stats.tooltip(scene._selected_hero, "defense")) and text.contains("14"), "profile base/equipment/effective values in " + locale)
		_check(Stats.value(scene._selected_hero, "armor_efficiency") == null and Stats.formatted_value(scene._selected_hero, "armor_efficiency") == "—", "missing derived armor is never fabricated from another source in " + locale)
		_check(Stats.tooltip(scene._selected_hero, "health").contains("MHP"), "HLT tooltip distinguishes primary from maximum HP in " + locale)
	Words.Language.set_locale("en")
	var material := _item(999, "artifact")
	material.template.type = "material"
	scene._on_storage_slot_selected(0, material)
	_check(scene._equip_selected_button.disabled and not scene._is_equipment_item(material), "legacy artifact-slot material has disabled Equip")
	_check(not scene._item_matches_filter(material, "equipment") and scene._item_matches_filter(material, "resources") and scene._item_matches_filter(material, "all"), "physical material remains in resources/all and is excluded from equipment filter")
	var legacy_armor := _item(998, "helmet")
	legacy_armor.template.type = "armor"
	_check(scene._is_equipment_item(legacy_armor) and scene._equipment_slot_nodes.helmet._can_drop_data(Vector2.ZERO, {"kind": "inventory_item", "item": legacy_armor}), "server-supported legacy armor remains a valid helmet drop")
	scene._equip_selected_storage_item()
	await scene._equip_item_instance("artifact", material)
	_check(scene.posts.is_empty(), "forced material Equip signal cannot submit a mutation")
	var item := scene.warehouse[0].duplicate(true)
	scene._on_storage_slot_selected(0, item)
	_check(not scene._equip_selected_button.disabled and scene._selected_storage_item.id == 101 and scene._details_label.text.contains(item.template.name) and not scene._details_label.text.contains("#101"), "selected item retains physical identity and visible name with explicit Equip")
	scene._equip_selected_storage_item()
	scene._on_equipment_drop_item("helmet", {"kind": "inventory_item", "item": item})
	scene._unequip_slot("helmet")
	_check(scene.posts.size() == 1 and scene._equip_selected_button.disabled, "double click, drag and unequip share one pending lock")
	await _idle(scene)
	_check(scene.posts[0].payload == {"hero_id": HERO, "item_instance_id": 101, "slot": "helmet", "expected_version": 1}, "equip sends physical ID/version and exact legal hero/slot")
	_check(scene._equipment_by_slot.helmet.item_instance_id == 101 and scene._selected_hero.equipment_stats.effective.defense == 17, "equip refresh uses exact server slot and effective stat")
	_check(scene._selected_hero.stats.defense == 14, "client never mutates innate base attribute")
	_check(Presentation.instance_id(scene._equipment_slot_nodes.helmet.equipment) == 101 and scene._equipment_slot_nodes.helmet.tooltip_text.contains(item.template.name), "compact equipped target retains physical identity with full name tooltip")
	var actual_card: Variant = scene._equipment_slot_nodes.helmet
	var scroll_parent: Node = actual_card._unequip_button.get_parent()
	while scroll_parent != null:
		if scroll_parent is ScrollContainer:
			scroll_parent.ensure_control_visible(actual_card._unequip_button)
		scroll_parent = scroll_parent.get_parent()
	await get_tree().process_frame
	_check(Rect2(Vector2.ZERO, Vector2(get_tree().root.size)).encloses(actual_card._unequip_button.get_global_rect()), "actual-length authored item name keeps Unequip within viewport")
	_check(Info.equipment_summary_text(scene._equipment_by_slot).contains(item.template.name), "normal profile summary uses authored item name")
	await scene._refresh_all()
	_check(scene._selected_hero.equipment_stats.effective.defense == 17 and scene.posts.size() == 1, "Refresh never stacks a modifier or repeats POST")
	item = scene.warehouse[0].duplicate(true)
	scene.lose_response = true
	await scene._equip_item_instance("artifact", item)
	_check(scene.posts.size() == 2 and scene._equipment_by_slot.artifact.item_instance_id == 102, "lost equip response reconciles committed instance without blind retry")
	_check(scene._selected_hero.equipment_stats.effective.defense == 17 and scene._selected_hero.equipment_stats.effective.luck == 7, "both contributions come from authoritative profile")
	_check(Info.equipment_summary_text(scene._equipment_by_slot).contains(item.template.name), "artifact remains visible in profile equipment summary")
	var reentered := _fixture()
	reentered.warehouse = scene.warehouse.duplicate(true)
	reentered.equipped = scene.equipped.duplicate(true)
	await reentered._refresh_all()
	_check(reentered._equipment_by_slot == scene._equipment_by_slot and reentered._selected_hero == scene._selected_hero, "fresh scene restores loadout/profile from server fixture without local gear cache")
	_check(reentered.posts.is_empty(), "scene reentry reads saved loadout without repeat mutation")
	reentered.queue_free()
	await get_tree().process_frame
	scene.lose_response = false
	scene.fail_ownership = true
	await scene._unequip_slot("helmet")
	_check(scene.posts.size() == 2 and scene._equipment_by_slot.has("helmet"), "failed ownership lookup cannot send guessed unequip")
	scene.fail_ownership = false
	scene.reject = "Warehouse full"
	await scene._unequip_slot("helmet")
	_check(scene._equipment_by_slot.has("helmet") and scene.warehouse.is_empty(), "full Warehouse rejection never invents an unequipped copy")
	scene.reject = ""
	await scene._unequip_slot("helmet")
	_check(scene._equipment_by_slot.has("artifact") and not scene._equipment_by_slot.has("helmet") and scene.warehouse[0].id == 101, "unequip returns the same physical instance to Warehouse")
	_check(scene._selected_hero.equipment_stats.effective.defense == 14 and scene._selected_hero.equipment_stats.effective.luck == 7, "removing armor removes only its contribution")
	await scene._unequip_slot("artifact")
	_check(scene._selected_hero.equipment_stats.effective == scene._selected_hero.equipment_stats.base and scene.warehouse.size() == 2, "both removed returns exact baseline without duplicate cards")
	var before := scene.posts.size()
	var foreign := _item()
	foreign.owner_user_id = OWNER + 1
	await scene._equip_item_instance("helmet", foreign)
	await scene._equip_item_instance("artifact", _item())
	foreign = _item()
	foreign.version = 0
	await scene._equip_item_instance("helmet", foreign)
	_check(scene.posts.size() == before, "foreign owner, illegal slot and missing version cannot send mutation")
	scene.fail_reads = true
	await scene._refresh_all()
	_check(not scene._equipment_state_known and scene._selected_hero.is_empty() and scene._equipment_by_slot.is_empty(), "failed refresh clears unconfirmed stats/loadout")
	await scene._equip_item_instance("helmet", _item())
	_check(scene.posts.size() == before and scene._equip_selected_button.disabled, "failed reconciliation locks mutation until successful refresh")
	scene.fail_reads = false
	await scene._refresh_all()
	scene._load_selected_hero()
	scene._selected_hero_id = HERO + 1
	scene._view_revision += 1
	scene._selected_hero = {"id": HERO + 1, "name": "new selected hero"}
	await get_tree().process_frame
	await get_tree().process_frame
	_check(scene._selected_hero.id == HERO + 1, "late old-hero GET does not replace current state")
	scene._selected_hero_id = HERO
	await scene._refresh_all()
	scene._equip_item_instance("helmet", scene.warehouse[0].duplicate(true))
	scene._selected_hero_id = HERO + 1
	scene._view_revision += 1
	scene._selected_hero = {"id": HERO + 1, "name": "new selected hero"}
	scene.value_hero = HERO + 1
	# A newer hero read may already be in flight when the old move commits.
	var newer_read_context := scene._equipment_context()
	scene._refresh_button.disabled = true
	scene._load_inventory()
	await get_tree().process_frame
	await get_tree().process_frame
	_check(scene._selected_hero.id == HERO + 1 and scene._equipment_by_slot.is_empty(), "late committed equip cannot apply loadout to another selected hero")
	_check(not scene._equipment_state_known and not scene._inventory_action_pending and not scene._refresh_button.disabled, "stale same-owner mutation invalidates known state and leaves explicit Refresh enabled")
	_check(not scene._same_equipment_context(newer_read_context), "stale mutation cancels newer pre-commit read continuations")
	var posted := scene.posts.size()
	await scene._equip_item_instance("artifact", scene.warehouse[0].duplicate(true))
	_check(scene.posts.size() == posted and scene._equip_selected_button.disabled, "invalidated context cannot send another equipment mutation")
	await scene._refresh_all()
	_check(scene._equipment_state_known and scene._selected_hero.id == HERO + 1 and scene._equipment_by_slot.is_empty() and int(scene._inventory_slots[0].item.get("id", 0)) != 101, "explicit current-hero Refresh reconciles committed instance without applying another hero's loadout")
	scene._selected_hero_id = HERO
	scene.value_hero = HERO
	await scene._refresh_all()
	_check(scene._equipment_by_slot.helmet.item_instance_id == 101, "returning to original hero reconciles committed physical loadout")
	await scene._unequip_slot("helmet")
	var returned_helmet: Dictionary = {}
	for physical: Dictionary in scene.warehouse:
		if int(physical.id) == 101:
			returned_helmet = physical.duplicate(true)
	scene._equip_item_instance("helmet", returned_helmet)
	get_tree().root.get_node("AppState").set_user({"id": OWNER + 1})
	await get_tree().process_frame
	await get_tree().process_frame
	_check(scene._equipment_by_slot.is_empty() and scene._selected_hero.is_empty() and not scene._equipment_state_known and not scene._inventory_action_pending, "late old-account response clears prior-owner data and unlocks Refresh without applying gear")
	scene.queue_free()
	await get_tree().process_frame

	await _test_overflow()
	await _test_exact_drop()

	# Same hero A -> B -> A is still a newer request; old A must not repaint it.
	get_tree().root.get_node("AppState").set_user({"id": OWNER})
	get_tree().root.get_node("AppState").set_active_hero_id(HERO)
	var detail: Variant = load("res://scenes/hero/HeroScene.tscn").instantiate()
	detail.set_script(HeroEquipmentFixture)
	get_tree().root.add_child(detail)
	detail._hero_request_revision = 1
	detail._load_equipment(HERO)
	detail._hero_request_revision = 3
	detail._equipment_by_slot = {"helmet": {"item_instance_id": 22}}
	await get_tree().process_frame
	await get_tree().process_frame
	_check(detail._equipment_by_slot.helmet.item_instance_id == 22 and detail.update_count == 0, "old A equipment GET cannot repaint latest A after A-B-A handoff")
	detail._load_equipment(HERO)
	detail.origin = "http://127.0.0.1:2"
	detail._equipment_by_slot = {"helmet": {"item_instance_id": 33}}
	await get_tree().process_frame
	await get_tree().process_frame
	_check(detail._equipment_by_slot.helmet.item_instance_id == 33 and detail.update_count == 0, "old-origin equipment GET cannot repaint current profile")
	await detail._load_equipment(HERO)
	_check(detail._equipment_by_slot.helmet.item_instance_id == 11 and detail.update_count == 1, "current revision and origin still render authoritative equipment")
	detail.queue_free()
	await get_tree().process_frame
	await _test_physical_craft()
	print("[WarehouseEquipmentTest] checks=%d failures=%d; controlled transport/state fixtures, no HTTP/DB/combat" % [checks, failures.size()])
	get_tree().quit(0 if failures.is_empty() else 1)


func _test_overflow() -> void:
	var scene := _fixture()
	await scene._refresh_all()
	_check(not scene._overflow_box.visible, "empty confirmed overflow keeps additional controls hidden")
	var physical := {"item_instance_id": 801, "template_item_id": 2, "stack_qty": 1, "version": 7, "template": {"id": 2, "name": "DEMO // Alloy 2772ac56", "type": "material", "slot_type": "artifact"}}
	scene.overflow = [physical.duplicate(true)]
	await scene._refresh_all()
	_check(scene._overflow_box.visible and scene._overflow_list.item_count == 1 and scene._recover_overflow_button.disabled, "overflow is visible but recovery requires explicit item selection")
	for locale: String in ["en", "uk", "pl"]:
		Words.Language.set_locale(locale)
		scene._render_overflow()
		_check(scene._overflow_list.get_item_text(0) == "DEMO // Alloy 2772ac56" and scene._overflow_list.get_item_metadata(0).item_instance_id == 801, "overflow retains physical identity in metadata and displays supplied name in " + locale)
		scene._recover_overflow_button.text = Words.text("overflow_recover")
		for frame in range(3):
			await get_tree().process_frame
		_check(Rect2(Vector2.ZERO, Vector2(get_tree().root.size)).encloses(scene._recover_overflow_button.get_global_rect()), "normal recovery control fits 1280x720 in " + locale)
	Words.Language.set_locale("en")
	scene._on_overflow_selected(0)
	scene.lose_response = true
	scene._recover_selected_overflow()
	scene._recover_selected_overflow()
	_check(scene.posts.size() == 1 and scene._recover_overflow_button.disabled, "overflow recovery shares pending lock against double intent")
	await _idle(scene)
	_check(scene.posts[0].payload == {"item_instance_id": 801, "expected_version": 7, "warehouse_x": 2, "warehouse_y": 0}, "overflow recovery moves exact existing ID/version into first free canonical coordinates")
	_check(scene.overflow.is_empty() and not scene._overflow_box.visible and scene.warehouse.back().id == 801 and scene.warehouse.back().version == 8, "lost recovery response reconciles same physical item without retry or local duplicate")
	scene.lose_response = false
	physical.item_instance_id = 802
	scene.overflow = [physical.duplicate(true)]
	await scene._refresh_all()
	for row: Dictionary in scene._inventory_slots:
		row.item = _item(1234)
	scene._on_overflow_selected(0)
	await scene._recover_selected_overflow()
	_check(scene.posts.size() == 1 and scene._status_lines.back().contains(Words.text("overflow_full")), "full grid preserves overflow entitlement without a mutation")
	scene.fail_overflow = true
	await scene._refresh_all()
	_check(not scene._overflow_known and scene._overflow_box.visible and scene._recover_overflow_button.disabled and scene._overflow_list.get_item_text(0) == Words.text("overflow_unavailable"), "failed overflow read cannot reuse previous selected version")
	scene.fail_overflow = false
	await scene._refresh_all()
	scene._on_overflow_selected(0)
	scene._recover_selected_overflow()
	get_tree().root.get_node("AppState").set_user({"id": OWNER + 1})
	await get_tree().process_frame
	await get_tree().process_frame
	_check(scene._overflow_entries.is_empty() and scene._selected_overflow_item.is_empty() and not scene._equipment_state_known and scene._recover_overflow_button.disabled, "late old-account recovery clears previous owner's overflow and requires Refresh")
	scene.queue_free()
	await get_tree().process_frame


func _alloy(physical: int, quantity := 1) -> Dictionary:
	return {"id": physical, "template_item_id": 2, "owner_user_id": OWNER, "version": 1, "location_type": "WAREHOUSE", "stack_qty": quantity, "template": {"id": 2, "name": "DEMO // Alloy 2772ac56", "type": "material", "slot_type": "artifact"}}


func _test_exact_drop() -> void:
	var scene := _fixture()
	await scene._refresh_all()
	await scene._on_storage_keyboard_activated(0, scene.warehouse[0])
	await scene._on_storage_keyboard_activated(23, {})
	_check(scene.posts.size() == 1 and scene.posts[0].endpoint == "/inventory/move" and scene.posts[0].payload.warehouse_x == 3 and scene.posts[0].payload.warehouse_y == 4, "keyboard selection sends one move to the canonical cell")
	var old_item: Dictionary = scene.warehouse[0].duplicate(true)
	old_item.version += 1
	await scene._on_storage_drop_item(23, {"kind": "inventory_item", "slot_index": 0, "item": old_item})
	_check(scene.posts.size() == 1, "stale dragged version is rejected before sending a write")
	await scene._equip_item_instance("helmet", scene.warehouse[0].duplicate(true))
	var drag := {"kind": "equipped_item", "hero_id": HERO, "slot_key": "helmet", "item_instance_id": 101}
	var before := scene.posts.size()
	await scene._on_storage_drop_item(0, drag)
	_check(scene.posts.size() == before, "occupied destination rejects drag without a write")
	var stale := drag.duplicate(true)
	stale.item_instance_id = 999
	await scene._on_storage_drop_item(23, stale)
	_check(scene.posts.size() == before, "replaced item cannot be unequipped by a stale drag")
	await scene._on_storage_drop_item(23, drag)
	var payload: Dictionary = scene.posts.back().payload
	_check(scene.posts.size() == before + 1 and payload.item_instance_id == 101 and payload.expected_version == 2 and payload.warehouse_x == 3 and payload.warehouse_y == 4, "equipped drag sends same physical identity and selected canonical cell")
	scene.queue_free()
	await get_tree().process_frame


func _craft_recipe() -> Dictionary:
	return {"id": 1, "name": "DEMO // Token fabrication 2772ac56", "grade": 1, "craft_time_sec": 2, "result_item_id": 3, "result_item": {"id": 3, "name": "DEMO // Resonance token 2772ac56"}, "resources": [{"item_template_id": 2, "resource_id": 151, "quantity": 2, "item_template": {"id": 2, "name": "DEMO // Alloy 2772ac56"}}]}


func _test_physical_craft() -> void:
	NetworkManager.set_script(CraftTransportFixture)
	var scene := _fixture()
	scene.warehouse = [_alloy(801), _alloy(802)]
	scene._craft_store = scene.MarketOperation.new("user://craft-focused.cfg")
	await scene._refresh_all()
	scene._on_storage_slot_selected(0, scene.warehouse[0])
	_check(not scene._list_selected_item_button.disabled and scene._equip_selected_button.disabled, "owned physical material can list while its legacy artifact slot remains non-equippable")
	var recipe := _craft_recipe()
	var foreign := _alloy(803)
	foreign.owner_user_id = OWNER + 1
	var escrowed := _alloy(804)
	escrowed.location_type = "AUCTION"
	var consumed := _alloy(805)
	consumed.location_type = "CONSUMED"
	for item: Dictionary in [foreign, escrowed, consumed, _alloy(806, 0), scene.warehouse[0].duplicate(true)]:
		scene._inventory_slots.append({"item": item})
	scene._resource_entries = [{"id": 151, "quantity": 999, "code": "alloy"}]
	scene._rebuild_available_resource_maps()
	_check(scene._available_quantity_for_requirement(recipe.resources[0]) == 2 and scene._canonical_craft_inputs(recipe).size() == 2, "physical recipe counts only two canonical owned available units, excluding aggregate151 and unavailable rows")
	var repeated := recipe.duplicate(true)
	repeated.resources.append(repeated.resources[0].duplicate(true))
	scene._available_by_template_id[2] = 3
	_check(not scene._recipe_can_start(repeated), "three available units cannot satisfy two requirements of two for the same template")
	scene._show_recipe_modal(repeated)
	var repeated_label: Label = scene._modal_requirements_list.find_child("RequirementQuantityLabel", true, false)
	_check(repeated_label != null and repeated_label.text.contains("3 / 4"), "duplicate requirements show the combined deficit")
	scene._available_by_template_id[2] = 4
	_check(scene._recipe_can_start(repeated), "four units satisfy both requirements for the same template")
	scene._rebuild_available_resource_maps()
	for locale: String in ["en", "uk", "pl"]:
		Words.Language.set_locale(locale)
		scene._show_recipe_modal(recipe)
		_check(scene._modal_content.text.contains(recipe.result_item.name) and scene._modal_content.text.contains("2") and not scene._modal_content.text.contains("backend") and not scene._modal_content.text.contains("contract"), "normal recipe shows actual output and duration without technical contract text in " + locale)
		for frame in range(3):
			await get_tree().process_frame
		var requirement_label: Label = scene._modal_requirements_list.find_child("RequirementQuantityLabel", true, false)
		_check(requirement_label != null and requirement_label.size.x >= 250 and requirement_label.size.y < 80 and requirement_label.text.contains("2 / 2") and Rect2(Vector2.ZERO, Vector2(get_tree().root.size)).encloses(requirement_label.get_global_rect()), "normal 1280x720 recipe requirement name and available/required quantity fit readably in " + locale)
		scene._available_by_template_id.clear()
		scene._show_recipe_modal(recipe)
		for frame in range(3):
			await get_tree().process_frame
		requirement_label = scene._modal_requirements_list.find_child("RequirementQuantityLabel", true, false)
		_check(requirement_label != null and requirement_label.size.x >= 250 and requirement_label.size.y < 80 and requirement_label.text.contains("0 / 2") and scene._modal_start_button.disabled, "consumed-input recipe keeps required/current zero quantity visible in " + locale)
		scene._rebuild_available_resource_maps()
	Words.Language.set_locale("en")
	scene._show_recipe_modal(recipe)
	scene._on_modal_start_craft()
	scene._on_modal_start_craft()
	_check(NetworkManager.craft_posts.size() == 1, "rapid craft-start signals send one logical request")
	for frame in range(35):
		await get_tree().process_frame
	_check(scene.get("_pending_craft") is Dictionary and NetworkManager.craft_posts.size() == 1, "lost craft response is reconciled or retained without sending a replacement request")
	_check(scene._pending_craft.is_empty() and scene._last_craft_start.id == 901 and scene._last_craft_start.operation_key == NetworkManager.craft_posts[0].payload.operation_key, "lost start response is acknowledged only by matching owned queue operation and recipe")
	var first_command: Dictionary = NetworkManager.craft_posts[0]
	_check(scene.MarketOperation.GenerationIdentity.valid_operation_id(first_command.payload.operation_key) and first_command.payload.inputs == [{"item_instance_id": 801, "expected_version": 1, "quantity": 1}, {"item_instance_id": 802, "expected_version": 1, "quantity": 1}], "craft start persists crypto UUID and exact eligible input IDs, versions and quantities")
	NetworkManager.craft_posts.clear()
	NetworkManager.craft_jobs.clear()
	NetworkManager.commit_craft = false
	scene.fail_reads = true
	scene._start_craft(recipe)
	for frame in range(12):
		await get_tree().process_frame
	var pending: Dictionary = scene._pending_craft.duplicate(true)
	var original: Dictionary = NetworkManager.craft_posts[0].duplicate(true)
	_check(not pending.is_empty() and not scene._craft_retry_allowed and scene._craft_store.load_pending(ServerConfig.base_url(), OWNER).pending == pending, "unknown craft outcome keeps durable original UUID and locks retry until a status read")
	var path: String = scene._craft_store.storage_path
	scene.queue_free()
	await get_tree().process_frame
	var reopened := _fixture()
	reopened._craft_store = reopened.MarketOperation.new(path)
	reopened.warehouse = [_alloy(801), _alloy(802)]
	await reopened._refresh_all()
	_check(reopened._pending_craft == pending and reopened._craft_retry_allowed and NetworkManager.craft_posts.size() == 1, "fresh store and Warehouse reconcile pending craft using reads only after navigation/reload")
	reopened._show_recipe_modal(recipe)
	NetworkManager.commit_craft = true
	await reopened._on_modal_start_craft()
	_check(NetworkManager.craft_posts.size() == 2 and NetworkManager.craft_posts[1] == original and reopened._pending_craft.is_empty(), "explicit craft retry reuses exact original key, endpoint, inputs and payload then acknowledges matched job")
	NetworkManager.craft_jobs.clear()
	reopened._start_craft(recipe)
	for frame in range(24):
		await get_tree().process_frame
	_check(NetworkManager.craft_posts[2].payload.operation_key != original.payload.operation_key, "a second intentional craft receives a distinct UUID rather than the old input hash")
	NetworkManager.craft_jobs.clear()
	NetworkManager.commit_craft = false
	reopened._start_craft(recipe)
	get_tree().root.get_node("AppState").set_user({"id": OWNER + 1})
	for frame in range(12):
		await get_tree().process_frame
	_check(reopened._craft_queue.is_empty() and not reopened._equipment_state_known and reopened._pending_craft.is_empty() and not reopened._modal_overlay.visible, "late craft response cannot expose old account queue or enable new owner mutations")
	reopened.queue_free()
	await get_tree().process_frame
	var finishing := _fixture()
	NetworkManager.craft_jobs.clear()
	NetworkManager.craft_jobs.append({"id": 901, "user_id": OWNER, "recipe_id": 1, "operation_key": original.payload.operation_key, "status": "IN_PROGRESS", "ready_at": "2000-01-01T00:00:00"})
	NetworkManager.lose_craft_response = false
	await finishing._refresh_all()
	var prior: int = NetworkManager.craft_posts.size()
	finishing._finish_craft(901)
	finishing._finish_craft(901)
	_check(NetworkManager.craft_posts.size() == prior + 1, "rapid finish signals share the craft busy guard")
	for frame in range(24):
		await get_tree().process_frame
	_check(finishing._last_craft_result.output_item_instance_id == 903 and finishing._craft_queue[0].status == "COMPLETED", "finish displays server output instance identity and refreshed completed queue")
	finishing.queue_free()
	await get_tree().process_frame
