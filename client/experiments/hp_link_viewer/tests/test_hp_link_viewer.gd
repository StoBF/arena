extends SceneTree
## Isolated presentation tests. No production autoload or combat runtime is loaded.
const Fixture = preload("res://HpLinkFixture.gd")
const Playback = preload("res://HpLinkPlayback.gd")
var _checks: int = 0
var _failures: int = 0
var _cases: Dictionary = {}
var _validator = Fixture.new()

func _initialize() -> void:
	var loaded: Dictionary = _validator.load_file("res://fixtures/presentation_cases.json")
	_check(loaded.ok, "01 supported projection bundle loads: " + str(loaded.get("error", "")))
	if not loaded.ok:
		quit(1)
		return
	for item in loaded.cases:
		_cases[item.case_id] = item
	_check(_cases.size() == 15, "all 15 real server projection scenarios load")
	_test_validation()
	_test_playback()
	_test_scenarios()
	print("HP_LINK_VIEWER_TESTS checks=%d failures=%d" % [_checks, _failures])
	quit(0 if _failures == 0 else 1)

func _check(condition: bool, name: String) -> void:
	_checks += 1
	if condition:
		print("PASS " + name)
	else:
		_failures += 1
		push_error("FAIL " + name)

func _case(id: String = "standard_20_60_5") -> Dictionary:
	return _cases[id].duplicate(true)

func _reject(value: Variant, name: String) -> void:
	var result: Dictionary = _validator.validate_case(value)
	_check(not result.ok and not result.get("error", "").is_empty(), name)

func _renumber(value: Dictionary) -> void:
	value.event_count = value.events.size()
	for index in value.events.size():
		var row: Dictionary = value.events[index]
		row.transition.sequence = index
		row.event_id = "%s:hp-link:%d:%d" % [value.battle_uuid, int(row.seq), index]

