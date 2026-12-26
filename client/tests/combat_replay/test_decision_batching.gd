extends Node
## Synthetic diagnostic burst: validate accounting and presentation batching.

class CountingApplier extends "res://scripts/combat_replay/CombatEventApplier.gd":
	var refresh_count := 0
	func refresh_layouts() -> void:
		refresh_count += 1
		super.refresh_layouts()

class CountingController extends "res://scripts/combat_replay/CombatReplayController.gd":
	var camera_count := 0
	func _frame_presentation_camera(immediate: bool = false) -> void:
		if not _batching_seek_presentation:
			camera_count += 1
		super._frame_presentation_camera(immediate)

class ClockSensitiveCombatant extends "res://scripts/combat_replay/ReplayCombatant.gd":
	var visual_clock := 0.0
	func set_3d_replay_time(value: float) -> void:
		visual_clock = value
	func is_warden_special_locked() -> bool:
		return visual_clock < 100.0

var failures: Array[String] = []

func _check(condition: bool, message: String) -> void:
	if not condition:
		failures.append(message)
		push_error(message)

func _ready() -> void:
	_run.call_deferred()

func _run() -> void:
	var surface := Control.new()
	var actors := Control.new()
	get_tree().root.add_child(surface)
	surface.add_child(actors)
	var controller := CountingController.new()
	get_tree().root.add_child(controller)
	controller.set_process(false)
	var applier := CountingApplier.new()
	controller._applier = applier
	controller.setup(surface, actors)
	var events: Array[Dictionary] = []
	for i in range(30):
		events.append({"event_type": "DECISION_BLOCKED", "tick": 1, "time_ms": 100.0, "seq": i + 1, "phase": "ENGAGEMENT", "payload": {"reason": "combatant_occupied"}})
	controller.load_replay_package({"ok": true, "events": events, "checkpoints": [], "initial_state": {"participants": []}, "summary": {"total_ticks": 1}, "manifest": {"tick_rate": 10}})
	controller.set_replay_speed(1.0)
	controller.play()
	applier.refresh_count = 0
	controller.camera_count = 0
	controller._process(0.1)
	var snapshot: Dictionary = controller._build_state_snapshot()
	_check(controller._applied_event_count == 30 and snapshot.current_event_seq == 30 and snapshot.current_tick == 1 and is_equal_approx(snapshot.current_time_ms, 100.0), "all diagnostics preserve sequence, tick and time")
	_check(snapshot.last_event.event_type == "DECISION_BLOCKED" and snapshot.battle_state.phase == "ENGAGEMENT", "last event and phase remain authoritative")
	_check(applier.refresh_count == 1 and controller.camera_count == 1, "one visual sync and camera update per frame, rather than one per diagnostic")
	_check(controller.get_event_range(0, 29).size() == 30, "all events remain in the timeline")
	controller.seek_to_event_index(9)
	snapshot = controller._build_state_snapshot()
	_check(snapshot.current_event_seq == 10 and snapshot.current_tick == 1, "reverse seek restores exact event")
	controller.camera_count = 0
	controller.step_event()
	snapshot = controller._build_state_snapshot()
	_check(snapshot.current_event_seq == 11 and controller.camera_count == 1, "manual step advances one event and updates camera")
	controller.seek_to_event_index(29)
	_check(controller._build_state_snapshot().current_event_seq == 30, "forward seek restores final event")
	_check(not applier.is_presentation_diagnostic({"event_type": "DECISION_BLOCKED", "payload": {"aoe_shape": "circle"}}), "an event carrying an AoE keeps full presentation")
	var mixed: Array[Dictionary] = [
		{"event_type": "BATTLE_STARTED", "tick": 1, "time_ms": 100.0, "seq": 1, "payload": {}},
		{"event_type": "DECISION_BLOCKED", "tick": 1, "time_ms": 100.0, "seq": 2, "payload": {}},
		{"event_type": "BATTLE_ENDED", "tick": 1, "time_ms": 100.0, "seq": 3, "payload": {"winner_team": "A", "end_reason": "time_limit"}},
	]
	controller.load_replay_package({"ok": true, "events": mixed, "checkpoints": [], "initial_state": {"participants": []}, "summary": {"total_ticks": 1}, "manifest": {"tick_rate": 10}})
	controller.play()
	applier.refresh_count = 0
	controller.camera_count = 0
	controller._process(0.1)
	snapshot = controller._build_state_snapshot()
	_check(snapshot.current_event_seq == 3 and snapshot.battle_state.started and snapshot.battle_state.ended and snapshot.battle_state.winner_team == "A", "mixed event batch preserves outcome and order")
	_check(applier.refresh_count == 1 and controller.camera_count == 1, "mixed event batch lays out and reframes only once")
	# A previous event by someone else advances the visual clock before the
	# Warden's following MOVE checks its special lock in the same drawn frame.
	var warden := ClockSensitiveCombatant.new()
	actors.add_child(warden)
	warden.combatant_id = "warden"
	applier._combatants_by_id["warden"] = warden
	applier.set_playback_frame_batching(true)
	applier.apply_event({"event_type": "BATTLE_STARTED", "tick": 2, "time_ms": 200.0, "payload": {}})
	applier.apply_event({"event_type": "MOVE", "tick": 2, "time_ms": 200.0, "actor_combatant_id": "warden", "facing_deg": 90, "payload": {"from": {"x": 0, "z": 0}, "to": {"x": 10, "z": 0}}})
	applier.set_playback_frame_batching(false)
	_check(warden.visual_clock == 200.0 and warden.facing_deg == 90, "event-boundary visual clock expires Warden lock before following movement")
	var public_focus: Dictionary = applier.get_presentation_focus_snapshot()
	public_focus["focus_ids"].append("foreign-caller")
	_check(not applier.get_presentation_focus_snapshot().focus_ids.has("foreign-caller"), "public focus snapshots retain deep-copy ownership")
	print("[DecisionBatching] failures=", failures.size())
	get_tree().quit(0 if failures.is_empty() else 1)
