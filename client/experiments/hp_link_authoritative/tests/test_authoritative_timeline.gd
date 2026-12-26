extends SceneTree
## Pure structural/model tests use the genuine generated recording. Mutated copies
## below are deliberately invalid inputs, never advertised as server captures.

const Recording = preload("res://AuthoritativeRecording.gd")
const Timeline = preload("res://AuthoritativeTimeline.gd")
const PATH := "res://fixtures/authoritative_encounter.json"
var _checks := 0
var _failures := 0
var _recording: Dictionary = {}
var _bytes := ""

func _initialize() -> void:
	_run.call_deferred()

func _check(condition: bool, label: String) -> void:
	_checks += 1
	if condition:
		print("PASS " + label)
	else:
		_failures += 1
		push_error("FAIL " + label)

func _reject(value: Variant, label: String) -> void:
	var result: Dictionary = Recording.new().validate_recording(value)
	_check(not result.ok and not result.error.is_empty(), label)

func _run() -> void:
	_bytes = FileAccess.get_file_as_string(PATH)
	var loaded: Dictionary = Recording.new().load_file(PATH)
	_check(loaded.ok, "01 genuine server recording validates: " + loaded.get("error", ""))
	if not loaded.ok:
		_finish()
		return
	_recording = loaded.recording
	_test_versions_and_shapes()
	_test_events_and_provenance()
	_test_hp_contract()
	_test_frames_and_actions()
	_test_timeline()
	_test_checkpoints()
	_test_available_action_variants()
	_check(FileAccess.get_file_as_string(PATH) == _bytes, "23 model validation/playback never modifies recording bytes")
	_finish()

func _finish() -> void:
	print("AUTHORITATIVE_TIMELINE_TESTS checks=%d failures=%d" % [_checks, _failures])
	quit(0 if _failures == 0 else 1)

func _test_versions_and_shapes() -> void:
	for key in ["contract_version", "hp_link_contract_version", "visual_policy_version", "fixture_experiment"]:
		var bad: Dictionary = _recording.duplicate(true)
		bad[key] = "future_unsupported"
		_reject(bad, "02 fail closed unsupported " + key)
	for value in [null, [], true, "recording"]:
		_reject(value, "02 reject non-object recording " + str(value))
	for key in _recording.keys():
		var bad: Dictionary = _recording.duplicate(true)
		bad.erase(key)
		_reject(bad, "02 reject missing top-level " + key)
	var extra: Dictionary = _recording.duplicate(true)
	extra.synthetic_actions = []
	_reject(extra, "02 synthetic schedule cannot enter authoritative contract")
	for key in ["tick_rate", "start_tick", "end_tick"]:
		for value in [true, "1", 1.25, -5, INF]:
			var bad: Dictionary = _recording.duplicate(true)
			bad[key] = value
			_reject(bad, "02 malformed numeric clock " + key + "=" + str(value))
	for value in [false, 1, "true"]:
		var bad: Dictionary = _recording.duplicate(true)
		bad.complete_history = value
		_reject(bad, "02 complete-history marker must be boolean true")
	var bad: Dictionary = _recording.duplicate(true)
	bad.label = "unsafe\nlabel"
	_reject(bad, "02 control characters in identity rejected")
	bad = _recording.duplicate(true)
	bad.provenance.ordinary_sha256 = "A".repeat(64)
	_reject(bad, "02 producer digest encoding rejected without authenticity claim")
	bad = _recording.duplicate(true)
	bad.provenance.capture = "synthetic_schedule"
	_reject(bad, "02 unknown capture declaration rejected")

