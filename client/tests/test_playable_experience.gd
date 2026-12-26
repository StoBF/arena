extends Node
## Component layout/domain checks; Main reservation geometry has a separate shell gate.
const Stats := preload("res://scripts/ui/components/StatPresentation.gd")
const Dock := preload("res://scripts/ui/components/GlobalChatDock.gd")
const ChatTests := preload("res://tests/test_hub_chat_binding.gd")
const Words := preload("res://scripts/ui/experience/ExperienceText.gd")
const Info := preload("res://scripts/ui/components/HeroInfoPanel.gd")
const Market := preload("res://scenes/auction/AuctionScene.gd")
class OfflineSponsor extends "res://scripts/ui/experience/SponsorPlacement.gd":
	func refresh() -> void: pass # Presentation fixtures never contact a configured backend.
class HubFixture extends "res://scenes/hub/PlayerHubScene.gd":
	var navigated_to := ""
	func _load_data() -> void: pass
	func _on_generate_pressed() -> void: navigated_to = "Generate"
	func _on_arena_pressed() -> void: navigated_to = "Arena"
class HeroFixture extends "res://scenes/hero/HeroScene.gd":
	func _load_data() -> void: pass
class MarketFixture extends "res://scenes/auction/AuctionScene.gd":
	var fixture_detail: Dictionary = {}
	func _load_initial_data() -> void: pass
	func _market_get(_endpoint: String, _headers: PackedStringArray = PackedStringArray()) -> Dictionary:
		return fixture_detail.merged({"ok": true}, true)
class WarehouseFixture extends "res://scenes/warehouse/WarehouseScene.gd":
	func _load_initial_state() -> void: pass
class GenerationFixture extends "res://scenes/generation/HeroGenerationScene.gd":
	func _load_data() -> void: pass
class MedicalFixture extends "res://scenes/medical/MedicalScene.gd":
	var refresh_calls := 0
	func _load_data() -> void: pass
	func _refresh_state() -> void: refresh_calls += 1
class SettingsFixture extends "res://scenes/settings/SettingsScene.gd":
	pass
var _checks := 0
var _failures: Array[String] = []

func _ready() -> void:
	_run.call_deferred()

func _check(value: bool, description: String) -> void:
	_checks += 1
	if not value:
		_failures.append(description)
		push_error(description)

func _hero() -> Dictionary:
	return {"id": 17, "owner_id": 1, "name": "Олександра Найдовше Ім’я · Aleksandra Najdłuższa", "primary_role": "VANGUARD", "hero_generation_level": 3, "current_hp": 80, "condition": "wounded", "available_for_gameplay": true, "stats": {"health": 100, "stamina": 90, "defense": 40, "vision": 20, "speed": 30, "agility": 50, "luck": 8, "willpower": 12}, "derived_stats": {"max_hp": 231, "accuracy": 55}, "skills": [{"skill_code": "actual_skill", "stamina_cost_value": 4, "cooldown_value": 2, "catalog": {"display_name": "Actual catalog ability", "description_short": "From the server payload"}}], "body_parts": [{"part_name": "head", "status": "injured", "current_hp": 30, "max_hp": 40}], "history": [], "titles": []}

func _recorded_market_lot() -> Dictionary:
	# Exact selected-lot payload recorded before the G2 buyer's bid. Missing
	# detailed stats remain missing; this is an explicit offline layout fixture.
	return {"buyout_price": "300.00", "created_at": "2026-11-01T16:37:47.768999", "current_price": "200.00", "end_time": "2026-11-02T16:37:47.768975", "hero": {"available_for_gameplay": false, "condition": "healthy", "hero_generation_level": 1.0, "id": 8.0, "is_dead": false, "is_deleted": false, "is_on_auction": true, "name": "Roger Mcmahon", "primary_role": "SUPPORT", "tactical_market_profile": {"confidence": "low", "demand_tier_hint": "developing", "filter_tags": [], "market_profile_score": 44.0, "signature_identity": "Capable support specialist"}}, "hero_detail": null, "hero_id": 8.0, "id": 4.0, "seller_id": 19.0, "starting_price": "200.00", "status": "active", "winner_id": null}

