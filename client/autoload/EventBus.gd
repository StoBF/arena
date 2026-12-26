extends Node
## Global signal bus for decoupled communication.

signal login_succeeded(user_data: Dictionary)
signal login_failed(error: String)
signal register_succeeded(user_data: Dictionary)
signal register_failed(error: String)
signal logout_requested
signal scene_change_requested(scene_name: String)

signal hero_selected(hero: Dictionary)
signal active_hero_changed(hero_id: int)