func _test_events_and_provenance() -> void:
	var kinds := {}
	for event in _recording.ordinary_events:
		kinds[event.event_type] = int(kinds.get(event.event_type, 0)) + 1
	_check(kinds.get("ATTACK_START", 0) > 1 and kinds.get("MOVE", 0) > 1 and kinds.get("HIT_REACTION", 0) > 1 and kinds.get("ATTACK_CANCELLED", 0) > 0 and kinds.get("KNOCKDOWN", 0) > 0, "03 real combined fixture contains movement, attacks, hits, cancellation and knockdown")
	for key in ["battle_uuid", "event_type", "phase"]:
		var bad: Dictionary = _recording.duplicate(true)
		bad.ordinary_events[0][key] = "wrong"
		_reject(bad, "03 reject altered ordinary " + key)
	for key in ["seq", "tick", "time_ms", "schema_version"]:
		var bad: Dictionary = _recording.duplicate(true)
		bad.ordinary_events[0][key] = true
		_reject(bad, "03 reject boolean ordinary clock " + key)
	var bad: Dictionary = _recording.duplicate(true)
	bad.ordinary_events[0].payload.invalid = NAN
	_reject(bad, "03 nested non-finite ordinary payload rejected")
	bad = _recording.duplicate(true)
	bad.ordinary_events[0].actor_combatant_id = "not-original"
	_reject(bad, "03 original actor reference required")
	bad = _recording.duplicate(true)
	bad.ordinary_events[0].target_ids = ["not-original"]
	_reject(bad, "03 original target reference required")
	bad = _recording.duplicate(true)
	bad.ordinary_events.remove_at(5)
	_reject(bad, "03 missing original event rejected")
	bad = _recording.duplicate(true)
	bad.ordinary_events.insert(5, bad.ordinary_events[5].duplicate(true))
	_reject(bad, "04 duplicate event identity rejected rather than restarting action")
	bad = _recording.duplicate(true)
	bad.ordering[0].seq = true
	_reject(bad, "05 boolean merged-order cursor rejected")
	bad = _recording.duplicate(true)
	var first: Dictionary = bad.ordering[0]
	bad.ordering[0] = bad.ordering[1]
	bad.ordering[1] = first
	_reject(bad, "05 reordered equal-tick original entries rejected")
	bad = _recording.duplicate(true)
	bad.ordering.pop_back()
	_reject(bad, "05 incomplete merged order rejected")
	var tie_found := false
	for index in range(_recording.ordering.size() - 1):
		var a: Dictionary = _recording.ordering[index]
		var b: Dictionary = _recording.ordering[index + 1]
		if a.kind == "hp_link" and b.kind == "ordinary" and a.seq == b.seq:
			tie_found = true
	_check(tie_found, "05 genuine HP anchor precedes ordinary event with same read-only seq")

func _test_hp_contract() -> void:
	var pulse_index := -1
	for index in _recording.hp_link_events.size():
		if _recording.hp_link_events[index].transition.kind == "pulse":
			pulse_index = index
			break
	_check(pulse_index >= 0, "06 original HP pulse is present")
	if pulse_index < 0:
		return
	var original: Dictionary = _recording.hp_link_events[pulse_index]
	_check(original.transition.source_raw == 20 and original.transition.donor_raw == 8 and original.transition.recipient_raw == 12 and original.transition.paid_stamina == 5, "06 recorded S20/f60/upkeep5 allocation preserved")
	for key in ["fixture_experiment", "battle_uuid", "event_id", "event_type"]:
		var bad: Dictionary = _recording.duplicate(true)
		bad.hp_link_events[pulse_index][key] = "wrong"
		_reject(bad, "06 forged HP " + key + " rejected")
	for key in ["seq", "tick", "time_ms", "required"]:
		var bad: Dictionary = _recording.duplicate(true)
		bad.hp_link_events[pulse_index][key] = 1 if key == "required" else true
		_reject(bad, "06 strict HP envelope type " + key)
	for key in ["sequence", "origin_skill_id", "source_raw", "fraction_ppm", "donor_restored", "paid_stamina"]:
		var bad: Dictionary = _recording.duplicate(true)
		bad.hp_link_events[pulse_index].transition[key] = true
		_reject(bad, "06 strict nested HP type " + key)
	for key in ["payer_id", "owner_id", "recipient_id", "controller_id", "pulse_id"]:
		var bad: Dictionary = _recording.duplicate(true)
		bad.hp_link_events[pulse_index].transition[key] = "not-matching"
		_reject(bad, "07 HP role and pulse attribution " + key)
	var bad: Dictionary = _recording.duplicate(true)
	bad.hp_link_events[pulse_index].transition.donor_overheal += 1
	_reject(bad, "07 HP raw/restored/overheal conservation required")
	bad = _recording.duplicate(true)
	bad.hp_link_events[pulse_index].link.fraction_ppm = 500000
	_reject(bad, "07 immutable link specification cannot change at pulse")
	bad = _recording.duplicate(true)
	bad.hp_link_events.back().transition.cancellation_reason = null
	_reject(bad, "08 terminal source history requires reason")
	bad = _recording.duplicate(true)
	bad.hp_link_events.pop_back()
	_reject(bad, "08 incomplete terminal source history rejected")
	var heal_index := -1
	var payment_index := -1
	for index in _recording.ordinary_events.size():
		var item: Dictionary = _recording.ordinary_events[index]
		if item.event_type == "HEAL" and item.payload.get("source_kind") == "hp_link_fixture": heal_index = index
		if item.event_type == "STAMINA_SPENT" and item.payload.get("reason") == "hp_link_upkeep": payment_index = index
	_check(heal_index >= 0 and payment_index >= 0, "07 independent original resource evidence is present")
	if heal_index >= 0:
		bad = _recording.duplicate(true)
		bad.ordinary_events[heal_index].payload.amount += 1
		_reject(bad, "07 original HEAL tamper rejected with HP transitions unchanged")
		bad = _recording.duplicate(true)
		bad.ordinary_events[heal_index].payload.target_id = "b0"
		_reject(bad, "07 original HEAL target tamper rejected independently")
		bad = _recording.duplicate(true)
		bad.ordinary_events[heal_index].payload.resulting_hp += 1
		_reject(bad, "07 absolute HEAL result contradicting prior missing HP rejected")
	if payment_index >= 0:
		bad = _recording.duplicate(true)
		bad.ordinary_events[payment_index].payload.amount = 4
		_reject(bad, "07 original upkeep amount contradicting HP pulse rejected")
		bad = _recording.duplicate(true)
		bad.ordinary_events[payment_index].payload.after += 1
		_reject(bad, "07 original upkeep before/after contradiction rejected")
		bad = _recording.duplicate(true)
		bad.ordinary_events[payment_index].payload.fixture_experiment = "wrong"
		_reject(bad, "07 original upkeep experiment marker required")

