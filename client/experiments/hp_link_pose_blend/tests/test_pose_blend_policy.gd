extends SceneTree
## Pure model/recipe assertions over the unchanged real encounter. No invented
## server actions are inserted to cover absent death/cast/hit-to-down histories.

const Timeline = preload("res://PoseBlendTimeline.gd")
const Policy = preload("res://PoseBlendPolicy.gd")
const BaseTimeline = preload("res://AuthoritativeTimeline.gd")
const PATH := "res://fixtures/authoritative_encounter.json"
var _checks := 0
var _failures := 0
var _raw: Dictionary = {}
var _model = Timeline.new()
var _policy = Policy.new()
var _plan: Array = []

func _initialize() -> void:
	_run.call_deferred()

func _check(condition: bool, label: String) -> void:
	_checks += 1
	if condition: print("PASS " + label)
	else:
		_failures += 1
		push_error("FAIL " + label)

func _run() -> void:
	var bytes := FileAccess.get_file_as_string(PATH)
	_raw = JSON.parse_string(bytes)
	var loaded: Dictionary = _model.load_recording(_raw)
	_check(loaded.ok, "unchanged genuine recording loads with isolated pose policy")
	if loaded.ok:
		_check(_policy.configure(_raw).ok, "independent policy builds from validated original selections")
		_plan = _model.get_transition_plan()
		_test_plan()
		_test_interruption()
		_test_base_invariance()
		_test_clock_checkpoint()
		_test_rejection()
		_check(FileAccess.get_file_as_string(PATH) == bytes, "all pose controls leave original recording bytes unchanged")
	print("POSE_BLEND_POLICY_TESTS checks=%d failures=%d" % [_checks, _failures])
	quit(0 if _failures == 0 else 1)

func _row(actor: String, tick: float) -> Dictionary:
	for row in _plan:
		if row.actor_id == actor and float(row.start_tick) == tick: return row
	return {}

func _test_plan() -> void:
	_check(not _plan.is_empty(), "actual selected-action boundaries produce a transition plan")
	var ids := {}
	var previous_tick := -1.0
	var blend_count := 0
	var direct_count := 0
	for row in _plan:
		_check(not ids.has(row.transition_id) and row.start_tick >= previous_tick, "stable unique chronological transition " + row.transition_id)
		ids[row.transition_id] = true
		previous_tick = row.start_tick
		_check(row.source_action_id == row.source_action.instance_id and row.destination_action_id == row.destination_action.instance_id, "original source/destination instance identities preserved " + row.transition_id)
		_check(row.duration_ms >= 0 and row.duration_ms <= Policy.LOCOMOTION_DURATION_MS and row.end_tick <= _raw.end_tick, "named visual duration bounded by completed recording " + row.transition_id)
		if row.mode == "blend":
			blend_count += 1
			_check(_policy.blend_weight(row, row.start_tick) == 0.0 and _policy.blend_weight(row, row.end_tick) == 1.0, "absolute smoothstep endpoints " + row.transition_id)
			var middle: float = (float(row.start_tick) + float(row.end_tick)) * 0.5
			_check(absf(_policy.blend_weight(row, middle) - 0.5) < 0.000000000001, "smoothstep midpoint follows named policy " + row.transition_id)
		else:
			direct_count += 1
			_check(row.duration_ms == 0 and row.source_recipe.is_empty() and _policy.blend_weight(row, row.start_tick) == 1.0, "safe direct fallback carries no obsolete pose " + row.transition_id)
	_check(blend_count > 0 and direct_count > 0, "real recording covers eligible blends and severe safe-direct boundaries")
	for example in [["a0", 11.0, "move", "attack"], ["a0", 19.0, "attack", "attack"], ["e0", 58.0, "attack", "hit"], ["a0", 47.0, "move", "idle"], ["b0", 11.0, "attack", "idle"], ["e0", 61.0, "hit", "attack"], ["c0", 67.0, "knockdown", "get_up"], ["c0", 69.0, "get_up", "move"]]:
		var row: Dictionary = _row(example[0], example[1])
		_check(not row.is_empty() and row.source_kind == example[2] and row.destination_kind == example[3], "authentic required category " + str(example))
	_check(_row("c0", 67.0).mode == "direct" and _row("c0", 69.0).mode == "direct", "down/get-up boundaries cannot retain an earlier standing pose")
	_check(_row("a0", 19.0).source_action_id != _row("a0", 19.0).destination_action_id, "same-clip attacks retain separate original identities")
	for pair in [["hit", "knockdown"], ["move", "death"], ["death", "idle"], ["get_up", "idle"], ["forced", "move"]]:
		_check(_policy.duration_ms(pair[0], pair[1]) == 0.0, "SYNTHETIC POLICY CONTROL: direct severe pair " + str(pair))
	var copied: Array = _model.get_transition_plan()
	copied.clear()
	_check(not _model.get_transition_plan().is_empty(), "transition inspection returns a defensive copy")
	print("POSE_TRANSITION_COUNTS " + JSON.stringify({"total": _plan.size(), "blend": blend_count, "direct": direct_count}))

