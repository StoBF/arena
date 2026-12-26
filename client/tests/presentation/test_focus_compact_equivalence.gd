extends SceneTree
## Focus history is stateful: compare both inputs after every event, not just
## their final focus. Include a Warden and actor death, actions, dwell, and
## changing incidental debug fields. Real replay parity is checked separately.

const FocusScript := preload("res://scripts/combat_replay/ReplayPresentationFocus.gd")

func _initialize() -> void:
	_run.call_deferred()

func _run() -> void:
	var applier: RefCounted = load("res://scripts/combat_replay/CombatEventApplier.gd").new()
	var actors: Array = []
	for i in range(10):
		var actor: Node = load("res://scripts/combat_replay/ReplayCombatant.gd").new()
		actor.combatant_id = "warden" if i == 9 else "actor-%02d" % i
		actor.team_id = "b" if i >= 5 else "a"
		actor.display_name = "Warden" if i == 9 else "Actor %d" % i
		actor.max_hp = 100
		actor.hp = 100
		root.add_child(actor)
		applier._combatants_by_id[actor.combatant_id] = actor
		actors.append(actor)
	var full_focus := FocusScript.new()
	var compact_focus := FocusScript.new()
	var types := ["BATTLE_STARTED", "ATTACK_START", "MOVE", "DAMAGE", "TARGET_LOCKED", "DEATH", "HEAL", "SKILL_CAST_START"]
	var keys := ["combatant_id", "team_id", "position_x_cm", "position_z_cm", "is_dead", "state", "current_action"]
	var checks := 0
	for step in range(360):
		var actor: Node = actors[step % actors.size()]
		actor.position_cm = Vector2(step * 3 - 100, 250 - step * 2)
		actor.current_action = ["ready", "idle", "checkpoint", "attack", "stamina +1"][step % 5]
		actor.is_dead = step >= 120 and step % 31 < 7
		actor.runtime_state = "dead" if actor.is_dead else "active"
		actor.stamina = step % 100
		actor.injuries = {"HEAD": "MINOR"} if step % 3 == 0 else {}
		applier._current_tick = step / 3
		var event := {"event_type": types[step % types.size()], "tick": applier._current_tick,
			"actor_combatant_id": actor.combatant_id, "target_combatant_id": actors[(step + 1) % actors.size()].combatant_id}
		full_focus.record_event(event)
		compact_focus.record_event(event)
		var full: Array = applier.get_all_combatant_snapshots()
		var compact: Array = applier._get_batched_focus_inputs()
		if full.size() != compact.size():
			push_error("focus input count differs")
			quit(1)
			return
		for index in range(full.size()):
			for key: String in keys:
				if full[index].get(key) != compact[index].get(key):
					push_error("focus input differs at step %d key %s" % [step, key])
					quit(1)
					return
				checks += 1
		var expected: Dictionary = full_focus.select_focus(full, applier._current_tick)
		var observed: Dictionary = compact_focus.select_focus(compact, applier._current_tick)
		if expected != observed:
			push_error("focus state differs at step %d: %s / %s" % [step, expected, observed])
			quit(1)
			return
	print("FOCUS_COMPACT_EQUIVALENCE PASS events=360 field_checks=%d" % checks)
	for actor: Node in actors:
		actor.queue_free()
	quit(0)