func _test_frames_and_actions() -> void:
	for key in ["hp", "max_hp", "stamina", "max_stamina", "facing_deg"]:
		var bad: Dictionary = _recording.duplicate(true)
		bad.frames[0].actors[0][key] = true
		_reject(bad, "09 frame numeric field rejects bool " + key)
	var bad: Dictionary = _recording.duplicate(true)
	bad.frames[0].actors[0].hp = 1.5
	_reject(bad, "09 HP remains integral")
	bad = _recording.duplicate(true)
	bad.frames[10].actors[0].hp += 1
	_reject(bad, "09 bounded but forged frame HP rejected by original absolute evidence")
	bad = _recording.duplicate(true)
	bad.frames[0].actors[0].stamina = -1
	_reject(bad, "09 negative stamina rejected")
	bad = _recording.duplicate(true)
	bad.frames[0].actors[0].stamina = bad.frames[0].actors[0].max_stamina + 1
	_reject(bad, "09 stamina capacity respected")
	bad = _recording.duplicate(true)
	bad.frames[0].actors[0].team_id = "forged"
	_reject(bad, "09 frame immutable original roster respected")
	bad = _recording.duplicate(true)
	bad.frames[0].actors.pop_back()
	_reject(bad, "09 complete actor frame required")
	bad = _recording.duplicate(true)
	bad.frames[1].ordinary_seq_after -= 1
	_reject(bad, "09 frame must correspond to completed ordinary prefix")
	bad = _recording.duplicate(true)
	bad.frames[0].hp_transition_count = 0
	_reject(bad, "09 frame must correspond to completed HP prefix")
	bad = _recording.duplicate(true)
	bad.frames.remove_at(10)
	_reject(bad, "09 missing frame rejected")
	for key in ["battle_uuid", "instance_id", "actor_id", "action_type", "animation_hint", "timing_basis", "completion_reason"]:
		bad = _recording.duplicate(true)
		bad.actions[0][key] = "forged"
		_reject(bad, "10 independently derive original action " + key)
	for key in ["start_tick", "start_seq", "end_tick", "end_event_seq"]:
		bad = _recording.duplicate(true)
		bad.actions[0][key] = true
		_reject(bad, "10 projected action types fail closed " + key)
	bad = _recording.duplicate(true)
	bad.actions[0].end_tick += 1
	_reject(bad, "10 invented action duration cannot claim server lifecycle")
	bad = _recording.duplicate(true)
	bad.actions[0].authoritative_timing.movement_duration_ms = 999
	_reject(bad, "10 exact original timing retained")
	bad = _recording.duplicate(true)
	bad.actions[0].provenance_seqs.append(0)
	_reject(bad, "10 unrelated original event cannot authorize action")
	bad = _recording.duplicate(true)
	bad.actions[0].interrupted_action_id = bad.actions[1].instance_id
	_reject(bad, "11 visual priority cannot fabricate gameplay interruption")
	bad = _recording.duplicate(true)
	bad.actions.pop_back()
	_reject(bad, "10 omitted action projection rejected")
	bad = _recording.duplicate(true)
	bad.actions.append(bad.actions[0].duplicate(true))
	_reject(bad, "04 duplicate projected action rejected")
	var alias_found := false
	var cancellation_found := false
	var hit_policy_found := false
	for action in _recording.actions:
		if action.action_type == "attack" and action.provenance_seqs.size() > 1:
			for seq in action.provenance_seqs:
				if _recording.ordinary_events[int(seq)].event_type == "BASIC_ATTACK_START": alias_found = true
		if action.completion_reason.begins_with("attack_cancelled:"):
			cancellation_found = action.end_event_seq != null and _recording.ordinary_events[int(action.end_event_seq)].event_type == "ATTACK_CANCELLED"
		if action.action_type == "hit": hit_policy_found = action.timing_basis == "visual_policy"
	_check(alias_found, "10 BASIC_ATTACK_START and ATTACK_START aliases share one action instance")
	_check(cancellation_found, "11 original cancellation closes exact action provenance")
	_check(hit_policy_found, "11 hit display window explicitly identifies visual policy")
	var superseded := false
	for action in _recording.actions:
		if action.completion_reason != "superseded_by_server_start": continue
		superseded = true
		var replacement: Dictionary = _recording.ordinary_events[int(action.end_event_seq)]
		_check(replacement.event_type in ["ATTACK_START", "COUNTER_ATTACK_START"] and action.end_tick == replacement.tick and action.interrupted_action_id == null, "11 real next start replaces visual ownership without fabricated gameplay cancellation")
		var model = Timeline.new()
		model.load_recording(_recording)
		model.seek_tick(float(action.end_tick) + 0.25)
		_check(model.get_snapshot().actions[action.actor_id].instance_id != action.instance_id, "11 superseded prior attack cannot resume after its replacement start")
		break
	_check(superseded, "11 genuine chained attacks exercise explicit replacement lifecycle")

