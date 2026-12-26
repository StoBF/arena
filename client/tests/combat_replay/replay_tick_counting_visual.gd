extends "res://scripts/combat_replay/ReplayCombatant3D.gd"
var ui_refreshes := 0
var transform_refreshes := 0
func _refresh_debug_ui() -> void:
	ui_refreshes += 1
	super._refresh_debug_ui()
func _refresh_transform(time_ms: float) -> void:
	transform_refreshes += 1
	super._refresh_transform(time_ms)
