extends "res://autoload/UIManager.gd"
## Exercise the production timeout branch with a short test-only budget.
func _ready() -> void:
	pass
func _drain_and_quit(_timeout_ms: int = 35000) -> void:
	await super._drain_and_quit(60)