func _test_timeline() -> void:
	var timeline = Timeline.new()
	var before := JSON.stringify(_recording, "", true)
	_check(timeline.load_recording(_recording).ok, "12 timeline accepts validated complete recording")
	var snapshot: Dictionary = timeline.get_snapshot()
	_check(snapshot.position_tick == -1 and snapshot.sources.is_empty() and snapshot.links.is_empty() and snapshot.applied_event_count == 0, "12 before-first-tick state contains no active HP effects")
	for actor in _recording.initial_actors:
		_check(snapshot.actors[actor.id] == actor, "12 immutable initial absolute actor " + actor.id)
	_check(not snapshot.synthetic and snapshot.battle_uuid == _recording.battle_uuid, "12 authoritative clock label preserves same encounter UUID")
	timeline.seek_tick(10.5)
	snapshot = timeline.get_snapshot()
	_check(snapshot.time_ms == 1050 and snapshot.recent_pulses.size() == 1, "13 pulse visuals derive from shared fractional tick, no timers")
	for actor in _recording.frames[10].actors:
		_check(snapshot.actors[actor.id] == actor, "13 displayed resource is complete absolute frame for " + actor.id)
	for id in snapshot.motion:
		var a: Array = snapshot.actors[id].position_cm
		var next: Dictionary = {}
		for actor in _recording.frames[11].actors:
			if actor.id == id: next = actor
		var expected := Vector3(float(a[0]), float(a[1]), float(a[2])).lerp(Vector3(float(next.position_cm[0]), float(next.position_cm[1]), float(next.position_cm[2])), 0.5)
		_check(snapshot.motion[id].position_cm.is_equal_approx(expected), "13 actual frame interpolation preserves coordinate basis " + id)
	var pulse: Dictionary = snapshot.recent_pulses[0]
	_check(is_equal_approx(float(pulse.visual_progress), 0.0625), "13 pulse age derives from position_tick/rate")
	var selected_before: Dictionary = snapshot.actions.duplicate(true)
	timeline.seek_tick(10.5)
	_check(timeline.get_snapshot().actions == selected_before, "04 duplicate same event/time retains instance identities")
	timeline.seek_tick(2.5)
	var movement_found := false
	for motion in timeline.get_snapshot().motion.values():
		movement_found = movement_found or motion.moving
	_check(movement_found, "13 genuine earlier movement frame supplies interpolation sample")
	timeline.seek_tick(10.5)
	timeline.pause()
	var paused: Dictionary = timeline.get_snapshot()
	timeline.advance(0.5)
	_check(timeline.get_snapshot() == paused, "14 paused presentation freezes state")
	_check(timeline.set_speed(2), "14 supported playback speed accepted")
	timeline.play()
	timeline.advance(0.125)
	_check(is_equal_approx(timeline.get_snapshot().position_tick, 13.0), "14 speed changes only presentation clock")
	for invalid in [0.0, -1.0, 9.0, INF, NAN]:
		_check(not timeline.set_speed(invalid), "14 invalid speed rejected " + str(invalid))
	timeline.pause()
	timeline.seek_tick(19.75)
	var direct: Dictionary = timeline.get_snapshot()
	timeline.seek_tick(60)
	timeline.seek_tick(19.75)
	_check(timeline.get_snapshot() == direct, "15 backward seek rebuilds identical complete model state")
	var fresh = Timeline.new()
	fresh.load_recording(_recording)
	fresh.set_speed(2)
	for tick in range(20): fresh.seek_tick(float(tick))
	fresh.seek_tick(19.75)
	_check(fresh.get_snapshot() == direct, "15 incremental and direct seek agree")
	timeline.seek_tick(70)
	_check(timeline.get_snapshot().links.is_empty() and timeline.get_snapshot().sources.size() == 1, "16 redirect termination does not prematurely remove source")
	timeline.seek_tick(80)
	_check(timeline.get_snapshot().sources.is_empty() and timeline.get_snapshot().links.is_empty() and timeline.get_snapshot().recent_pulses.is_empty(), "16 source terminal boundary removes every dependent transient")
	timeline.seek_tick(float(_recording.end_tick))
	_check(not timeline.get_snapshot().playing, "16 complete recorded terminal boundary stops playback")
	timeline.restart()
	_check(timeline.get_snapshot().position_tick == -1 and timeline.get_snapshot().sources.is_empty(), "16 restart clears lifecycle and action history")
	_check(JSON.stringify(_recording, "", true) == before, "17 load/seek/advance do not mutate supplied original streams")
	snapshot = fresh.get_snapshot()
	snapshot.actors.a0.hp = 0
	snapshot.sources.clear()
	_check(fresh.get_snapshot().actors.a0.hp != 0 and not fresh.get_snapshot().sources.is_empty(), "17 returned snapshots cannot mutate internal state")
	var bad: Dictionary = _recording.duplicate(true)
	bad.contract_version = "bad"
	_check(not fresh.load_recording(bad).ok and fresh.get_snapshot().is_empty(), "17 rejected load clears old playback state fail closed")