func _test_validation() -> void:
	var value: Dictionary
	for key in ["projection_version", "source_contract_version", "fixture_experiment"]:
		value = _case()
		value[key] = "unsupported"
		_reject(value, "02 unsupported " + key)
	value = _case()
	value.required_event_types.append("UNKNOWN_REQUIRED")
	_reject(value, "03 unknown required type advertisement")
	value = _case()
	value.events[2].event_type = "UNKNOWN_REQUIRED"
	_reject(value, "03 unknown required event")
	value = _case()
	value.events[2].required = false
	_reject(value, "03 optional event cannot bypass required contract")
	for bad in [true, "10", 10.5, INF, NAN, -1, 9007199254740992]:
		value = _case()
		value.tick_rate = bad
		_reject(value, "04 strict numeric clock " + str(bad))
	value = _case()
	value.tick_rate = 10.0
	_check(_validator.validate_case(value).ok, "finite integral JSON numeric values supported")
	for bad in [null, [], "packet", {"events": []}]:
		_reject(bad, "04 malformed top-level rejected")
	for key in ["events", "initial_actors", "complete_history"]:
		value = _case()
		value[key] = "malformed"
		_reject(value, "04 malformed field " + key)
	value = _case()
	value.unexpected = true
	_reject(value, "04 unknown presentation fields rejected")
	value = _case()
	value.events[2].transition.paid_stamina = true
	_reject(value, "04 bool cannot masquerade as payment")
	value = _case()
	value.events[2].actors_after[0].hp = "48"
	_reject(value, "04 numeric actor resource string rejected")
	value = _case()
	value.events[2].actors_after[0].present = 1
	_reject(value, "04 actor presence exact boolean")
	value = _case()
	value.events[2].actors_after.pop_back()
	_reject(value, "04 partial actor snapshot rejected")
	value = _case()
	value.events[2].actors_after[0].max_hp += 1
	_reject(value, "04 immutable actor maximum rejected")
	value = _case()
	value.events[2].actors_after[0].hp = 101
	_reject(value, "04 impossible displayed HP rejected")
	value = _case()
	value.events[2].actors_after[0].hp = 49
	_reject(value, "08 forged donor absolute HP rejected")
	value = _case("successive_links")
	value.events[2].actors_after[1].hp += 1
	_reject(value, "08 fake controller healing rejected")
	value = _case()
	value.events[2].actors_after[1].stamina += 1
	_reject(value, "08 absolute stamina must match displayed upkeep")
	value = _case()
	value.events[0].actors_after[0].hp += 1
	_reject(value, "08 lifecycle event cannot invent HP")
	for role_index in [0, 1, 2]:
		value = _case()
		value.events[2].actors_after[role_index].present = false
		_reject(value, "07 pulse requires visible actor presence " + str(role_index))
	value = _case()
	value.events[2].actors_after[1].team_id = "b"
	_reject(value, "07 pulse requires visibly allied roles")
	value = _case()
	value.events[1].actors_after[0].position_cm[0] += 1
	_reject(value, "04 same-boundary metadata contradiction rejected")
	value = _case("controller_missing")
	value.events[3].actors_after[1].present = true
	_reject(value, "14 controller-missing reason requires absent controller")
	value = _case("recipient_missing")
	value.events[3].actors_after[2].present = true
	_reject(value, "14 recipient-missing reason requires absent recipient")
	value = _case("team_changed")
	value.events[3].actors_after[1].team_id = "a"
	_reject(value, "14 team-change reason requires visible team difference")
	value = _case("controller_missing")
	value.events[3].transition.cancellation_reason = "controller_dead"
	_reject(value, "14 dead controller reason requires zero HP")
	value = _case("source_missing")
	value.events[3].transition.cancellation_reason = "source_dead"
	value.events[4].transition.cancellation_reason = "source_dead"
	_reject(value, "14 dead source reason requires zero HP")
	value = _case("controller_missing")
	value.events[3].transition.cancellation_reason = "insufficient_stamina"
	_reject(value, "14 insufficient-upkeep reason must match visible stamina")
	value = _case()
	for index in [5, 6]:
		value.events[index].tick = 79
		value.events[index].time_ms = 7900
		value.events[index].transition.tick = 79
	_reject(value, "05 premature expiration rejected")
	value = _case()
	value.end_tick = 81
	for index in [5, 6]:
		value.events[index].tick = 81
		value.events[index].time_ms = 8100
		value.events[index].transition.tick = 81
	_reject(value, "05 late expiration rejected for complete boundary history")
	value = _case()
	value.events = value.events.slice(0, 3)
	value.event_count = 3
	value.end_tick = 20
	_reject(value, "04 coherent nonterminal prefix is not a complete fixture")
	value = _case()
	value.events = []
	value.event_count = 0
	_reject(value, "04 empty presentation cannot masquerade as complete role history")
	value = _case()
	value.events[2].event_id = value.events[1].event_id
	_reject(value, "04 duplicate event identity rejected")
	value = _case()
	value.events[2].seq = 0
	value.events[2].event_id = "%s:hp-link:0:2" % value.battle_uuid
	# Earlier lifecycle anchors can both be zero; force a later cursor regression.
	value.events[3].seq = 0
	value.events[3].event_id = "%s:hp-link:0:3" % value.battle_uuid
	value.events[2].seq = 100
	value.events[2].event_id = "%s:hp-link:100:2" % value.battle_uuid
	_reject(value, "04 decreasing sequence anchor rejected")
	value = _case()
	value.events[2].transition.sequence = 3
	_reject(value, "04 noncontiguous transition sequence rejected")
	value = _case()
	value.events[2].time_ms += 1
	_reject(value, "04 contradictory timestamp rejected")
	value = _case()
	value.events[2].source.source_id = " source:a"
	_reject(value, "04 malformed source identifier rejected")
	value = _case()
	value.initial_actors[0].label = "A\nforged overlay"
	_reject(value, "04 internal control character rejected")
	value = _case()
	value.events[2].link.recipient_id = "unknown"
	_reject(value, "07 unknown role actor rejected")
	value = _case()
	value.events[2].transition.payer_id = "a0"
	_reject(value, "08 contradictory payer rejected structurally")
	value = _case()
	value.events[2].transition.donor_overheal += 1
	_reject(value, "09 impossible restoration conservation rejected")
	value = _case()
	value.events[2].transition.donor_restored = 0
	value.events[2].transition.donor_overheal = 8
	for index in range(2, value.events.size()):
		value.events[index].actors_after[0].hp -= 8
	_reject(value, "09 coherent under-restoration cannot invent donor overheal")
	value = _case()
	value.events[2].transition.recipient_restored = 0
	value.events[2].transition.recipient_overheal = 12
	for index in range(2, value.events.size()):
		value.events[index].actors_after[2].hp -= 12
	_reject(value, "09 coherent under-restoration cannot invent recipient overheal")
	value = _case()
	value.events[2].transition.recipient_raw += 1
	_reject(value, "09 contradictory allocation rejected")
	value = _case()
	value.complete_history = false
	_reject(value, "04 partial history flag rejected")
	value = _case()
	value.events.pop_back()
	_reject(value, "04 truncated event count rejected")
	value = _case()
	value.events.pop_back()
	_renumber(value)
	_reject(value, "05 missing dependent termination rejected after renumber")
	value = _case()
	value.events.remove_at(3)
	_renumber(value)
	_reject(value, "04 missing scheduled pulse rejected after renumber")
	value = _case()
	value.events.remove_at(0)
	_renumber(value)
	_reject(value, "05 missing source creation rejected")
	value = _case()
	value.events.remove_at(1)
	_renumber(value)
	_reject(value, "06 pulse without redirect creation rejected")
	value = _case("successive_links")
	var row: Dictionary = value.events[3]
	value.events[3] = value.events[4]
	value.events[4] = row
	_renumber(value)
	_reject(value, "13 successor before cancellation rejected")
	value = _case("successive_links")
	value.events[3].transition.cancellation_reason = "controller_stunned"
	_reject(value, "13 automatic cancellation cannot authorize same-boundary successor")
	value = _case()
	value.events[5].transition.cancellation_reason = "unknown_reason"
	_reject(value, "14 unknown terminal reason rejected")
	var bundle := {"bundle_version": "hp_link_presentation_cases_v1", "fixture_experiment": Fixture.MARKER, "cases": [_case(), _case()]}
	_check(not _validator.validate_bundle(bundle).ok, "duplicate case identities rejected")
	bundle.bundle_version = "public_replay_v3"
	_check(not _validator.validate_bundle(bundle).ok, "22 ordinary replay is not accepted or converted")
	_reject({"battle_uuid": "legacy", "events": [{"event_type": "HEAL"}]}, "22 legacy HEAL packets remain outside isolated loader")

