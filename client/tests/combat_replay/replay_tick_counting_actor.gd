extends "res://scripts/combat_replay/ReplayCombatant.gd"
var ui_refreshes := 0
func _refresh_ui() -> void:
	ui_refreshes += 1
	super._refresh_ui()
