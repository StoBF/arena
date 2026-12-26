extends SceneTree
func _initialize() -> void:
	call_deferred("run")
func run() -> void:
	load("res://scripts/arena/ArenaText.gd").locale="en"
	var Status = load("res://scripts/combat_replay/BattleExecutionStatus.gd")
	var status = Status.new()
	var raw := {"contract":"execution_status_v1","job_id":"job","battle_uuid":"battle","room_id":7,"state":"QUEUED","status_version":1,"terminal":false,"replay_available":false,"result_available":false,"error_code":null,"winner_team":null,
		"arena_key":"signal_ring_v1","queue_age_seconds":1.5,"wait_seconds":1.5,"attempt_count":0,"retry_count":0,"queued_at":"2026-11-22T10:00:00Z","eligible_at":"2026-11-22T10:00:20Z","queue_position":null,"waiting_reason":"pre_match_window"}
	assert(status.accept(raw,7).ok)
	raw.queue_age_seconds = 3.5
	assert(status.accept(raw,7).ok)
	assert(status.snapshot().queue_age_seconds == 3.5)
	var board = load("res://scripts/arena/PreparationBoard.gd").new()
	root.add_child(board)
	var hero := {"id":10,"owner_id":7,"name":"A very long hero name / Олександр / Maksymilian","stats":{"health":100}}
	var room := {"team_a_ids":[7],"team_b_ids":[8],"team_a_hero_ids":[10],"team_b_hero_ids":[],"team_a_heroes":[hero],"ready_a":[],"ready_b":[],"status":"planning"}
	board.render(room,[hero],9,"five_v_five")
	assert(board.find_child("DeploymentA",true,false).get_child_count()==5)
	assert(board.find_child("DeploymentB",true,false).get_child_count()==5)
	assert(not board._can_edit("a"))
	var selections: Array = []
	board.hero_selected.connect(func(id: int) -> void: selections.append(id))
	board.render(room,[hero],7,"five_v_five")
	assert(board._can_edit("a"))
	board.find_child("DeploymentA",true,false).get_child(0).pressed.emit()
	assert(selections==[10] and room.team_a_hero_ids==[10])
	room.pending=true
	board.render(room,[hero],7,"five_v_five")
	board.find_child("DeploymentA",true,false).get_child(0).pressed.emit()
	assert(selections==[10] and not board._can_edit("a"))
	room.pending=false
	room.sync_unconfirmed=true
	board.render(room,[hero],7,"five_v_five")
	assert(not board._can_edit("a") and board._state.text.contains("RECONNECTING"))
	room.sync_unconfirmed=false
	room.execution = raw
	room.status = "simulating"
	board.render(room,[hero],7,"five_v_five")
	assert(not board._can_edit("a"))
	var identity: int = board.find_child("DeploymentA",true,false).get_child(0).get_instance_id()
	raw.queue_age_seconds=8.5
	board.render(room,[hero],7,"five_v_five")
	assert(board.find_child("DeploymentA",true,false).get_child(0).get_instance_id()==identity)
	for locale in ["en","uk","pl"]:
		load("res://scripts/arena/ArenaText.gd").locale=locale
		board.render(room,[hero],7,"five_v_five")
		assert(not board._state.text.is_empty())
	board.queue_free()
	await process_frame
	print("[ClosedUpgradeBoard] telemetry, stable slots, spectator/frozen guards, en/uk/pl PASS")
	quit(0)
