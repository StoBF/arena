extends "res://scripts/combat_replay/ReplayCombatant3D.gd"
var material_allocations := 0
func _material(color: Color, transparent: bool) -> StandardMaterial3D:
	material_allocations += 1
	return super._material(color, transparent)