func _inside_viewport(control: Control, resolution: Vector2i) -> bool:
	var rect := control.get_global_rect()
	return control.is_visible_in_tree() and rect.position.x >= -1 and rect.position.y >= -1 and rect.end.x <= resolution.x + 1 and rect.end.y <= resolution.y + 1 and rect.size.x > 0 and rect.size.y > 0

func _run() -> void:
	AppState.set_user({"id": 1, "nickname": "Test owner", "balance": "9007199254740993.01", "reserved": "50.00"})
	HeroManager._heroes = [_hero()]
	var chat := ChatTests.CounterChat.new()
	add_child(chat)
	var dock := Dock.new()
	dock.chat_manager = chat
	add_child(dock)
	dock.show() # Offline authenticated view fixture; no usable network credentials.
	var dock_identity := dock.get_instance_id()
	_check(Market._decimal_less("9007199254740992.99", "9007199254740993.00"), "decimal ordering preserves large adjacent amounts")
	_check(not Market._decimal_less("10.10", "10.1"), "equivalent decimal prices compare equal")
	_check(Market._decimal_less("0009.99", "10.00"), "leading zeros do not change price order")
	_check(ClientSettings.common_resolutions().has(Vector2i(1024, 768)), "1024x768 is a supported user-selectable resolution")
	ClientSettings.set_reduced_motion(true)
	ClientSettings.load_settings()
	_check(ClientSettings.reduced_motion_enabled(), "reduced motion persists in isolated user settings")
	var model: Node = load("res://scenes/presentation/Hero3D.tscn").instantiate()
	model.install_action_animation_library = false
	add_child(model)
	model.set_preview_pose()
	_check(model._preview_mode and not model.is_processing() and not model._preview_idle_player.is_playing(), "reduced motion pauses only real hero preview idle")
	ClientSettings.set_reduced_motion(false)
	_check(model._preview_idle_player.is_playing() and model.is_processing(), "disabling reduced motion resumes preview idle")
	remove_child(model)
	model.queue_free()
	var info := Info.new()
	add_child(info)
	info.render(_hero())
	var canonical_primary := 0
	for field: String in Stats.PRIMARY:
		var cell: Label = info._stat_cells[field]
		if cell.text == "%s %s" % [Stats.code(field), Stats.formatted_value(_hero(), field)] and cell.is_visible_in_tree() and not cell.tooltip_text.is_empty():
			canonical_primary += 1
	_check(canonical_primary == 8 and not info._stat_cells.has("strength"), "exactly eight real primary attributes use shared three-letter codes and localized tooltips")
	_check(info._skills_label.text.contains("Actual catalog ability"), "abilities come from actual payload catalog")
	_check(info._record_label.text.contains("—"), "missing wins and losses are not fabricated from kills/deaths")
	info.render({"id": 18, "name": "Missing records"})
	_check(not info._stats_label.text.contains("100"), "missing primary values do not use invented defaults")
	remove_child(info)
	info.queue_free()
	var cases: Array = [
		["hub", "res://scenes/hub/PlayerHubScene.tscn", HubFixture],
		["heroes", "res://scenes/hero/HeroScene.tscn", HeroFixture],
		["market", "res://scenes/auction/AuctionScene.tscn", MarketFixture],
		["warehouse", "res://scenes/warehouse/WarehouseScene.tscn", WarehouseFixture],
		["generation", "res://scenes/generation/HeroGenerationScene.tscn", GenerationFixture],
		["medical", "res://scenes/medical/MedicalScene.tscn", MedicalFixture],
		["settings", "res://scenes/settings/SettingsScene.tscn", SettingsFixture],
	]
	for locale: String in ["en", "uk", "pl"]:
		Words.Language.set_locale(locale)
		for item: Array in cases:
			var scene: Control = load(item[1]).instantiate()
			scene.set_script(item[2])
			if str(item[0]) == "market":
				scene.fixture_detail = _recorded_market_lot()
			add_child(scene)
			# Replace deferred sponsor refresh before its first frame; keep existing fallback controls.
			for sponsor: Node in get_tree().get_nodes_in_group("sponsor_placements"):
				if scene.is_ancestor_of(sponsor):
					sponsor.set_script(OfflineSponsor)
			move_child(dock, get_child_count() - 1)
			if str(item[0]) == "market":
				scene._hero_lots_raw.assign([_recorded_market_lot()])
				scene._switch_tab(Market.AuctionTab.HERO)
				scene._on_lot_selected(0)
			var resolutions := [Vector2i(1024, 768), Vector2i(1280, 720), Vector2i(1920, 1080), Vector2i(1366, 768)]
			if "--requested-sizes" in OS.get_cmdline_user_args(): resolutions = [Vector2i(1366,768),Vector2i(1920,1080)]
			for resolution: Vector2i in resolutions:
				get_window().size = resolution
				for frame: int in range(3):
					await get_tree().process_frame
				var header := scene.find_child("ExperienceHeader", true, false) as Control
				if str(item[0]) == "warehouse":
					header = scene.find_child("TopBar", true, false) as Control
				_check(header != null and header.get_global_rect().end.x <= resolution.x + 1, "%s %s header fits %s" % [item[0], locale, resolution])
				for nav_name: String in ["SettingsBtn", "AuctionBtn", "GenerateBtn", "ArenaBtn", "HeroBtn", "WarehouseBtn", "LogoutBtn", "BackBtn", "ExitBtn"]:
					var nav := scene.find_child(nav_name, true, false) as Button
					if nav != null and nav.is_visible_in_tree():
						var font_width := nav.get_theme_font("font").get_string_size(nav.text, HORIZONTAL_ALIGNMENT_LEFT, -1, nav.get_theme_font_size("font_size")).x
						_check(nav.size.x + 1 >= font_width + nav.get_theme_stylebox("normal").get_minimum_size().x and nav.get_global_rect().end.x <= resolution.x + 1, "%s %s navigation text fits %s %s" % [item[0], locale, resolution, nav_name])
				if str(item[0]) == "hub":
					var primary := scene.find_child("CommandArenaButton", true, false) as Button
					_check(primary != null and primary.get_global_rect().end.y <= resolution.y and primary.size.x >= 100, "primary journey action fits %s %s" % [locale, resolution])
				if str(item[0]) == "warehouse":
					_check(scene.find_child("EquipmentSlot_weapon", true, false) == null, "warehouse has no weapon equip target")
				if str(item[0]) == "heroes":
					for action_name: String in ["DeleteHeroBtn", "SellHeroBtn", "DeletedHeroesBtn", "CompareHeroesButton", "MedicalCenterButton", "BackBtn"]:
						var action := scene.find_child(action_name, true, false) as Button
						var font_width := action.get_theme_font("font").get_string_size(action.text, HORIZONTAL_ALIGNMENT_LEFT, -1, action.get_theme_font_size("font_size")).x
						_check(_inside_viewport(action, resolution) and action.size.x + 1 >= font_width + action.get_theme_stylebox("normal").get_minimum_size().x, "hero action actual text fits %s %s %s" % [locale, resolution, action_name])
					var preview := scene.get_node("MainLayout/ContentArea/CenterPanel/CenterOverlay/PreviewContainer") as Control
					for slot: String in ["helmet", "shoulders", "chest", "gloves", "legs", "boots"]:
						var slot_button: Button = scene._slot_buttons[slot]
						var slot_rect := slot_button.get_global_rect()
						var preview_rect := preview.get_global_rect().grow(1)
						_check(_inside_viewport(slot_button, resolution) and preview_rect.encloses(slot_rect), "six hero equipment controls stay inside preview %s %s %s" % [locale, resolution, slot])
				if str(item[0]) == "market":
					_check(_inside_viewport(scene, resolution) and _inside_viewport(header, resolution), "selected real market lot keeps root and brand inside %s %s" % [locale, resolution])
					for action: Control in [scene._bid_amount_field, scene._bid_btn, scene._buyout_btn, scene._back_btn]:
						if action == scene._back_btn and not action.is_visible_in_tree(): continue # Main supplies persistent navigation.
						_check(_inside_viewport(action, resolution), "selected real market lot action remains accessible %s %s %s" % [locale, resolution, action.name])
					var profile := scene.find_child("LotProfileScroll", true, false) as ScrollContainer
					var needs_scroll: bool = profile != null and scene._lot_profile_content.get_combined_minimum_size().y > profile.size.y + 1
					_check(profile != null and _inside_viewport(profile, resolution) and profile.vertical_scroll_mode != ScrollContainer.SCROLL_MODE_DISABLED and (not needs_scroll or profile.get_v_scroll_bar().max_value > profile.get_v_scroll_bar().page), "selected lot details and hero profile remain accessible within bounded workspace %s %s" % [locale, resolution])
					if needs_scroll:
						profile.scroll_vertical = 100
						await get_tree().process_frame
						_check(profile.scroll_vertical > 0 and _inside_viewport(scene._bid_btn, resolution) and _inside_viewport(scene._buyout_btn, resolution), "scrolling selected profile preserves visible transaction actions %s %s" % [locale, resolution])
						profile.scroll_vertical = 0
					_check(not scene._selected_hero_info_panel.visible and scene._selected_detail.text.contains(Words.text("no_data")), "summary lot does not fabricate unavailable hero stats")
			if str(item[0]) == "hub":
				var primary := scene.find_child("CommandArenaButton", true, false) as Button
				_check(scene._first_hero_card.visible and primary.text.begins_with(Words.text("generation")), "empty roster guides actual generation in %s" % locale)
				primary.pressed.emit()
				_check(scene.navigated_to == "Generate", "empty roster primary action opens real generation route")
				scene._roster = [_hero()]
				scene._render_hub_hero_presence()
				primary.pressed.emit()
				_check(not scene._first_hero_card.visible and scene.navigated_to == "Arena", "owned roster primary action opens real Arena route")
				scene._hero_info_panel.clear()
				_check(scene._hero_search.placeholder_text == Words.text("search_heroes") and scene._available_only.text == Words.text("available"), "Hub filter captions follow %s" % locale)
				_check(scene._hero_info_panel._name_label.text.begins_with(Words.text("name")) and scene._hero_info_panel._stats_label.text == Words.text("no_stats"), "empty hero identity and stats follow %s" % locale)
			if str(item[0]) == "generation":
				_check(scene._clear_btn.text == Words.text("clear") and scene._generate_action_btn.text == Words.text("generate_action") and dock.send.text == preload("res://scripts/ui/components/ChatPresentationText.gd").text("send"), "generation actions and shared chat follow %s" % locale)
			if str(item[0]) == "heroes":
				_check(scene._delete_hero_btn.text == Words.text("delete_hero") and scene._sell_hero_btn.text == Words.text("sell_hero") and scene._deleted_heroes_btn.text == Words.text("deleted_heroes"), "hero mutation captions follow %s" % locale)
				_check(scene.get_node("MainLayout/BottomStrip/BottomMargin/BottomVBox/StripTitle").text == Words.text("roster"), "hero dock title follows %s" % locale)
			if str(item[0]) == "warehouse":
				scene._render_equipment()
				_check(scene.find_child("WarehouseWorkspaces", true, false) == null and scene._recipe_search.placeholder_text == Words.text("search_recipes") and scene._equip_selected_button.text == Words.text("equip_drop") and scene._equipment_slot_nodes.helmet.slot_label == Words.equipment_slot("helmet"), "warehouse captions stay localized after authoritative rerender in %s" % locale)
			if str(item[0]) == "market":
				_check(scene._bid_btn.text == Words.text("market_bid") and scene._buyout_btn.text == Words.text("market_buyout") and scene._selected_title.text == str(scene._selected_row.get("display_name",Words.text("market_selected"))), "market actions and selected-lot identity follow %s" % locale)
				var chat_words := preload("res://scripts/ui/components/ChatPresentationText.gd")
				_check(dock.send.text == chat_words.text("send") and dock._tabs[2].text == chat_words.text("private"), "market shared chat captions follow %s" % locale)
				scene._selected_row = {"id": 8, "kind": "hero", "display_name": "Own hero", "raw": {"seller_id": 1, "buyout_price": "100.00"}}
				scene._request_transaction("buyout")
				_check(scene._confirmed_transaction.is_empty(), "own listing cannot open purchase confirmation")
				scene._selected_row = {"id": 9, "kind": "hero", "display_name": "Other hero", "raw": {"seller_id": 2, "buyout_price": null}}
				scene._request_transaction("buyout")
				_check(scene._confirmed_transaction.is_empty(), "missing buyout is accurately unavailable")
				scene._bid_amount_field.text = "123.45"
				scene._request_transaction("bid")
				_check(scene._confirmed_transaction.get("amount") == "123.45" and scene._transaction_dialog.visible, "bid requires confirmation of exact decimal amount")
				scene._transaction_dialog.hide()
			if str(item[0]) == "medical":
				scene._hero_id = 17
				var medical_hero := _hero()
				medical_hero["max_hp_override"] = null
				scene._render_state(medical_hero, {"condition": "wounded", "body_parts": [{"part": "head", "status": "injured", "requires_review": false, "heal_cost_gold": "25.00", "heal_duration_sec": 3600}, {"part": "left_leg", "status": "broken", "requires_review": true, "heal_cost_gold": null}], "active_heals": [], "healing_history": []})
				_check(scene.find_child("Treat_head", true, false) != null and scene.find_child("Treat_left_leg", true, false) == null, "M0 uses quoted injured part and excludes unsupported broken treatment")
				_check(scene.find_child("MedicalHPSummary", true, false).text.contains("MHP 231"), "null HP override falls back to the supplied authoritative maximum")
				scene._request_confirmation("start", {"part_name": "head"}, "25.00 gold")
				_check(scene._confirm.visible and not scene._pending, "paid treatment waits for explicit confirmation")
				var confirmation: Dictionary = scene._confirmation.duplicate(true)
				var refreshes: int = scene.refresh_calls
				scene._on_heroes_loaded([_hero()])
				_check(scene._confirm.visible and scene._confirmation == confirmation and scene.refresh_calls == refreshes, "same selected hero roster refresh preserves the open paid confirmation without redundant medical GET")
				scene._confirmation["user_id"] = 999
				scene._execute_confirmed()
				_check(not scene._pending, "stale user confirmation cannot execute a command")
				scene._refresh.disabled = true
				scene._request_confirmation("start", {"part_name": "head"}, "25.00 gold")
				_check(scene._confirmation.is_empty(), "medical refresh cannot open a quote against stale displayed state")
				scene._refresh.disabled = false
				scene._request_confirmation("start", {"part_name": "head"}, "25.00 gold")
				var other_hero := _hero()
				other_hero["id"] = 18
				scene._on_heroes_loaded([other_hero])
				_check(scene._hero_id == 18 and scene._confirmation.is_empty() and not scene._confirm.visible, "a different selected hero still invalidates the prior paid confirmation")
			_check(dock.get_instance_id() == dock_identity and chat.watchers == 1 and get_tree().get_nodes_in_group("global_chat_binding").size() == 1, "%s %s keeps one persistent chat instance and binding" % [item[0], locale])
			remove_child(scene)
			scene.queue_free()
			await get_tree().process_frame
	remove_child(dock)
	dock.queue_free()
	chat.queue_free()
	AppState.clear_tokens()
	# Flush queued fixture children before Godot performs its final leak audit.
	await get_tree().process_frame
	await get_tree().process_frame
	print("[PlayableExperienceTest] checks=%d failures=%d" % [_checks, _failures.size()])
	get_tree().quit(0 if _failures.is_empty() else 1)
