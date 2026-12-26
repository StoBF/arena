extends "res://scripts/ui/experience/SponsorPlacement.gd"
## Explicitly simulates sufficient visibility for headless report timing tests.
## It does not claim that a real window or player observed the placement.
var test_presented := false
func _is_presented() -> bool:
	return test_presented and is_visible_in_tree()
