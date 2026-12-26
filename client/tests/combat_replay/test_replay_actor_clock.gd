extends SceneTree
var failures: Array[String] = []
var checks := 0
func _initialize() -> void:
	_run.call_deferred()
func check(ok: bool, message: String) -> void:
	checks += 1
	if not ok:
		failures.append(message)
		push_error(message)
func _run() -> void:
	var actor = load("res://tests/combat_replay/replay_tick_counting_visual.gd").new()
	root.add_child(actor)
	actor.set_replay_time(200.0)
	var before: int = actor.transform_refreshes
	var started := Time.get_ticks_usec()
	for event_index in range(600):
		actor.set_replay_time(200.0)
	var result := {"same_clock_calls":600,"transform_refreshes":actor.transform_refreshes-before,
		"elapsed_us":Time.get_ticks_usec()-started,"audit_only":OS.get_environment("REPLAY_CLOCK_AUDIT_ONLY")=="1"}
	if not result.audit_only:
		check(result.transform_refreshes == 0, "unchanged actor and clock skip redundant visual work")
		actor.play_timed_action("basic_jab", {"event_time_ms":200.0,"duration_ms":250.0})
		before = actor.transform_refreshes
		actor.set_replay_time(200.0)
		check(actor.transform_refreshes == before+1 and actor._current_logical_action == "basic_jab", "same-clock new action refreshes")
		actor.move_to_world_position(Vector2(100,0),200.0,100.0)
		actor.set_replay_time(250.0)
		check(is_equal_approx(actor._display_position_cm.x,50.0) and actor._last_replay_time_ms == 250.0, "new clock advances movement and logical lock clock")
		before = actor.transform_refreshes
		actor.set_current_control_state("stun")
		actor.set_replay_time(250.0)
		check(actor.transform_refreshes == before+1 and actor.current_control_state == "stun", "same-clock control refreshes")
		before = actor.transform_refreshes
		actor.set_guard_active(true)
		actor.set_replay_time(250.0)
		check(actor.transform_refreshes == before+1 and actor.guard_active, "same-clock guard refreshes")
		before = actor.transform_refreshes
		actor.set_knockdown_phase("downed")
		actor.set_replay_time(250.0)
		check(actor.transform_refreshes == before+1 and actor.knockdown_phase == "downed", "same-clock knockdown refreshes")
		before = actor.transform_refreshes
		actor.set_locomotion_forced(true)
		actor.set_replay_time(250.0)
		check(actor.transform_refreshes == before+1 and actor._forced_locomotion, "same-clock forced movement refreshes")
		actor.restore_terminal_airborne({"height_cm":100,"terminal_tick":2},100.0)
		before = actor.transform_refreshes
		actor.set_replay_time(250.0)
		check(actor.transform_refreshes == before+1 and is_equal_approx(actor._traversal_elevation_m,1.0), "same-clock airborne restore refreshes")
		actor.apply_runtime_state({"hp":1,"max_hp":1,"state":"ready","position_x_cm":30,"position_z_cm":40})
		actor.set_replay_time(100.0)
		check(actor._last_replay_time_ms==100.0 and actor.position_cm==Vector2(30,40), "checkpoint/reverse seek adopts restored clock and position")
	result["checks"] = checks
	result["failures"] = failures
	var file := FileAccess.open(OS.get_environment("REPLAY_CLOCK_RESULT"),FileAccess.WRITE)
	file.store_string(JSON.stringify(result,"  "))
	file.close()
	print("REPLAY_ACTOR_CLOCK ",JSON.stringify(result))
	actor.queue_free()
	await process_frame
	quit(0 if failures.is_empty() else 1)
