extends SceneTree

const Status := preload("res://scripts/combat_replay/BattleExecutionStatus.gd")
var assertions := 0
var failures := 0


func _initialize() -> void:
	call_deferred("_run")


func _check(condition: bool, label: String) -> void:
	assertions += 1
	if not condition:
		failures += 1
		push_error("Execution lifecycle: " + label)


func _status(state := "QUEUED", version := 1) -> Dictionary:
	var terminal := state in ["COMPLETED", "TECHNICAL_CANCELLED"]
	return {"contract": "execution_status_v1", "job_id": "job-a", "battle_uuid": "battle-a", "room_id": 7,
		"state": state, "status_version": version, "terminal": terminal, "replay_available": terminal,
		"result_available": terminal, "error_code": "WORKER_LOST" if state == "TECHNICAL_CANCELLED" else null,
		"winner_team": "a" if state == "COMPLETED" else null}


func _run() -> void:
	# English assertions below are locale-specific; production labels are
	# separately checked in en/uk/pl by the Arena UI suite.
	var text := load("res://scripts/arena/ArenaText.gd")
	text.set_locale("en")
	var reader := Status.new()
	var queued := _status()
	_check(reader.accept(JSON.parse_string(JSON.stringify(queued)), 7).get("applied", false), "JSON float IDs accepted")
	queued.state = "RUNNING"
	_check(reader.snapshot().state == "QUEUED", "caller data detached")
	var detached := reader.snapshot()
	detached.state = "RUNNING"
	_check(reader.snapshot().state == "QUEUED", "returned data detached")
	_check(reader.accept(_status(), 7).get("reason") == "duplicate_execution_status", "duplicate idempotent")
	_check(not reader.accept(_status("RUNNING"), 7).ok, "same revision conflict rejected")
	_check(reader.accept(_status("RUNNING", 3), 7).applied, "new revision applied")
	_check(reader.accept(_status("LEASED", 2), 7).reason == "late_execution_status", "late revision ignored")
	_check(reader.snapshot().state == "RUNNING", "late status does not regress")
	for field in ["job_id", "battle_uuid", "room_id"]:
		var foreign := _status("RUNNING", 4)
		foreign[field] = 8 if field == "room_id" else "foreign"
		_check(not reader.accept(foreign, 7).ok, "foreign " + field + " rejected")
	for patch in [{"contract": "execution_status_v2"}, {"state": "UNKNOWN"}, {"status_version": true},
		{"status_version": 1.5}, {"status_version": 0}, {"status_version": INF}, {"room_id": "7"},
		{"terminal": "false"}, {"terminal": true}, {"result_available": true}, {"replay_available": true},
		{"winner_team": "a"}, {"private_graph": {}}]:
		var invalid := _status()
		invalid.merge(patch, true)
		_check(not Status.validate(invalid, 7).ok, "invalid public envelope " + str(patch))
	var missing := _status()
	missing.erase("error_code")
	_check(not Status.validate(missing, 7).ok, "missing field rejected")
	_check(not Status.validate([], 7).ok, "nonobject rejected")
	var cancelled := _status("TECHNICAL_CANCELLED", 4)
	cancelled.replay_available = false
	_check(reader.accept(cancelled, 7).applied, "infrastructure result without replay accepted")
	_check(reader.technical_cancelled(), "technical cancellation distinct")
	_check(reader.accept(cancelled, 7).reason == "duplicate_execution_status", "terminal duplicate idempotent")
	_check(not reader.accept(_status("RUNNING", 5), 7).ok, "terminal cannot reopen")
	_check(not reader.accept(_status("COMPLETED", 5), 7).ok, "terminal cannot change outcome")
	for patch in [{"winner_team": "draw"}, {"error_code": null}, {"result_available": false}]:
		var invalid := cancelled.duplicate()
		invalid.merge(patch, true)
		_check(not Status.validate(invalid, 7).ok, "invalid cancellation rejected " + str(patch))
	var draw := _status("COMPLETED")
	draw.winner_team = "draw"
	_check(Status.validate(draw, 7).ok, "normal committed draw accepted")
	reader.reset()
	_check(not reader.has_status(), "reset releases previous job identity")
	_check(reader.accept(_status("RECOVERY_BLOCKED"), 7).ok, "blocked recovery stays nonterminal")
	_check(not reader.snapshot().terminal and not reader.snapshot().result_available, "blocked recovery has no result")

	# Runtime loading lets Godot register project autoload identifiers first.
	var arena: Variant = load("res://tests/battle_execution_arena_probe.gd").new()
	arena._selected_room_id = 7
	arena._match_status = Label.new()
	arena._progress_bar = ProgressBar.new()
	arena._result_title = Label.new()
	arena._result_details = Label.new()
	arena._room_status_label = Label.new()
	arena._room_status_detail_label = Label.new()
	arena._ready_btn = Button.new()
	arena._mode = "five_v_five"
	arena._current_room = {"id": 7, "status": "planning"}
	arena._handle_room_ws_event({"event": "battle_execution_admission_blocked", "room_id": 7, "execution_admission_error": "EXECUTION_SNAPSHOT_REJECTED"})
	_check(arena._room_status_label.text == text.text("arena_ready_rejected"), "admission quarantine gives friendly explanation")
	_check(arena._ready_btn.text == text.text("arena_retry_ready") and not arena._ready_btn.disabled, "explicit retry remains available")
	_check(not arena._execution_status.has_status() and arena._current_room.status == "planning", "admission failure creates no battle outcome")
	arena._current_room.erase("execution_admission_error")
	arena._handle_room_ws_event({"event": "battle_execution_admission_blocked", "room_id": 9, "execution_admission_error": "EXECUTION_SNAPSHOT_REJECTED"})
	_check(not arena._current_room.has("execution_admission_error"), "foreign admission error ignored")
	var http := HTTPRequest.new()
	var network := get_root().get_node("NetworkManager")
	var transport: Dictionary = network._parse_response([HTTPRequest.RESULT_SUCCESS, 200,
		PackedStringArray(), JSON.stringify(_status()).to_utf8_buffer()], 17, "GET", "/battle/room/7/execution",
		"http://127.0.0.1/battle/room/7/execution", http)
	_check(transport.size() == _status().size() + 6, "actual NetworkManager adds six transport fields")
	_check(arena._apply_execution_http_response(transport), "actual Arena accepts NetworkManager raw status response")
	_check(transport.has("_url") and transport.has("ok"), "HTTP adapter does not mutate response")
	var unexpected := transport.duplicate(true)
	unexpected["private_graph"] = {}
	_check(not arena._apply_execution_http_response(unexpected), "HTTP adapter preserves strict unknown application fields")
	unexpected = transport.duplicate(true)
	unexpected["ok"] = false
	_check(not arena._apply_execution_http_response(unexpected), "HTTP error cannot admit status")
	http.free()
	_check(arena._current_state == arena.ArenaState.ROOM_VIEW, "queue retains committed preparation board")
	_check(arena._room_status_label.text.contains("queued"), "friendly queue message")
	_check(not arena._progress_bar.indeterminate, "queue has no combat progress presentation")
	arena._apply_execution_status(_status("RUNNING", 2), "ws")
	arena._on_match_check_timer()
	_check(arena.reconnect_requests == 1 and arena.poll_requests == 1, "running view reconnects and polls status")
	_check(arena._apply_execution_status(_status("RETRY_PENDING", 3), "ws"), "retry status accepted")
	_check(arena._room_status_label.text.contains("Reconnecting"), "friendly retry message")
	_arena_apply_terminal(arena)
	arena._result_title.free()
	arena._result_details.free()
	arena._match_status.free()
	arena._progress_bar.free()
	arena._room_status_label.free()
	arena._room_status_detail_label.free()
	arena._ready_btn.free()
	arena.free()
	print("[BattleExecutionStatusTest] assertions=%d failures=%d" % [assertions, failures])
	quit(0 if failures == 0 else 1)


