extends SceneTree
## Production Loader/Controller; full natural _process consumption vs checkpoint
## seek and persisted server terminal state. Headless throughput is not FPS.
const Loader := preload("res://scripts/combat_replay/CombatReplayLoader.gd")
var failures: Array[String] = []
var checks := 0
var results: Array[Dictionary] = []
const STATE_FIELDS := ["combatant_id","hp","max_hp","stamina","position_x_cm","position_z_cm","facing_deg",
	"guard_active","posture_current","posture_max","zone_trauma","injuries","is_dead","last_hit_zone"]

func _initialize() -> void:
	_run.call_deferred()

func check(ok: bool, label: String) -> void:
	checks += 1
	if not ok:
		failures.append(label)
		push_error(label)

func stamp(controller: Node) -> Dictionary:
	var result := {}
	for actor: Dictionary in controller.get("_applier").get_all_combatant_snapshots():
		var selected := {}
		for field in STATE_FIELDS:
			selected[field] = actor.get(field)
		result[str(actor.combatant_id)] = selected
	return result

func _run() -> void:
	var directory := OS.get_environment("ARENA_SAVED_REPLAY_DIR")
	if directory.is_empty():
		push_error("ARENA_SAVED_REPLAY_DIR required")
		quit(2)
		return
	test_fractional_regeneration(directory)
	for name in ["duel","five","raid"]:
		await run_package(directory,name)
	var output := {"checks":checks,"failures":failures,"cases":results,
		"method":"Production Loader+Controller, _process at 1x with 1/60 simulated delta, no graphical FPS assertion"}
	print("SAVED_REPLAY_STATE_PARITY ",JSON.stringify(output))
	var file := FileAccess.open(directory.path_join("saved-replay-state-parity.json"),FileAccess.WRITE)
	file.store_string(JSON.stringify(output,"  "))
	file.close()
	await process_frame
	await process_frame
	quit(0 if failures.is_empty() else 1)

func test_fractional_regeneration(directory: String) -> void:
	var raw: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(directory.path_join("five-replay.json")))
	var surface := Control.new()
	var container := Control.new()
	root.add_child(surface)
	surface.add_child(container)
	var applier: RefCounted = load("res://scripts/combat_replay/CombatEventApplier.gd").new()
	applier.configure(surface,container)
	applier.reset_replay(raw.manifest.initial_state,{})
	var actor: Control = applier.get("_combatants_by_id")["a1"]
	actor.set("stamina",0)
	for pair in [[3412,1],[3418,2]]:
		var row: Dictionary = raw.events[int(pair[0])]
		check(row.event_type == "STAMINA_RESTORED" and row.actor_combatant_id == "a1", "fractional fixture identity seq%d" % pair[0])
		applier.apply_event(row)
		check(actor.get("stamina") == int(pair[1]),"fractional after projected once seq%d" % pair[0])
		check((actor.get("_detail_label") as Label).text.contains("sta:%d" % pair[1]),"fractional HUD floor seq%d" % pair[0])
	applier.apply_event({"event_type":"STAMINA_RESTORED","actor_combatant_id":"a1","payload":{"remaining_stamina":7.9,"after":2.3,"amount":2.0}})
	check(actor.get("stamina") == 7,"remaining_stamina retains precedence over after")
	applier.apply_event({"event_type":"STAMINA_RESTORED","actor_combatant_id":"a1","payload":{"amount":2.0}})
	check(actor.get("stamina") == 9,"legacy delta-only restoration remains supported")
	surface.free()

