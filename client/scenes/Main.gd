extends Control
## Application entry point. Routes to Login or PlayerHub based on auth state.

@onready var _viewport: Control = $Viewport


func _ready() -> void:
	theme = ThemeController.grid_theme
	UIManager.set_viewport(_viewport)

	EventBus.login_succeeded.connect(_on_login_success)
	EventBus.login_failed.connect(_on_login_failed)
	EventBus.register_succeeded.connect(_on_register_succeeded)
	EventBus.register_failed.connect(_on_register_failed)
	EventBus.logout_requested.connect(_on_logout)
	EventBus.scene_change_requested.connect(_on_scene_change_requested)
	EventBus.hero_selected.connect(_on_hero_selected)
	EventBus.active_hero_changed.connect(_on_active_hero_changed)

	if AppState.is_logged_in():
		print("[Main] Already logged in — loading PlayerHub")
		UIManager.navigate_to("PlayerHub")
	else:
		print("[Main] Not logged in — showing Login")
		UIManager.navigate_to("Login")


func _on_login_success(_user_data: Dictionary) -> void:
	print("[Main] Login succeeded — navigating to PlayerHub")
	UIManager.navigate_to("PlayerHub")


func _on_login_failed(error: String) -> void:
	print("[Main] Login failed: %s" % error)


func _on_register_succeeded(user_data: Dictionary) -> void:
	print("[Main] Register succeeded: id=%s" % str(user_data.get("id", "?")))


func _on_register_failed(error: String) -> void:
	print("[Main] Register failed: %s" % error)


func _on_scene_change_requested(scene_name: String) -> void:
	print("[Main] Scene change requested: %s" % scene_name)


func _on_hero_selected(hero: Dictionary) -> void:
	print("[Main] Hero selected: id=%s name=%s" % [
		str(hero.get("id", "?")),
		str(hero.get("name", "?")),
	])


func _on_active_hero_changed(hero_id: int) -> void:
	print("[Main] Active hero changed: id=%d" % hero_id)


func _on_logout() -> void:
	print("[Main] Logout — clearing state and returning to Login")
	AppState.clear_tokens()
	UIManager.navigate_to("Login")
