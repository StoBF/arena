extends Node

const Dock := preload("res://scripts/ui/components/GlobalChatDock.gd")
const ChatTests := preload("res://tests/test_hero_manager_chat.gd")

class OfflineSponsor extends "res://scripts/ui/experience/SponsorPlacement.gd":
	func refresh() -> void: pass # Keep this preview fixture offline.

class HubFixture extends "res://scenes/hub/PlayerHubScene.gd":
	func _load_data() -> void:
		pass

class HeroFixture extends "res://scenes/hero/HeroScene.gd":
	func _load_data() -> void:
		pass

var _failures: Array[String] = []
var _checks: int = 0

func _ready() -> void:
	_run.call_deferred()

func _check(condition: bool, description: String) -> void:
	_checks += 1
	if not condition:
		_failures.append(description)
		push_error("[HeroHubUITest] " + description)

func _hero(id: int, title: String, role: String, hp: int) -> Dictionary:
	return {"id": id, "name": title, "primary_role": role, "current_hp": hp,
		"hero_generation_level": id, "hero_coherence": 1.0, "stability": 1.0,
		"condition": "HEALTHY", "available_for_gameplay": true,
		"derived_stats": {"max_hp": 100}, "stats": {"health": 100, "stamina": 80,
		"defense": 40, "speed": 20, "agility": 30, "vision": 40, "luck": 10, "willpower": 30}}

func _run() -> void:
	AppState.set_user({"id": 1, "nickname": "Local Test", "balance": "1000"})
	var heroes: Array = [_hero(1, "Astra", "Tank", 100), _hero(2, "Vega", "Fighter", 72), _hero(3, "Nova", "Support", 85)]
	HeroManager._heroes = heroes
	var chat := ChatTests.FakeChat.new()
	add_child(chat)
	var dock := Dock.new()
	dock.chat_manager = chat
	add_child(dock)
	dock.show() # Authenticated presentation fixture without a usable network token.
	UIManager.global_chat_dock = dock
	var hub: Control = load("res://scenes/hub/PlayerHubScene.tscn").instantiate()
	hub.set_script(HubFixture)
	add_child(hub)
	for sponsor: Node in get_tree().get_nodes_in_group("sponsor_placements"):
		if hub.is_ancestor_of(sponsor):
			sponsor.set_script(OfflineSponsor)
	_check(dock.binding._messages == dock.messages, "hub chat controls are configured")
	hub._on_heroes_loaded(heroes)
	await get_tree().process_frame
	var preview: Node = hub._hero_model_instance
	_check(is_instance_valid(preview), "hub creates 3D preview")
	hub._update_hero_panels(heroes[1])
	_check(hub._hero_model_instance == preview and preview.hero_id == 2, "hero selection reuses model and changes displayed hero")
	_check(not preview.install_action_animation_library, "hub preview skips combat animation libraries")
	hub._show_empty_hero_state()
	_check(not preview.visible, "empty roster hides stale hero preview")
	hub._update_hero_panels(heroes[1])
	_check(preview.visible, "hero selection restores preview")
	hub._hero_search.text = "Vega"
	hub._refresh_roster_view()
	_check(hub._roster_count.text == "1 / 3", "hub filter count reflects visible roster")
	hub._hero_search.text = "no match"
	hub._refresh_roster_view()
	await get_tree().process_frame
	_check(hub._hero_strip_row.get_child(0).text == preload("res://scripts/ui/experience/ExperienceText.gd").text("no_matching_heroes"), "localized filtered empty state differs from no heroes")
	hub._hero_search.clear()
	hub._refresh_roster_view()
	dock.binding._channel = "general"
	dock.binding.append_message({"sender_id": 7, "nickname": "Mira", "text": "Ready for the next arena match?", "created_at": "2026-09-06T14:25:00"})
	dock.binding.append_message({"sender_id": 9, "nickname": "Atlas", "text": "My tank is back at full health.", "created_at": "2026-09-06T14:26:00"})
	dock.input.text = "Looking for a team"
	dock.binding._on_connection_changed(false)
	if OS.get_environment("HERO_UI_SHOW_PRIVATE") == "1":
		dock.binding._channel = "private"
		dock.binding._recipient_id = 7
		dock.binding._recipient.visible = true
		dock.binding._recipient.text = "7"
		dock.binding._on_inbox_changed([
			{"sender_id": 7, "nickname": "Mira", "unread_count": 104, "latest_text": "Ready for the next arena match?"},
			{"sender_id": 9, "nickname": "Atlas", "unread_count": 1, "latest_text": "My tank is back at full health."},
		], 105)
		dock._tabs[0].set_pressed_no_signal(false)
		dock._tabs[2].set_pressed_no_signal(true)
	for viewport_size in [Vector2i(1366, 768), Vector2i(1920, 1080)]:
		get_window().size = viewport_size
		for _frame in range(8):
			await get_tree().process_frame
		var filters: Control = hub._hero_search.get_parent()
		_check(filters.get_global_rect().end.x <= hub.size.x + 1, "roster controls fit viewport %s" % viewport_size)
		_check(dock.input.size.x > 40 and dock.messages.size.y > 80, "chat remains usable at %s" % viewport_size)
		_check(dock._tabs[2].get_global_rect().end.x <= hub.size.x, "private badge fits the window at %s" % viewport_size)
		if OS.get_environment("HERO_UI_CAPTURE_DIR") != "" and DisplayServer.get_name() != "headless":
			await RenderingServer.frame_post_draw
			var path: String = OS.get_environment("HERO_UI_CAPTURE_DIR").path_join("hub-%dx%d.png" % [viewport_size.x, viewport_size.y])
			_check(get_viewport().get_texture().get_image().save_png(path) == OK, "hub screenshot exported")
	UIManager.set_viewport(self)
	UIManager._current_scene = hub
	UIManager._current_scene_name = "PlayerHub"
	UIManager.navigate_to("Settings")
	_check(not hub.is_inside_tree() and UIManager._current_scene_name == "Settings", "navigation detaches old scene before next scene starts")
	await get_tree().process_frame
	var settings: Node = UIManager._current_scene
	remove_child(settings)
	settings.queue_free()
	UIManager._current_scene = null
	UIManager._current_scene_name = ""
	UIManager._history.clear()
	UIManager._viewport = null
	var detail: Control = load("res://scenes/hero/HeroScene.tscn").instantiate()
	detail.set_script(HeroFixture)
	add_child(detail)
	_check(is_instance_valid(dock.binding) and dock.binding._messages == dock.messages, "hero detail configures shared chat component")
	remove_child(detail)
	detail.queue_free()
	remove_child(dock)
	dock.queue_free()
	UIManager.global_chat_dock = null
	chat.queue_free()
	AppState.clear_tokens()
	await get_tree().process_frame
	await get_tree().process_frame
	print("[HeroHubUITest] checks=%d failures=%d" % [_checks, _failures.size()])
	get_tree().quit(0 if _failures.is_empty() else 1)