func run_package(directory: String, name: String) -> void:
	var path := directory.path_join(name+"-replay.json")
	var raw: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(path))
	var package := Loader.new().load_replay_package(raw.manifest,raw.events,raw.checkpoints)
	check(bool(package.get("ok",false)),name+" accepted by production Loader")
	if not bool(package.get("ok",false)):
		return
	check(package.events.size() == raw.events.size(),name+" input event count preserved")
	var expected_tokens := PackedStringArray()
	for index in range(raw.events.size()):
		var source: Dictionary = raw.events[index]
		var normalized: Dictionary = package.events[index]
		check(source.seq == normalized.seq and source.tick == normalized.tick and source.event_type == normalized.event_type and source.payload == normalized.payload,
			name+" authoritative event payload/order #"+str(index))
		expected_tokens.append("%d|%d|%s" % [int(source.seq),int(source.tick),source.event_type])
	var surface := Control.new()
	var container := Control.new()
	root.add_child(surface)
	surface.add_child(container)
	var controller: Node = load("res://scripts/combat_replay/CombatReplayController.gd").new()
	root.add_child(controller)
	controller.set_process(false)
	controller.setup(surface,container)
	controller.set("_profile_replay",true)
	controller.load_replay_package(package)
	controller.seek_to_event_index(package.events.size()-1)
	var sought := stamp(controller)
	controller.reset_replay()
	controller.set("_profile_applied_tokens",PackedStringArray())
	controller.set_replay_speed(1.0)
	controller.play()
	var frames := 0
	var start := Time.get_ticks_usec()
	while bool(controller.get("_is_playing")) and frames < 12000:
		controller._process(1.0/60.0)
		frames += 1
	var elapsed := Time.get_ticks_usec()-start
	var played := stamp(controller)
	check(not bool(controller.get("_is_playing")),name+" natural playback completes")
	check(int(controller.get("_applied_event_count")) == raw.events.size(),name+" natural event count exact")
	var applied: PackedStringArray = controller.get("_profile_applied_tokens")
	check(applied == expected_tokens,name+" natural applied seq/tick/type order exact")
	var differences: Array[Dictionary] = []
	for id: String in played:
		for field in STATE_FIELDS:
			if played[id][field] != sought.get(id,{}).get(field):
				differences.append({"combatant_id":id,"field":field,"natural":played[id][field],"seek":sought.get(id,{}).get(field)})
	check(differences.is_empty(),name+" natural/seek terminal combatants match: "+JSON.stringify(differences))
	# Exercise the production controller's checkpoint restoration directly as a
	# unit test. The ordinary forward seek above intentionally applies events.
	controller.pause()
	controller._restore_to_applied_count(package.events.size())
	controller._sync_visual_time()
	var checkpoint_restored := stamp(controller)
	var checkpoint_differences: Array[Dictionary] = []
	for id: String in played:
		for field in STATE_FIELDS:
			if played[id][field] != checkpoint_restored.get(id,{}).get(field):
				checkpoint_differences.append({"combatant_id":id,"field":field,"natural":played[id][field],"checkpoint":checkpoint_restored.get(id,{}).get(field)})
	check(checkpoint_differences.is_empty(),name+" natural/checkpoint terminal combatants match: "+JSON.stringify(checkpoint_differences))
	var server_differences: Array[Dictionary] = []
	var terminal: Dictionary = raw.checkpoints[-1]
	for expected: Dictionary in terminal.combatant_states:
		var id := str(expected.combatant_id)
		check(played.has(id),name+" server combatant retained "+id)
		if not played.has(id):
			continue
		for field in ["hp","stamina","position_x_cm","position_z_cm","facing_deg","guard_active","posture_current","posture_max","zone_trauma","injuries","last_hit_zone"]:
			if expected.has(field) and played[id].get(field) != expected[field]:
				server_differences.append({"combatant_id":id,"field":field,"natural":played[id].get(field),"server":expected[field]})
		check(played[id].is_dead == (str(expected.get("state","")) == "dead" or int(expected.hp) <= 0),name+" server death state "+id)
	check(server_differences.is_empty(),name+" matches persisted server terminal state: "+JSON.stringify(server_differences))
	var audio: Node = controller.get("_combat_audio")
	results.append({"name":name,"input":path,"events":raw.events.size(),"applied":controller.get("_applied_event_count"),
		"ticks":controller.get("_current_tick"),"simulated_frames":frames,"headless_cpu_us":elapsed,
		"event_token_sha256":("\n".join(applied)).sha256_text(),"natural_final_combatants":played,"seek_final_combatants":sought,
		"natural_seek_differences":differences,"checkpoint_differences":checkpoint_differences,
		"checkpoint_final_combatants":checkpoint_restored,"server_differences":server_differences,"audio":audio.get_diagnostics()})
	controller.free()
	surface.free()
	await process_frame