func _test_interruption() -> void:
	for example in [["e0", 35.0, 36.0], ["a0", 47.0, 48.0]]:
		var before: Dictionary = _row(example[0], example[1])
		var next: Dictionary = _row(example[0], example[2])
		_check(not before.is_empty() and not next.is_empty() and next.interrupts_active_blend, "genuine event replaces an unfinished blend " + str(example))
		if before.is_empty() or next.is_empty(): continue
		_check(next.source_recipe.kind == "blend" and next.source_recipe.source == before.source_recipe and next.source_recipe.weight == _policy.blend_weight(before, example[2]), "replacement source reconstructs prior visible composition exactly " + str(example))
		_check(next.source_recipe.target.time_ms == float(example[2]) * 1000.0 / float(_raw.tick_rate) and next.source_recipe.target.action.instance_id == next.source_action_id, "interruption samples outgoing target at boundary with original identity " + str(example))
		_model.seek_tick(example[2])
		var at: Dictionary = _model.get_snapshot().pose_blends[example[0]]
		_check(at.weight == 0.0 and at.source_recipe == next.source_recipe, "new transition starts from frozen visible boundary recipe " + str(example))
		_model.seek_tick(float(example[2]) + 0.2)
		var after: Dictionary = _model.get_snapshot().pose_blends[example[0]]
		_check(after.source_recipe == at.source_recipe and after.target_sample.time_ms > at.target_sample.time_ms, "source stays frozen while original destination clock advances " + str(example))
	var run_exit: Dictionary = _row("a0", 11.0)
	_check(run_exit.source_recipe.kind == "sample" and run_exit.source_recipe.action.gait.active and run_exit.source_recipe.action.gait.phase_clock_seconds > 1.0, "outgoing run samples exact final gait phase instead of new idle fallback")
	_check(run_exit.source_recipe.action.instance_id == run_exit.source_action_id, "private boundary sample does not replace original MOVE identity")

func _without_pose(snapshot: Dictionary) -> Dictionary:
	var result: Dictionary = snapshot.duplicate(true)
	result.erase("pose_blend_policy_version")
	result.erase("pose_blends")
	for actor in result.actions: result.actions[actor].erase("pose_blend")
	return result

func _test_base_invariance() -> void:
	var baseline = BaseTimeline.new()
	baseline.load_recording(_raw)
	for tick in [-1.0, 0.0, 0.5, 1.0, 2.5, 4.5, 11.0, 11.5, 19.0, 35.5, 36.1, 47.5, 48.1, 58.2, 60.5, 61.2, 67.5, 69.5, 70.5, 80.5, 81.0]:
		baseline.seek_tick(tick)
		_model.seek_tick(tick)
		_check(_without_pose(_model.get_snapshot()) == baseline.get_snapshot(), "all original actions/gaits/resources/world/overlay state unchanged t" + str(tick))
		var snapshot: Dictionary = _model.get_snapshot()
		for actor in snapshot.actions:
			_check(snapshot.pose_blends[actor].target_sample.action.instance_id == snapshot.actions[actor].instance_id and snapshot.pose_blends[actor].target_sample.time_ms == snapshot.time_ms, "live target keeps original selected instance and clock " + actor + " t" + str(tick))
			var original_action: Dictionary = snapshot.actions[actor].duplicate(true)
			original_action.erase("pose_blend")
			_check(snapshot.pose_blends[actor].target_sample.action == original_action and snapshot.pose_blends[actor].sample_tick == snapshot.position_tick, "complete target descriptor and exact sample tick remain original " + actor + " t" + str(tick))
	_check(_model.get_locomotion_sessions() == baseline.get_locomotion_sessions(), "all A1.6 gait sessions and integrated rates remain exact")
	for actor in ["a0", "b0", "c0", "e0"]:
		_model.seek_tick(81.0)
		_check(_model.get_snapshot().pose_blends[actor].weight == 1.0, "terminal frame contains no unfinished frozen blend " + actor)

