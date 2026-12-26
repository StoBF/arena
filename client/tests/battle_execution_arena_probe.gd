extends "res://scenes/arena/ArenaScene.gd"
## Network-free probe of the actual Arena handlers; HTTP tests run separately.
var fetch_requests := 0
var reconnect_requests := 0
var poll_requests := 0

func _fetch_room_result(_trigger: String) -> void:
	fetch_requests += 1

func _connect_room_ws(_room_id: int) -> void:
	reconnect_requests += 1

func _refresh_execution_status() -> void:
	poll_requests += 1

func _set_state(state: ArenaState) -> void:
	_current_state = state

func _ensure_result_return_button() -> void:
	pass

func _refresh_replay_button_availability(_room_id: int) -> void:
	pass
