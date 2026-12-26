extends SceneTree
## Audit the real 2D/3D actor pair under repeated event-boundary clock updates.
var failures: Array[String] = []

func _initialize() -> void:
	_run.call_deferred()

func check(ok: bool, message: String) -> void:
	if not ok:
		failures.append(message)
		push_error(message)

func _run() -> void:
	var actor = load("res://tests/combat_replay/replay_tick_counting_actor.gd").new()
	var visual = load("res://tests/combat_replay/replay_tick_counting_visual.gd").new()
	root.add_child(actor)
	root.add_child(visual)
	actor.bind_3d_visual(visual)
	actor.configure_from_snapshot({"combatant_id": "tick-probe", "display_name": "Tick probe", "hp": 100, "max_hp": 100, "stamina": 10})
	actor.set_debug_tick(10)
	var initial_2d: int = actor.ui_refreshes
	var initial_3d: int = visual.ui_refreshes
	var started := Time.get_ticks_usec()
	for event_index in range(600):
		actor.set_debug_tick(10)
	var elapsed := Time.get_ticks_usec() - started
	var result := {"same_tick_calls": 600, "2d_refreshes": actor.ui_refreshes - initial_2d,
		"3d_refreshes": visual.ui_refreshes - initial_3d, "elapsed_us": elapsed,
		"audit_only": OS.get_environment("REPLAY_TICK_AUDIT_ONLY") == "1"}
	if not result.audit_only:
		check(result["2d_refreshes"] == 0 and result["3d_refreshes"] == 0, "same tick must not repeat unchanged actor UI work")
		actor.set_hp(37)
		actor.stamina = 6
		actor.set_current_target_id("target-b")
		actor.set_current_action("hit target-b")
		actor.set_debug_tick(10)
		check(actor._hp_bar.value == 37 and visual.hp == 37 and visual._label.text.contains("37/100"), "health updates inside the same tick remain visible")
		check(actor._detail_label.text.contains("sta:6") and visual.stamina == 6 and visual.current_target_id == "target-b", "same-tick stamina and target setters remain immediate")
		check(actor._detail_label.text.contains("hit target-b") and visual.current_action == "hit target-b", "same-tick action remains immediate")
		actor._cooldowns_until_tick["probe"] = 11
		actor.set_debug_tick(9)
		check(actor._detail_label.text.contains("cd:1") and visual._debug_current_tick == 9, "reverse seek updates the clock and cooldown display")
		actor.set_debug_tick(11)
		check(not actor._detail_label.text.contains("cd:1") and visual._debug_current_tick == 11, "next tick expires cooldown and synchronizes 3D clock")
		actor.set_ui_batching(true)
		actor.set_hp(24)
		actor.set_current_action("new action inside frame")
		actor.set_debug_tick(12)
		check(actor.hp == 24 and visual.hp == 24 and visual.current_action == "new action inside frame" and visual._debug_current_tick == 12, "batch keeps logical state and clock immediate")
		check(actor._hp_bar.value == 37 and visual._label.text.contains("37/100"), "intermediate invisible frame UI is deferred")
		actor.set_ui_batching(false)
		check(actor._hp_bar.value == 24 and visual._label.text.contains("24/100") and actor._detail_label.text.contains("new action inside frame"), "frame flush publishes final labels and HP together")
		actor.set_hp(53)
		check(actor._hp_bar.value == 53 and visual._label.text.contains("53/100"), "manual operations outside batching remain immediate")
	result["failures"] = failures
	var output := OS.get_environment("REPLAY_TICK_RESULT")
	if not output.is_empty():
		var file := FileAccess.open(output, FileAccess.WRITE)
		file.store_string(JSON.stringify(result, "  "))
		file.close()
	print("REPLAY_TICK_REFRESH ", JSON.stringify(result))
	actor.queue_free()
	visual.queue_free()
	await process_frame
	quit(0 if failures.is_empty() else 1)
