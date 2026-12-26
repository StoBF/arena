extends "res://scenes/debug/CombatReplayScene.gd"
## The offline lifecycle test injects an already checked package. Headless has
## no frame_post_draw fence; all controller/audio/Main shutdown code is real.
func _bootstrap_replay_source() -> void:
	pass
