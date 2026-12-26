extends "res://scenes/Main.gd"
## Production shell layout without network, settings writes or navigation.
func _ready() -> void:
	theme = ThemeController.grid_theme
	UIManager.set_viewport(_viewport)
	UIManager.application_shell = self
	_build_application_dock()
	_build_command_deck()
	_build_result_notice()
	_update_application_space(AppState.user_id())