func _test_checkpoints() -> void:
	var timeline = Timeline.new()
	timeline.load_recording(_recording)
	timeline.seek_tick(18.5)
	var checkpoint: Dictionary = timeline.create_checkpoint()
	_check(checkpoint.state.ordering_cursor > 0 and checkpoint.state.frame_cursor == 19 and not checkpoint.state.action_instances.is_empty() and not checkpoint.state.sources.is_empty() and not checkpoint.state.links.is_empty(), "18 checkpoint contains consumed cursors/actions/HP lifecycle/resources")
	var frozen := JSON.stringify(checkpoint, "", true)
	timeline.seek_tick(19.75)
	var expected: Dictionary = timeline.get_snapshot()
	timeline.seek_tick(60)
	_check(timeline.restore_checkpoint(checkpoint).ok and timeline.get_snapshot().position_tick == 18.5, "18 restore seeds validated stored fractional state")
	timeline.seek_tick(19.75)
	_check(timeline.get_snapshot() == expected, "18 checkpoint suffix matches direct complete-history state")
	var debug: Dictionary = timeline.get_checkpoint_debug()
	_check(debug.restored_cursor == checkpoint.state.ordering_cursor and debug.suffix_events_applied == debug.current_cursor - debug.restored_cursor and debug.suffix_events_applied < debug.current_cursor, "18 suffix consumes from stored cursor rather than replaying full prefix")
	_check(timeline.seek_from_checkpoint(checkpoint, 19.75).ok and timeline.get_snapshot() == expected, "19 explicit checkpoint seek produces identical state")
	_check(not timeline.seek_from_checkpoint(checkpoint, 10).ok, "19 suffix seek rejects target before checkpoint")
	# Godot's default JSON serializer rounds fractional resource observations.
	# Persisting this exact state requires full_precision=true, not silent repair.
	var roundtrip: Variant = JSON.parse_string(JSON.stringify(checkpoint, "", true, true))
	var restored: Dictionary = timeline.restore_checkpoint(roundtrip)
	_check(restored.ok, "19 full-precision checkpoint JSON roundtrip preserves state: " + restored.get("error", ""))
	for key in ["checkpoint_version", "fixture_experiment", "battle_uuid", "contract_version", "visual_policy_version", "recording_binding"]:
		var bad: Dictionary = checkpoint.duplicate(true)
		bad[key] = "forged"
		_check(not timeline.restore_checkpoint(bad).ok, "20 cross-record/policy checkpoint binding rejected " + key)
	for key in ["position_tick", "speed"]:
		var bad: Dictionary = checkpoint.duplicate(true)
		bad[key] = true
		_check(not timeline.restore_checkpoint(bad).ok, "20 checkpoint numeric bool rejected " + key)
	for key in ["ordering_cursor", "frame_cursor", "hp_count"]:
		var bad: Dictionary = checkpoint.duplicate(true)
		bad.state[key] += 1
		_check(not timeline.restore_checkpoint(bad).ok, "20 forged checkpoint cursor rejected " + key)
	var bad: Dictionary = checkpoint.duplicate(true)
	bad.state.actors.a0.hp -= 1
	_check(not timeline.restore_checkpoint(bad).ok, "20 forged checkpoint resource rejected")
	bad = checkpoint.duplicate(true)
	bad.state.sources.clear()
	_check(not timeline.restore_checkpoint(bad).ok, "20 missing checkpoint source rejected")
	bad = checkpoint.duplicate(true)
	bad.state.action_instances.clear()
	_check(not timeline.restore_checkpoint(bad).ok, "20 missing action ownership rejected")
	bad = checkpoint.duplicate(true)
	bad.state.actors.a0.present = 1
	_check(not timeline.restore_checkpoint(bad).ok, "20 bool-equivalent checkpoint presence is rejected")
	bad = checkpoint.duplicate(true)
	bad.state.actors.a0.position_cm[0] += 1
	_check(not timeline.restore_checkpoint(bad).ok, "20 checkpoint movement state cannot diverge from captured prefix")
	_check(JSON.stringify(checkpoint, "", true) == frozen, "20 checkpoint validation/restoration does not mutate caller state")