func _arena_apply_terminal(arena: Variant) -> void:
	_check(arena._apply_execution_status(_status("TECHNICAL_CANCELLED", 4), "ws"), "actual Arena accepts cancellation")
	_check(arena.fetch_requests == 1, "terminal asks server for committed result")
	arena._show_result_screen({"room_id": 7, "winner_team": null, "viewer_outcome": "draw", "rewards": {"xp": 999}})
	_check(arena._result_title.text == "BATTLE INTERRUPTED", "technical null winner is not shown as draw")
	_check(not arena._result_details.text.contains("999") and not arena._result_details.text.contains("draw"), "technical result suppresses combat reward and draw summary")
	_check(arena._result_details.text.contains("verified part"), "recovery replay described as partial")
	arena._result_summary = Label.new()
	arena._render_result_details({}, [])
	_check(arena._result_summary.text.contains("could not finish"), "ordinary cancellation keeps its explanation")
	var updated := _status("TECHNICAL_CANCELLED", 5)
	updated.error_code = "EXECUTION_SOURCE_MISMATCH"
	var cancelled_status: Variant = arena._execution_status
	arena._execution_status = Status.new()
	_check(arena._execution_status.accept(updated, 7).applied, "cancellation after a server update accepted")
	arena._render_result_details({}, [])
	_check(arena._result_summary.text.contains("server was updated") and arena._result_summary.text.contains("bets were returned"), "server update is explained to the player")
	arena._result_summary.free()
	arena._result_summary = null
	arena._execution_status = cancelled_status
	arena._render_result_details({}, ["invented final HP"])
	_check(not arena._result_details.text.contains("final HP"), "partial checkpoint cannot become final-state summary")
	arena._handle_room_cancelled("late_legacy")
	_check(arena._selected_room_id == 7 and arena.poll_requests == 2, "legacy cancelled notification does not discard job result")
	arena._apply_room_snapshot({"id": 7, "status": "planning", "execution": _status("QUEUED", 1)}, "late_http")
	_check(arena._execution_status.snapshot().state == "TECHNICAL_CANCELLED", "late room snapshot cannot regress terminal status")
	arena._apply_room_snapshot({"id": 9, "status": "planning"}, "foreign_late_http")
	_check(arena._selected_room_id == 7, "late previous-room snapshot rejected")
	arena._reset_room_completion_guards()
	_check(not arena._execution_status.has_status(), "room reset clears lifecycle")
	_check(not arena._progress_bar.indeterminate, "room reset restores legacy progress")