func _model(id: String = "standard_20_60_5"):
	var model = Playback.new()
	var result: Dictionary = model.load_fixture(_case(id))
	_check(result.ok, "model loads " + id)
	return model

func _test_playback() -> void:
	var input := _case()
	var original: String = JSON.stringify(input)
	var model = Playback.new()
	_check(model.load_fixture(input).ok, "model validates input before loading")
	var state: Dictionary = model.get_snapshot()
	_check(state.sources.is_empty() and state.links.is_empty() and state.applied_event_count == 0, "18 initial seek before source activation")
	model.seek_tick(10)
	state = model.get_snapshot()
	_check(state.sources.size() == 1 and state.links.size() == 1, "05/06 creation establishes source and redirect")
	_check(state.sources["source:a"].owner_id == "a0" and state.links["link:abc"].controller_id == "b0" and state.links["link:abc"].recipient_id == "c0", "07 stable A B C roles")
	model.seek_tick(20)
	var at_pulse: Dictionary = model.get_snapshot()
	_check(at_pulse.actors.a0.hp == 48 and at_pulse.actors.c0.hp == 52 and at_pulse.actors.b0.hp == 100 and at_pulse.actors.b0.stamina == 45, "08 absolute resource presentation A48 C52 B unchanged HP paid5")
	_check(at_pulse.recent_pulses.size() == 1 and at_pulse.recent_pulses[0].visual_progress == 0, "pulse is anchored to authoritative tick")
	model.seek_tick(24)
	state = model.get_snapshot()
	_check(is_equal_approx(state.recent_pulses[0].visual_progress, 0.5), "pulse interpolation derives from timeline")
	model.seek_tick(28)
	_check(model.get_snapshot().recent_pulses.is_empty(), "transient pulse expires without a timer")
	model.seek_tick(80)
	state = model.get_snapshot()
	_check(state.sources.is_empty() and state.links.is_empty() and state.recent_pulses.is_empty() and state.terminal_reason == "source_expired", "05/19 source termination removes all dependent visuals")
	for tick in [20, 9, 60, 40, -1, 80, 20]:
		model.seek_tick(tick)
	_check(model.get_snapshot() == at_pulse, "17 repeated backward and forward seek reconstructs identical state")
	model.pause()
	var paused: Dictionary = model.get_snapshot()
	model.advance(5)
	_check(model.get_snapshot() == paused, "15 paused timeline remains unchanged")
	model.play()
	model.advance(0.1)
	_check(is_equal_approx(model.get_snapshot().position_tick, 21), "15 resume advances one server tick")
	_check(model.set_speed(2), "16 speed change accepted")
	model.advance(0.5)
	_check(is_equal_approx(model.get_snapshot().position_tick, 31), "16 double speed advances deterministic timeline")
	for speed in [0.0, -1.0, INF, NAN, 9.0]:
		_check(not model.set_speed(speed), "16 invalid speed rejected " + str(speed))
	model.pause()
	model.set_speed(1)
	model.restart()
	var restarted: Dictionary = model.get_snapshot()
	model.seek_tick(20)
	model.restart()
	_check(model.get_snapshot() == restarted and restarted.sources.is_empty() and restarted.links.is_empty() and restarted.recent_pulses.is_empty(), "20 restart reconstructs clean state without duplicate effects")
	model.seek_tick(20)
	state = model.get_snapshot()
	state.actors.a0.hp = 0
	state.sources.clear()
	state.recent_pulses[0].transition.donor_restored = 999
	_check(model.get_snapshot() == at_pulse, "21 mutating returned snapshot cannot mutate model")
	_check(JSON.stringify(input) == original, "21 playback never mutates supplied authoritative projection")
	var original_hp: Variant = input.initial_actors[0].hp
	input.initial_actors[0].hp = 1
	model.restart()
	_check(model.get_snapshot().actors.a0.hp == 40, "21 model owns immutable copy of initial presentation")
	input.initial_actors[0].hp = original_hp
	_check(JSON.stringify(input) == original, "test restores the exact typed projection value")
	_check(not model.load_fixture({}).ok and model.get_snapshot().is_empty(), "failed load clears stale presentation state")
	model.load_fixture(_case())
	model.play()
	model.advance(100)
	_check(not model.get_snapshot().playing and model.get_snapshot().position_tick == 80, "playback stops at complete history end")

