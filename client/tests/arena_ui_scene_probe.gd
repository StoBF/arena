extends "res://scenes/arena/ArenaScene.gd"
## Offline scene-layout probe: actual production setup, no auth/network calls.
func _ready() -> void:
	theme = ThemeController.grid_theme
	_connect_top_bar_pressed_handlers()
	_connect_bus()
	_setup_timers()
	_setup_canonical_hero_selection_panel()
	_setup_room_layout()
	_setup_player_flow()
	_ensure_result_return_button()
	_raid_boss_btn.disabled = true
	_set_state(ArenaState.MODE_SELECTION)
	_localize_arena()

func _restore_arena_room() -> void:
	pass

func _load_room_list() -> void:
	pass

func _refresh_room_data() -> void:
	pass

func _connect_room_ws(_room_id: int) -> void:
	pass

func _switch_chat_channel(_channel: String) -> void:
	pass

func _configure_raid_sponsor(_room_id: String, _code: String, _battle_uuid := "") -> void:
	pass
