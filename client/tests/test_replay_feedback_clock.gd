extends SceneTree
## Production feedback nodes, controlled replay clock; no server or account.
var failures: Array[String] = []
var checks := 0

func _initialize() -> void:
	_run.call_deferred()

func check(value: bool, label: String) -> void:
	checks += 1
	if not value:
		failures.append(label)
		push_error(label)

func _run() -> void:
	# --script loads before autoload registration; load production visuals only
	# after autoloads are ready, as the normal game scene does.
	var visual: Node3D = load("res://scripts/combat_replay/ReplayCombatant3D.gd").new()
	var holder := Node3D.new()
	visual.add_child(holder)
	visual.set("_model_holder", holder)
	var marker: MeshInstance3D = visual.call("_sphere_mesh", "FeedbackProbe", 0.9, Color.RED)
	visual.add_child(marker)
	visual.set("_flash_marker", marker)
	root.add_child(visual)
	var combatant: Control = load("res://scripts/combat_replay/ReplayCombatant.gd").new()
	root.add_child(combatant)
	await process_frame
	var before := get_processed_tweens().size()
	var materials := {}
	var started := Time.get_ticks_usec()
	for i in range(50):
		visual.call("flash_damage")
		combatant.call("flash_damage")
		materials[marker.material_override.get_instance_id()] = true
	var elapsed := Time.get_ticks_usec() - started
	var created := get_processed_tweens().size() - before
	check(created == 0, "repeated hit feedback creates zero wall-clock Tweens")
	check(materials.size() == 1, "hit feedback reuses one material")
	visual.call("set_replay_time", 50.0)
	combatant.call("set_3d_replay_time", 50.0)
	var pause_start := Time.get_ticks_msec()
	while Time.get_ticks_msec() - pause_start < 350:
		await process_frame
	check(marker.visible, "3D contact holds while replay clock is paused")
	check(float(combatant.get("_flash_alpha")) > 0.0, "2D contact holds while replay clock is paused")
	visual.call("set_replay_time", 1000.0)
	combatant.call("set_3d_replay_time", 1000.0)
	check(not marker.visible, "3D contact expires when replay advances")
	check(is_zero_approx(float(combatant.get("_flash_alpha"))), "2D contact expires when replay advances")
	var result := {"checks":checks,"failures":failures,"wall_tweens_created":created,
		"distinct_materials":materials.size(),"fifty_hits_us":elapsed,
		"scope":"Production 2D/3D feedback; controlled replay clock, no network"}
	var path := OS.get_environment("ARENA_FEEDBACK_EVIDENCE")
	if not path.is_empty():
		var file := FileAccess.open(path, FileAccess.WRITE)
		file.store_string(JSON.stringify(result,"  "))
		file.close()
	print("REPLAY_FEEDBACK_CLOCK ",JSON.stringify(result))
	combatant.queue_free()
	visual.queue_free()
	await process_frame
	quit(0 if failures.is_empty() else 1)