func _test_scenarios() -> void:
	var model = _model("full_donor")
	model.seek_tick(20)
	var state: Dictionary = model.get_snapshot()
	var pulse: Dictionary = state.recent_pulses[0].transition
	_check(pulse.donor_raw == 8 and pulse.donor_restored == 0 and pulse.donor_overheal == 8 and state.actors.a0.hp == 100, "09/10 full donor displays overheal separately")
	model = _model("full_recipient")
	model.seek_tick(20)
	state = model.get_snapshot()
	pulse = state.recent_pulses[0].transition
	_check(pulse.recipient_raw == 12 and pulse.recipient_restored == 0 and pulse.recipient_overheal == 12 and state.actors.c0.hp == 100, "09/10 full recipient does not display raw allocation as restored HP")
	model = _model("recipient_missing_3")
	model.seek_tick(20)
	pulse = model.get_snapshot().recent_pulses[0].transition
	_check(pulse.recipient_restored == 3 and pulse.recipient_overheal == 9, "09 partially missing HP clips restoration display")
	model = _model("zero_cost")
	model.seek_tick(20)
	state = model.get_snapshot()
	pulse = state.recent_pulses[0].transition
	_check(pulse.payer_id == "b0" and pulse.paid_stamina == 0 and state.actors.b0.stamina == 50 and state.links.size() == 1, "11 zero-cost link retains payer and visual identity")
	model = _model("zero_fraction")
	model.seek_tick(20)
	state = model.get_snapshot()
	pulse = state.recent_pulses[0].transition
	_check(pulse.recipient_raw == 0 and pulse.recipient_restored == 0 and pulse.donor_raw == 20 and pulse.paid_stamina == 5 and state.links.size() == 1, "11 zero-fraction link remains paid and active")
	model = _model("simultaneous_mutual")
	model.seek_tick(20)
	state = model.get_snapshot()
	_check(state.sources.size() == 2 and state.links.size() == 2 and state.recent_pulses.size() == 2 and state.actors.a0.hp == 60 and state.actors.c0.hp == 60 and state.actors.b0.stamina == 40, "12 independent mutual sources coexist by stable ID")
	model.seek_tick(80)
	_check(model.get_snapshot().sources.is_empty() and model.get_snapshot().links.is_empty(), "12 mutual sources terminate independently without orphans")
	model = _model("successive_links")
	model.seek_tick(39)
	_check(model.get_snapshot().links.has("link:abc"), "13 original link before cancellation")
	model.seek_tick(40)
	state = model.get_snapshot()
	_check(state.links.size() == 1 and state.links.has("link:acb") and state.links["link:acb"].controller_id == "c0" and state.links["link:acb"].recipient_id == "b0" and state.actors.b0.hp == 72, "13 successor has independent ID and authoritative B healing only as new recipient")
	_check(state.terminal_reason == "explicit_cancel", "14 explicit cancellation reason displayed")
	_check(state.last_terminal_event.link.link_id == "link:abc" and state.links.has("link:acb"), "14 historical terminal identity does not mislabel active successor")
	for id in ["controller_missing", "recipient_missing", "source_missing", "team_changed"]:
		model = _model(id)
		model.seek_tick(40)
		state = model.get_snapshot()
		_check(state.links.is_empty() and state.terminal_reason == id, "14 disappearance/team cancellation " + id)
		if id == "source_missing":
			_check(state.sources.is_empty() and state.recent_pulses.is_empty(), "14 missing source clears all source effects")
		elif id == "controller_missing":
			_check(not state.actors.b0.present, "14 controller disappearance comes from explicit actor snapshot")
		elif id == "recipient_missing":
			_check(not state.actors.c0.present, "14 recipient disappearance comes from explicit actor snapshot")
	model = _model("link_expiry")
	model.seek_tick(50)
	state = model.get_snapshot()
	_check(state.sources.size() == 1 and state.links.is_empty() and state.terminal_reason == "link_expired", "06/14 redirect expiry preserves its independent source")
	model = _model("insufficient_upkeep")
	model.seek_tick(20)
	state = model.get_snapshot()
	pulse = state.recent_pulses[0].transition
	_check(state.links.is_empty() and pulse.link_id == null and pulse.donor_raw == 20 and state.actors.b0.stamina == 4, "08 insufficient upkeep does not invent payment or redirected HP")
	model = _model("exact_upkeep")
	model.seek_tick(20)
	_check(model.get_snapshot().actors.b0.stamina == 0 and model.get_snapshot().links.size() == 1, "08 exact depletion still displays committed first pulse")
	model.seek_tick(40)
	_check(model.get_snapshot().links.is_empty() and model.get_snapshot().terminal_reason == "insufficient_stamina", "14 next unaffordable pulse closes redirect")