func _test_clock_checkpoint() -> void:
	_model.seek_tick(36.25)
	_model.pause()
	var active: Dictionary = _model.get_snapshot()
	var checkpoint: Dictionary = _model.create_checkpoint()
	_check(checkpoint.checkpoint_version == "hp_link_presentation_checkpoint_v3" and checkpoint.base_checkpoint.checkpoint_version == "hp_link_presentation_checkpoint_v2", "v3 explicitly wraps the unchanged exact A1.6 checkpoint")
	_check(not JSON.stringify(checkpoint).contains("Skeleton") and not checkpoint.pose_state.is_empty(), "checkpoint stores transition identity/cursors rather than skeleton transforms")
	_model.seek_tick(70.5)
	_check(_model.restore_checkpoint(checkpoint).ok and _model.get_snapshot() == active, "active interrupted blend reconstructs exactly from stored checkpoint")
	var debug: Dictionary = _model.get_checkpoint_debug()
	_check(not debug.restored_pose_cursors.is_empty() and debug.current_pose_state == checkpoint.pose_state, "restore actually seeds stored transition cursors")
	_model.play()
	_model.advance(0.025)
	_model.pause()
	var continuous: Dictionary = _model.get_snapshot()
	_model.seek_tick(15.5)
	_model.seek_tick(36.5)
	_check(_model.get_snapshot() == continuous, "backward then forward seek reconstructs same active recursive recipe")
	_model.restart()
	_model.seek_tick(36.5)
	_check(_model.get_snapshot() == continuous, "restart and direct seek preserve exact blend state")
	_model.pause()
	_model.advance(1.0)
	_check(_model.get_snapshot() == continuous, "pause freezes absolute pose metadata")
	_model.set_speed(2.0)
	_model.play()
	_model.advance(0.025)
	_model.pause()
	var accelerated: Dictionary = _model.get_snapshot()
	_model.seek_tick(5.0)
	_model.seek_tick(37.0)
	_check(_model.get_snapshot() == accelerated, "playback speed changes one timeline without changing original pose timing")
	_model.set_speed(1.0)
	_model.seek_tick(38.5)
	var completed: Dictionary = _model.get_snapshot()
	var completed_checkpoint: Dictionary = _model.create_checkpoint()
	_model.seek_tick(70.0)
	_check(_model.restore_checkpoint(completed_checkpoint).ok and _model.get_snapshot() == completed, "checkpoint after completed blend reconstructs target-only recipe state")
	var json_checkpoint: Variant = JSON.parse_string(JSON.stringify(checkpoint, "", true, true))
	_check(_model.restore_checkpoint(json_checkpoint).ok and _model.get_snapshot() == active, "JSON checkpoint retains exact A1.6 clock and pose transition state")
	_check(_model.seek_from_checkpoint(checkpoint, 36.5).ok and _model.get_snapshot() == continuous, "checkpoint suffix preserves exact interrupted-source reconstruction")

func _test_rejection() -> void:
	_model.seek_tick(36.25)
	var checkpoint: Dictionary = _model.create_checkpoint()
	var before: Dictionary = _model.get_snapshot()
	for key in ["checkpoint_version", "pose_blend_policy_version", "transition_plan_binding", "battle_uuid"]:
		var forged: Dictionary = checkpoint.duplicate(true)
		forged[key] = "unsupported_or_forged"
		_check(not _model.restore_checkpoint(forged).ok and _model.get_snapshot() == before, "rejected checkpoint leaves state intact " + key)
	for key in ["cursor", "transition_id"]:
		var forged: Dictionary = checkpoint.duplicate(true)
		forged.pose_state.e0[key] = true if key == "cursor" else "forged"
		_check(not _model.restore_checkpoint(forged).ok and _model.get_snapshot() == before, "reject forged pose state without mutation " + key)
	var base_checkpoint: Dictionary = checkpoint.base_checkpoint.duplicate(true)
	_check(not _model.restore_checkpoint(base_checkpoint).ok, "A1.6 v2 checkpoint is not silently reinterpreted as pose v3")
	base_checkpoint.checkpoint_version = "hp_link_presentation_checkpoint_v1"
	_check(not _model.restore_checkpoint(base_checkpoint).ok, "A1.5 v1 checkpoint is explicitly unsupported at pose boundary")
	_check(not _model.seek_from_checkpoint(checkpoint, 35.0).ok and _model.get_snapshot() == before, "checkpoint cannot seek before its exact stored clock")
	var unsupported = Timeline.new()
	_check(not unsupported.load_recording(_raw, "future_pose_policy").ok and unsupported.get_snapshot().is_empty(), "unknown pose policy fails closed")
