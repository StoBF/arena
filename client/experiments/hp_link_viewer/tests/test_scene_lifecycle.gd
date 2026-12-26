extends SceneTree
## Real scene graph checks in the standalone project; no rendering assertion.

var _passed := 0
var _failed := 0


func _initialize() -> void:
	call_deferred("_run")


func _run() -> void:
	var scene: PackedScene = load("res://main.tscn")
	var viewer := scene.instantiate()
	root.add_child(viewer)
	await process_frame
	viewer.call("load_case", "standard_20_60_5")
	viewer.call("set_playing", false)
	viewer.call("seek_tick", 0.0)
	await process_frame
	var initial_count := _nodes(viewer)
	viewer.call("seek_tick", 25.0)
	await process_frame
	var active: Dictionary = viewer.call("get_visual_snapshot")
	var active_count := _nodes(viewer)
	_check(active_count > initial_count, "source/link/pulse nodes materialize after activation")
	for cycle in range(8):
		viewer.call("restart_viewer")
		viewer.call("set_playing", false)
		viewer.call("seek_tick", 80.0)
		await process_frame
		_check(_nodes(viewer) == initial_count, "termination removes transient nodes cycle %d" % cycle)
		viewer.call("seek_tick", 0.0)
		await process_frame
		_check(_nodes(viewer) == initial_count, "before activation has no effect nodes cycle %d" % cycle)
		viewer.call("seek_tick", 25.0)
		await process_frame
		_check(viewer.call("get_visual_snapshot") == active, "repeated seek gives identical scene snapshot cycle %d" % cycle)
		_check(_nodes(viewer) == active_count, "restart does not duplicate effect nodes cycle %d" % cycle)
	viewer.call("set_speed", 2.0)
	viewer.call("set_playing", true)
	await process_frame
	viewer.call("set_playing", false)
	var paused: Dictionary = viewer.call("get_visual_snapshot")
	await process_frame
	await process_frame
	_check(viewer.call("get_visual_snapshot") == paused, "pause freezes actual scene presentation")
	viewer.call("load_case", "simultaneous_mutual")
	viewer.call("seek_tick", 25.0)
	var mutual: Dictionary = viewer.call("get_visual_snapshot")
	_check(mutual.source_count == 2 and mutual.link_count == 2 and mutual.pulse_count == 2,
		"mutual independent identities create two sets of effects")
	viewer.call("load_case", "successive_links")
	viewer.call("seek_tick", 45.0)
	var successor: Dictionary = viewer.call("get_visual_snapshot")
	_check(successor.link_ids == ["link:acb"] and successor.pulse_count == 1,
		"successor replaces only the cancelled link")
	_check(successor.resources.b0.hp == 72 and successor.resources.c0.stamina == 45,
		"successor displays B restoration and C payment from snapshots")
	for item in [["controller_missing", "b0"], ["recipient_missing", "c0"], ["source_missing", "a0"]]:
		viewer.call("load_case", item[0])
		viewer.call("seek_tick", 45.0)
		var absent: Dictionary = viewer.call("get_visual_snapshot")
		_check(absent.link_count == 0 and not absent.resources[item[1]].present,
			"disappearance removes redirect and actor: " + item[0])
	viewer.call("load_case", "full_recipient")
	viewer.call("seek_tick", 25.0)
	var full: Dictionary = viewer.call("get_visual_snapshot")
	_check(full.resources.c0.hp == 100 and full.resources.b0.hp == 100 and full.resources.b0.stamina == 45,
		"full recipient remains full and controller receives no fake healing")
	var rejected: Dictionary = viewer.call("load_case", "unknown-case")
	var empty: Dictionary = viewer.call("get_visual_snapshot")
	_check(not rejected.ok and empty.actor_ids.is_empty() and empty.source_count == 0
		and empty.link_count == 0 and empty.pulse_count == 0 and empty.response_count == 0,
		"rejected load clears the previous visual state")
	viewer.queue_free()
	await process_frame
	print("HP_LINK_SCENE_TESTS " + JSON.stringify({"passed": _passed, "failed": _failed}))
	quit(1 if _failed else 0)


func _nodes(node: Node) -> int:
	var count := 1
	for child in node.get_children():
		count += _nodes(child)
	return count


func _check(condition: bool, label: String) -> void:
	if condition:
		_passed += 1
		print("PASS " + label)
	else:
		_failed += 1
		push_error("FAIL " + label)