func _test_available_action_variants() -> void:
	# The main real encounter intentionally has no cast/death. Dedicated genuine
	# server variant packets may be supplied by the isolated runner; no action rows
	# are manufactured here to fill that coverage gap.
	var directory := DirAccess.open("res://fixtures")
	var variants := 0
	if directory != null:
		for filename in directory.get_files():
			if filename == "authoritative_encounter.json" or not filename.begins_with("authoritative_variant_") or not filename.ends_with(".json"):
				continue
			var result: Dictionary = Recording.new().load_file("res://fixtures/" + filename)
			_check(result.ok, "21 genuine variant validates " + filename + ": " + result.get("error", ""))
			if not result.ok: continue
			variants += 1
			var model = Timeline.new()
			model.load_recording(result.recording)
			for action in result.recording.actions:
				if action.action_type not in ["cast", "hit", "death"] or action.end_tick <= action.start_tick:
					continue
				model.seek_tick(float(action.start_tick) + 0.25)
				var snapshot: Dictionary = model.get_snapshot()
				_check(snapshot.actions.has(action.actor_id), "21 real variant action has display ownership " + action.action_type)
				if action.action_type == "cast":
					var matching := false
					for active in snapshot.gameplay_actions[action.actor_id]:
						matching = matching or active.instance_id == action.instance_id
					_check(matching, "21 cast gameplay lifecycle remains independent of selected full-body visual")
	print("VARIANT_RECORDINGS_VALIDATED=%d; absent cast/death variants are not claimed by this main-fixture suite" % variants)
