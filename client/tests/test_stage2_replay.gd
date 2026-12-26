extends SceneTree
## No network or database. Read archived envelopes through the production loader,
## rewind from a checkpoint, reopen with a fresh controller and compare state.
const Loader := preload("res://scripts/combat_replay/CombatReplayLoader.gd")
const Raid := preload("res://scripts/raid/RaidClientFlow.gd")
var checks := 0
var failures := []
var files := []
var output := OS.get_environment("ARENA_STAGE2_OUTPUT")


func _initialize() -> void:
	_run.call_deferred()


func _check(ok: bool, message: String) -> void:
	checks += 1
	if not ok:
		failures.append(message)
		push_error("[Stage2History] " + message)


func _run() -> void:
	var paths: Variant = JSON.parse_string(OS.get_environment("ARENA_STAGE2_REPLAYS"))
	if paths is Array:
		for path: String in paths:
			await _verify(path)
	_check(not files.is_empty(), "at least one archive was checked")
	var receipt := FileAccess.open(output.path_join("checks.json"), FileAccess.WRITE)
	receipt.store_string(JSON.stringify({"checks": checks, "failures": failures, "files":files}, "  "))
	receipt.close()
	print("[Stage2History] checks=%d failures=%d" % [checks, failures.size()])
	quit(0 if failures.is_empty() else 1)


func _verify(path: String) -> void:
	var raw: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(path))
	var id := str(raw.manifest.battle_uuid)
	var initial: Dictionary = raw.manifest.initial_state
	var label := path.get_file()
	var raid: bool = initial.get("mode") == "raid" or initial.get("sim_version") == "raid-combat-v2-adapter-1"
	if raw.has("room_id") or raw.has("battle_uuid"):
		_check(raw.get("battle_uuid") == id and raw.get("room_id") != null, label + ": battle envelope identity")
		if raid:
			_check(raw.room_id is String and not raw.room_id.is_empty(), label + ": Raid room identity")
		else:
			_check(int(raw.room_id) == int(initial.room_id) and int(raw.room_id) > 0, label + ": Arena room identity")
	_check(Raid._raid_history_contract(raw.manifest, initial, str(raw.get("room_id", ""))) == raid, label + ": canonical mode and boss, not ordinary PvP")
	if raid and initial.mode != "raid" and initial.get("room_id") == null:
		_check(not Raid._raid_history_contract(raw.manifest, initial), label + ": missing outer UUID")
		_check(not Raid._raid_history_contract(raw.manifest, initial, "not-a-room"), label + ": invalid outer UUID")
		_check(not Raid._raid_history_contract(raw.manifest.merged({"room_id":7}, true), initial, raw.room_id), label + ": mismatched legacy ID")
	var token_order := PackedStringArray()
	for evt: Dictionary in raw.events:
		token_order.append("%d|%d|%s" % [evt.seq, evt.tick, evt.event_type])
	var saved: Dictionary
	for pass_index in 2:
		var started := Time.get_ticks_msec()
		print("[Stage2History] ", label, " pass=", pass_index + 1, " events=", raw.events.size())
		var package: Dictionary = Loader.new().load_replay_package(raw.manifest, raw.events, raw.checkpoints)
		_check(package.get("ok") == true, label + ": package accepted " + str(package.get("error", "")))
		if not package.get("ok",false):
			return
		_check(package.manifest.battle_uuid == id and package.events.size() == raw.events.size() and package.checkpoints.size() == raw.checkpoints.size(), label + ": manifest and event/checkpoint counts")
		var surface := Control.new()
		var actors := Control.new()
		root.add_child(surface)
		surface.add_child(actors)
		var controller: Node = load("res://scripts/combat_replay/CombatReplayController.gd").new()
		root.add_child(controller)
		controller.set_process(false)
		controller.setup(surface, actors)
		controller.set("_profile_replay", true)
		controller.load_replay_package(package)
		controller.seek_to_event_index(package.events.size() - 1)
		var end := _state(controller)
		_check(not end.is_empty(), label + ": terminal combatants")
		if pass_index == 0:
			saved = end
		else:
			_check(saved == end, label + ": same terminal state after reopening")
		controller.seek_to_event_index(0)
		controller.seek_to_event_index(package.events.size() - 1)
		_check(saved == _state(controller), label + ": rewind and seek preserve combatants")
		print("[Stage2History] seek/rewind completed at ms=", Time.get_ticks_msec() - started)
		controller.reset_replay()
		controller._profile_applied_tokens = PackedStringArray()
		controller.set_replay_speed(1.0)
		controller.play()
		var frames := 0
		while controller._is_playing and frames < 48000:
			controller._process(1.0/60.0)
			frames += 1
		_check(not controller._is_playing and controller._profile_applied_tokens == token_order, label + ": complete natural order")
		_check(saved == _state(controller), label + ": natural vs terminal seek")
		if not raw.checkpoints.is_empty() and raw.checkpoints[-1].seq_after == raw.events.size():
			var last: Dictionary = raw.checkpoints[-1]
			var recorded: Array = last.get("combatant_states", last.get("combatant_states_json", []))
			_check(recorded.size() == saved.size(), label + ": complete final checkpoint roster")
			for actor: Dictionary in recorded:
				if actor.has("facing_deg"):
					_check(saved.get(actor.combatant_id, {}).get("facing_deg") == actor.facing_deg,
						label + ": original server facing " + str(actor.combatant_id))
		controller._restore_to_applied_count(package.events.size())
		controller._sync_visual_time()
		var restored := _state(controller)
		for actor: String in saved:
			for key: String in saved[actor]:
				if restored.get(actor, {}).get(key) != saved[actor][key]:
					print("[Stage2History] checkpoint mismatch actor=%s field=%s play=%s restored=%s" % [actor, key, saved[actor][key], restored.get(actor, {}).get(key)])
		_check(saved == restored, label + ": checkpoint parity")
		print("[Stage2History] playback/checkpoint completed at ms=", Time.get_ticks_msec() - started)
		controller.queue_free()
		surface.queue_free()
		await process_frame
		await process_frame
	files.append({"fixture":label, "file_sha256":FileAccess.get_sha256(path), "battle_uuid":id, "mode":initial.mode,
		"events":raw.events.size(), "checkpoints":raw.checkpoints.size(), "actor_count":saved.size(),
		"event_order_sha256":"\n".join(token_order).sha256_text(), "final_sha256":JSON.stringify(saved).sha256_text()})


func _state(controller: Node) -> Dictionary:
	var result := {}
	for snap: Dictionary in controller._applier.get_all_combatant_snapshots():
		var fields := {}
		for key: String in ["hp", "max_hp", "stamina", "position_x_cm", "position_z_cm", "facing_deg", "guard_active",
				"posture_current", "posture_max", "zone_trauma", "injuries", "is_dead", "last_hit_zone"]:
			fields[key] = snap.get(key)
		result[str(snap.combatant_id)] = fields.duplicate(true)
	return result
