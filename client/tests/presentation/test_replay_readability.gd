extends SceneTree

const FocusScript := preload("res://scripts/combat_replay/ReplayPresentationFocus.gd")
const LabelLayoutScript := preload("res://scripts/combat_replay/ReplayPresentationLabelLayout.gd")


func _init() -> void:
	var focus := FocusScript.new()
	var snapshots: Array = [
		{"combatant_id": "a1", "team_id": "a", "position_x_cm": 200, "position_z_cm": 200, "is_dead": false, "state": "ready", "current_action": "ready"},
		{"combatant_id": "b1", "team_id": "b", "position_x_cm": 800, "position_z_cm": 200, "is_dead": false, "state": "ready", "current_action": "ready"},
	]
	var initial: Dictionary = focus.select_focus(snapshots, 0)
	_assert(initial.get("mode") == "TACTICAL_OVERVIEW", "initial mode is tactical overview")
	_assert((initial.get("focus_ids", []) as Array).size() == 2, "initial 1v1 retains both combatants")
	focus.record_event({"event_type": "ATTACK_START", "tick": 10, "actor_combatant_id": "a1", "target_combatant_id": "b1"})
	var action_focus: Dictionary = focus.select_focus(snapshots, 10)
	_assert(action_focus.get("mode") == "ACTION_FOCUS", "recent attack enters action focus")
	_assert((action_focus.get("focus_ids", []) as Array) == ["a1", "b1"], "action focus is actor then target")
	snapshots[1]["is_dead"] = true
	snapshots[1]["state"] = "dead"
	var survivor: Dictionary = focus.select_focus(snapshots, 20)
	_assert(survivor.get("mode") == "LAST_SURVIVOR", "last survivor mode")
	_assert((survivor.get("focus_ids", []) as Array) == ["a1"], "last survivor focus")

	var labels := LabelLayoutScript.new()
	var layout: Dictionary = labels.layout([
		{"id": "a1", "anchor": Vector2(450, 300), "size": Vector2(150, 34), "priority": 100, "depth": 1.0},
		{"id": "b1", "anchor": Vector2(450, 300), "size": Vector2(150, 34), "priority": 90, "depth": 2.0},
		{"id": "c1", "anchor": Vector2(450, 300), "size": Vector2(150, 34), "priority": 80, "depth": 3.0},
	], Rect2(Vector2.ZERO, Vector2(900, 620)))
	print("[ReplayReadability] layout=%s" % JSON.stringify(layout))
	_assert(int(layout.get("overlap_count", 0)) == 0, "label layout avoids overlap by offsets")
	_assert(int(layout.get("visible_count", 0)) == 3, "label layout retains three readable labels")
	quit()


func _assert(value: bool, message: String) -> void:
	if not value:
		push_error("[ReplayReadability] FAIL: %s" % message)
	else:
		print("[ReplayReadability] PASS: %s" % message)
