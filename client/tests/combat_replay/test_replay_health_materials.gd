extends SceneTree
## Resource-lifetime regression for the real 3D replay actor. The audit mode
## records the original defect before the production fix without hiding it.
var failures: Array[String] = []
func _initialize() -> void:
	_run.call_deferred()
func check(ok: bool, message: String) -> void:
	if not ok:
		failures.append(message)
		push_error(message)
func _run() -> void:
	var visual = load("res://tests/combat_replay/replay_health_material_visual.gd")
	var actor = visual.new()
	root.add_child(actor)
	actor.set_hp(100, 100)
	var allocations: int = actor.material_allocations
	var material: StandardMaterial3D = actor._hp_fill.material_override
	var ids := {}
	var started := Time.get_ticks_usec()
	for tick in range(600):
		actor.set_debug_tick(tick)
		ids[actor._hp_fill.material_override.get_instance_id()] = true
	var elapsed := Time.get_ticks_usec() - started
	var result := {"tick_refreshes":600,"new_materials":actor.material_allocations-allocations,
		"distinct_hp_materials":ids.size(),"elapsed_us":elapsed,
		"audit_only":OS.get_environment("REPLAY_MATERIAL_AUDIT_ONLY") == "1"}
	if not result.audit_only:
		check(result.new_materials == 0 and ids.size() == 1, "tick refreshes must not recreate GPU materials")
		check(actor._hp_fill.material_override == material, "health fill retains its own material")
		actor.set_hp(27, 100)
		check(actor._hp_fill.material_override == material and material.albedo_color == Color(0.92,0.18,0.14,0.95), "low health turns the same material red")
		check(is_equal_approx(actor._hp_fill.scale.x, 0.27), "health width still reflects the actual ratio")
		actor.set_hp(28, 100)
		check(material.albedo_color == Color(0.20,0.90,0.36,0.92), "28 percent restores the same healthy color threshold")
		actor.set_hp(0, 100)
		check(is_equal_approx(actor._hp_fill.scale.x,0.02), "zero health retains the existing minimum width")
		actor.set_hp(100, 100)
		check(material.albedo_color == Color(0.20,0.90,0.36,0.92) and is_equal_approx(actor._hp_fill.scale.x,1.0), "restoring a checkpoint health restores color and width")
		var other = visual.new()
		root.add_child(other)
		other.set_hp(100, 100)
		actor.set_hp(10, 100)
		check(other._hp_fill.material_override != material and other._hp_fill.material_override.albedo_color == Color(0.20,0.90,0.36,0.92), "actors never share mutable health-fill materials")
		other.queue_free()
	result["failures"] = failures
	var output := OS.get_environment("REPLAY_MATERIAL_RESULT")
	if not output.is_empty():
		var file := FileAccess.open(output, FileAccess.WRITE)
		file.store_string(JSON.stringify(result,"  "))
		file.close()
	print("REPLAY_HEALTH_MATERIALS ",JSON.stringify(result))
	actor.queue_free()
	await process_frame
	quit(0 if failures.is_empty() else 1)
