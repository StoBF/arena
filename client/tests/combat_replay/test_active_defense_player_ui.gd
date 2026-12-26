extends SceneTree

const Loader := preload("res://scripts/combat_replay/CombatReplayLoader.gd")

func _initialize() -> void:
	call_deferred("_run")

func _run() -> void:
	# This legacy fixture asserts English labels; locale parity is gated apart.
	preload("res://scripts/arena/ArenaText.gd").set_locale("en")
	var data: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(OS.get_environment("ARENA_REPLAY_JSON")))
	var manifest: Dictionary = data["initial_state"].duplicate(true)
	manifest["initial_state"] = data["initial_state"]
	manifest["summary"] = {"total_ticks": data["total_ticks"], "winner_team": data["winner_team"]}
	var package: Dictionary = Loader.new().load_replay_package(manifest, data["events"], [])
	assert(package.get("ok", false))
	var scene = load("res://scenes/debug/CombatReplayScene.tscn").instantiate()
	scene.manifest_fixture_path = ""
	root.add_child(scene)
	await process_frame
	scene.inject_replay_package(package)
	var controller = scene._controller
	var seen: Dictionary = {}
	for i in range(data["events"].size()):
		var event: Dictionary = data["events"][i]
		var kind: String = event["event_type"]
		if kind not in ["GUARD_ENTER", "PERFECT_BLOCK", "GUARD_BREAK"] or seen.has(kind):
			continue
		seen[kind] = true
		controller.seek_to_event_index(i)
		var cid: String = event["payload"]["target_id"]
		controller._applier.select_combatant(cid)
		scene._debug_panel.update_state(controller._build_state_snapshot())
		if kind == "GUARD_ENTER":
			assert(scene._health_rows[cid]["state"].text == "Guarding", "GUARD_ENTER seq=%s target=%s actual=%s" % [event.seq,cid,scene._health_rows[cid]["state"].text])
		if kind == "GUARD_BREAK":
			assert(scene._health_rows[cid]["state"].text == "Guard broken")
			assert(scene._battle_log_text.text.contains("guard breaks"))
		if kind == "PERFECT_BLOCK":
			assert(scene._battle_log_text.text.contains("perfectly blocks"))
		var selected: Dictionary = controller._build_state_snapshot().get("selected_combatant")
		var expected_posture := preload("res://scripts/ui/components/StatPresentation.gd").replay_posture_text(selected)
		assert(scene._debug_panel._selected_combatant_text.get_parsed_text().contains(expected_posture), "Selected card: %s; snapshot: %s" % [scene._debug_panel._selected_combatant_text.get_parsed_text(), selected])
		await _capture(kind.to_lower())
	assert(seen.size() == 3)
	controller.seek_to_event_index(0)
	assert(not scene._battle_log_text.text.contains("guard breaks"))
	for actor in controller._applier._combatants_by_id.values():
		assert(not actor.guard_active and actor.posture_current == 100)
	assert(scene.size.x <= root.size.x)
	print("[ActiveDefenseUI] PASS guard/perfect/break labels, stability, battle log and backwards seek")
	scene.queue_free()
	await process_frame
	quit(0)

func _capture(label: String) -> void:
	for i in range(4): await process_frame
	var output: String = OS.get_environment("ARENA_UI_CAPTURE")
	if output != "":
		await RenderingServer.frame_post_draw
		root.get_texture().get_image().save_png(output + "-" + label + ".png")
