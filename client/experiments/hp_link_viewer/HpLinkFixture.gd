extends RefCounted
## Fixture-only structural validation. This cannot authenticate server provenance,
## skill ownership, or the payment ledger; the server adapter performs those checks.

const MARKER := "hm_synergy_a1_1_hp_link_fixture_v1"
const MAX_INTEGER: int = 9007199254740991
const TYPES := {
	"source_created": "HP_LINK_SOURCE_CREATED",
	"link_created": "HP_LINK_REDIRECT_CREATED",
	"link_cancelled": "HP_LINK_REDIRECT_TERMINATED",
	"source_ended": "HP_LINK_SOURCE_TERMINATED",
	"pulse": "HP_LINK_PULSE_RESOLVED",
}
const REASONS := ["source_missing", "source_dead", "source_expired", "source_removed", "controller_missing", "controller_dead", "recipient_missing", "recipient_dead", "controller_stunned", "controller_silenced", "source_controller_range", "source_controller_los", "controller_recipient_range", "controller_recipient_los", "link_expired", "explicit_cancel", "insufficient_stamina", "team_changed"]
const SOURCE_REASONS := ["source_missing", "source_dead", "source_expired", "source_removed"]
const CASE_KEYS := ["projection_version", "source_contract_version", "fixture_experiment", "case_id", "label", "battle_uuid", "tick_rate", "start_tick", "end_tick", "complete_history", "event_count", "required_event_types", "initial_actors", "events"]
const ACTOR_KEYS := ["id", "label", "team_id", "position_cm", "hp", "max_hp", "stamina", "max_stamina", "present"]
const EVENT_KEYS := ["fixture_experiment", "battle_uuid", "event_id", "required", "event_type", "seq", "tick", "time_ms", "phase", "transition", "source", "link", "actors_after"]
const SOURCE_KEYS := ["source_id", "owner_id", "origin_skill_id", "budget_hp", "activation_tick", "first_due_tick", "expiry_tick", "interval_ticks"]
const LINK_KEYS := ["link_id", "source_id", "controller_id", "recipient_id", "fraction_ppm", "upkeep_stamina", "activation_tick", "expiry_tick", "source_controller_range_cm", "controller_recipient_range_cm", "requires_los"]
const TRANSITION_KEYS := ["sequence", "kind", "tick", "source_id", "origin_skill_id", "owner_id", "link_id", "controller_id", "recipient_id", "pulse_id", "source_raw", "fraction_ppm", "donor_raw", "donor_restored", "donor_overheal", "recipient_raw", "recipient_restored", "recipient_overheal", "payer_id", "paid_stamina", "cancellation_reason"]
const AMOUNTS := ["source_raw", "fraction_ppm", "donor_raw", "donor_restored", "donor_overheal", "recipient_raw", "recipient_restored", "recipient_overheal", "paid_stamina"]

func _fail(message: String) -> Dictionary:
	return {"ok": false, "error": message}

func _keys(value: Variant, expected: Array) -> bool:
	if not value is Dictionary or value.size() != expected.size():
		return false
	for key in expected:
		if not value.has(key):
			return false
	return true

func _text(value: Variant, limit: int = 160) -> bool:
	if not value is String or value.is_empty() or value != value.strip_edges() or value.length() > limit:
		return false
	for index in value.length():
		var code: int = value.unicode_at(index)
		if code < 32 or code >= 127 and code <= 159:
			return false
	return true

func _integer(value: Variant, minimum: int = 0, maximum: int = MAX_INTEGER) -> bool:
	# Godot JSON numbers are floats. Accept finite, integral, safe numeric values;
	# reject booleans, fractional numbers and strings without rounding or repair.
	if typeof(value) != TYPE_INT and typeof(value) != TYPE_FLOAT:
		return false
	return is_finite(float(value)) and float(value) == floor(float(value)) and value >= minimum and value <= maximum

func load_file(path: String) -> Dictionary:
	var file := FileAccess.open(path, FileAccess.READ)
	if file == null:
		return _fail("Cannot open experimental fixture")
	if file.get_length() > 67108864:
		return _fail("Experimental fixture exceeds 64 MiB")
	var parser := JSON.new()
	if parser.parse(file.get_as_text()) != OK:
		return _fail("Invalid JSON: " + parser.get_error_message())
	return validate_bundle(parser.data)

func validate_bundle(raw: Variant) -> Dictionary:
	if not _keys(raw, ["bundle_version", "fixture_experiment", "cases"]):
		return _fail("Invalid fixture bundle fields")
	if raw.bundle_version != "hp_link_presentation_cases_v1" or raw.fixture_experiment != MARKER:
		return _fail("Unsupported experimental bundle")
	if not raw.cases is Array or raw.cases.is_empty() or raw.cases.size() > 64:
		return _fail("Invalid fixture cases")
	var cases: Array[Dictionary] = []
	var ids := {}
	for item in raw.cases:
		var result := validate_case(item)
		if not result.ok:
			return result
		if ids.has(item.case_id):
			return _fail("Duplicate case identity")
		ids[item.case_id] = true
		cases.append(result.fixture)
	return {"ok": true, "error": "", "cases": cases}

func _actors(raw: Variant, original: Dictionary = {}) -> Dictionary:
	if not raw is Array or raw.is_empty() or raw.size() > 128:
		return _fail("Invalid actor array")
	var actors := {}
	var previous := ""
	for actor in raw:
		if not _keys(actor, ACTOR_KEYS):
			return _fail("Invalid actor fields")
		for key in ["id", "label", "team_id"]:
			if not _text(actor[key]):
				return _fail("Invalid actor " + key)
		if actor.id <= previous or typeof(actor.present) != TYPE_BOOL:
			return _fail("Actors must have unique sorted identities and boolean presence")
		previous = actor.id
		for key in ["hp", "max_hp", "stamina", "max_stamina"]:
			if not _integer(actor[key]):
				return _fail("Invalid actor resource " + key)
		if actor.max_hp < 1 or actor.hp > actor.max_hp or actor.stamina > actor.max_stamina:
			return _fail("Actor resource outside bounds")
		if not actor.position_cm is Array or actor.position_cm.size() != 3:
			return _fail("Invalid actor position")
		for coordinate in actor.position_cm:
			if not _integer(coordinate, -MAX_INTEGER):
				return _fail("Invalid actor coordinate")
		if not original.is_empty():
			if not original.has(actor.id):
				return _fail("Actor set changed")
			for key in ["label", "max_hp", "max_stamina"]:
				if actor[key] != original[actor.id][key]:
					return _fail("Immutable actor presentation changed")
		actors[actor.id] = actor
	if not original.is_empty() and actors.size() != original.size():
		return _fail("Incomplete actor snapshot")
	return {"ok": true, "error": "", "actors": actors}

func _source(raw: Variant, actors: Dictionary) -> bool:
	if not _keys(raw, SOURCE_KEYS):
		return false
	if not _text(raw.source_id) or not _text(raw.owner_id) or not actors.has(raw.owner_id):
		return false
	for key in ["origin_skill_id", "budget_hp", "interval_ticks"]:
		if not _integer(raw[key], 1):
			return false
	for key in ["activation_tick", "first_due_tick", "expiry_tick"]:
		if not _integer(raw[key]):
			return false
	return raw.activation_tick <= raw.first_due_tick and raw.first_due_tick < raw.expiry_tick

func _link(raw: Variant, source: Dictionary, actors: Dictionary) -> bool:
	if not _keys(raw, LINK_KEYS):
		return false
	for key in ["link_id", "source_id", "controller_id", "recipient_id"]:
		if not _text(raw[key]):
			return false
	if raw.source_id != source.source_id or not actors.has(raw.controller_id) or not actors.has(raw.recipient_id):
		return false
	if raw.controller_id == raw.recipient_id or raw.controller_id == source.owner_id or raw.recipient_id == source.owner_id:
		return false
	if not _integer(raw.fraction_ppm, 0, 1000000) or typeof(raw.requires_los) != TYPE_BOOL:
		return false
	for key in ["upkeep_stamina", "activation_tick", "expiry_tick", "source_controller_range_cm", "controller_recipient_range_cm"]:
		if not _integer(raw[key]):
			return false
	return raw.activation_tick < raw.expiry_tick and raw.activation_tick >= source.activation_tick and raw.expiry_tick <= source.expiry_tick

func _transition(raw: Variant) -> bool:
	if not _keys(raw, TRANSITION_KEYS):
		return false
	for key in ["sequence", "tick"] + AMOUNTS:
		if not _integer(raw[key]):
			return false
	if not _integer(raw.origin_skill_id, 1) or raw.fraction_ppm > 1000000:
		return false
	for key in ["source_id", "owner_id"]:
		if not _text(raw[key]):
			return false
	for key in ["link_id", "controller_id", "recipient_id", "payer_id"]:
		if raw[key] != null and not _text(raw[key]):
			return false
	if raw.pulse_id != null and not _text(raw.pulse_id, 384):
		return false
	if not raw.kind is String or not TYPES.has(raw.kind):
		return false
	return raw.cancellation_reason == null or (raw.cancellation_reason is String and REASONS.has(raw.cancellation_reason))

func _timestamp(tick: int, rate: int) -> int:
	@warning_ignore("integer_division")
	var whole: int = tick / rate
	if whole > 9007199254740:
		return -1
	@warning_ignore("integer_division")
	return whole * 1000 + ((tick % rate) * 1000) / rate

func _recipient_allocation(budget: int, fraction: int) -> int:
	# Split the multiplication so every intermediate remains an exact int64.
	@warning_ignore("integer_division")
	return (budget / 1000000) * fraction + ((budget % 1000000) * fraction) / 1000000

func validate_case(raw: Variant) -> Dictionary:
	if not _keys(raw, CASE_KEYS):
		return _fail("Invalid presentation fields")
	if raw.projection_version != "hp_link_presentation_v1" or raw.source_contract_version != "hp_link_events_v1" or raw.fixture_experiment != MARKER:
		return _fail("Unsupported experimental presentation version or marker")
	for key in ["case_id", "label", "battle_uuid"]:
		if not _text(raw[key]):
			return _fail("Invalid " + key)
	if typeof(raw.complete_history) != TYPE_BOOL or not raw.complete_history:
		return _fail("Complete experimental history is required")
	if not _integer(raw.tick_rate, 1) or not _integer(raw.start_tick) or not _integer(raw.end_tick) or raw.start_tick > raw.end_tick:
		return _fail("Invalid presentation clock")
	if not raw.required_event_types is Array or raw.required_event_types != TYPES.values():
		return _fail("Unsupported required event types")
	if not raw.events is Array or not _integer(raw.event_count, 1, 100000) or raw.event_count != raw.events.size():
		return _fail("Incomplete or excessive experimental event history")
	var actor_result := _actors(raw.initial_actors)
	if not actor_result.ok:
		return actor_result
	var original: Dictionary = actor_result.actors
	var previous_actors: Dictionary = original
	var sources := {}
	var links := {}
	var role_ids := {}
	var active_links := {}
	var last_cancellation := {}
	var pending := {}
	var previous_seq: int = -1
	var previous_tick: int = -1
	for index in raw.events.size():
		var event: Variant = raw.events[index]
		if not _keys(event, EVENT_KEYS) or not _transition(event.transition):
			return _fail("Malformed event or transition at " + str(index))
		var record: Dictionary = event.transition
		if event.fixture_experiment != MARKER or event.battle_uuid != raw.battle_uuid or typeof(event.required) != TYPE_BOOL or not event.required:
			return _fail("Invalid required experimental envelope")
		if not event.event_type is String or event.event_type != TYPES[record.kind]:
			return _fail("Unknown or contradictory required event type")
		for key in ["seq", "tick", "time_ms"]:
			if not _integer(event[key]):
				return _fail("Invalid event clock")
		if not event.phase is String or not ["ENGAGEMENT", "MID_FIGHT", "FATIGUE", "ENDED"].has(event.phase):
			return _fail("Invalid event phase")
		if event.seq < previous_seq or event.tick < previous_tick or event.tick < raw.start_tick or event.tick > raw.end_tick or record.sequence != index or record.tick != event.tick:
			return _fail("Impossible event ordering")
		var event_id := "%s:hp-link:%d:%d" % [raw.battle_uuid, int(event.seq), index]
		if not _text(event.event_id, 384) or event.event_id != event_id or event.time_ms != _timestamp(int(event.tick), int(raw.tick_rate)):
			return _fail("Invalid event identity or timestamp")
		var same_tick: bool = int(event.tick) == previous_tick
		previous_seq = int(event.seq)
		previous_tick = int(event.tick)
		if not _source(event.source, original) or (event.link != null and not _link(event.link, event.source, original)):
			return _fail("Invalid source or redirect specification")
		var source: Dictionary = event.source
		var link: Variant = event.link
		var sid: String = source.source_id
		role_ids[source.owner_id] = true
		if link != null:
			role_ids[link.controller_id] = true
			role_ids[link.recipient_id] = true
		if record.source_id != sid or record.owner_id != source.owner_id or record.origin_skill_id != source.origin_skill_id:
			return _fail("Contradictory source attribution")
		if record.link_id != (link.link_id if link != null else null) or record.controller_id != (link.controller_id if link != null else null) or record.recipient_id != (link.recipient_id if link != null else null):
			return _fail("Contradictory redirect attribution")
		actor_result = _actors(event.actors_after, original)
		if not actor_result.ok:
			return actor_result
		var actors: Dictionary = actor_result.actors
		if same_tick:
			for actor_id in actors:
				for key in ["team_id", "position_cm", "present"]:
					if actors[actor_id][key] != previous_actors[actor_id][key]:
						return _fail("Actor metadata contradicts the complete boundary snapshot")
		for active_source in sources.values():
			if active_source.active and active_source.spec.expiry_tick < event.tick:
				return _fail("Missing source expiration boundary")
		for active_link in links.values():
			if active_link.active and active_link.spec.expiry_tick < event.tick:
				return _fail("Missing redirect expiration boundary")
		if not pending.is_empty() and (record.kind != "link_cancelled" or link == null or not pending.has(link.link_id)):
			return _fail("Missing dependent redirect termination")
		if record.kind != "source_created" and (not sources.has(sid) or sources[sid].spec != source):
			return _fail("Unknown or changed source identity")
		if record.kind != "pulse":
			for key in AMOUNTS:
				if record[key] != 0:
					return _fail("Lifecycle transition has pulse amounts")
			if record.pulse_id != null or record.payer_id != null:
				return _fail("Lifecycle transition has pulse or payer")
		var terminal: bool = record.kind == "link_cancelled" or record.kind == "source_ended"
		if terminal == (record.cancellation_reason == null):
			return _fail("Missing or unexpected terminal reason")
		# This isolated projection excludes unrelated resource changes. Compare
		# absolute display snapshots with the declared transition; this is structural
		# conservation, not skill authorization or independent payment-ledger proof.
		for actor_id in actors:
			var restored: int = 0
			var spent: int = 0
			if record.kind == "pulse":
				if actor_id == source.owner_id:
					restored = int(record.donor_restored)
				elif link != null and actor_id == link.recipient_id:
					restored = int(record.recipient_restored)
				if actor_id == record.payer_id:
					spent = int(record.paid_stamina)
			var before: Dictionary = previous_actors[actor_id]
			var after: Dictionary = actors[actor_id]
			if restored > int(before.max_hp) - int(before.hp) or spent > int(before.stamina) or int(after.hp) != int(before.hp) + restored or int(after.stamina) != int(before.stamina) - spent:
				return _fail("Absolute actor resources contradict transition history")
		match record.kind:
			"source_created":
				if sources.has(sid) or link != null or event.tick != source.activation_tick or not actors[source.owner_id].present or actors[source.owner_id].hp <= 0:
					return _fail("Contradictory source creation")
				sources[sid] = {"spec": source, "active": true, "next_due": int(source.first_due_tick)}
			"link_created":
				if link == null or not sources[sid].active or links.has(link.link_id) or active_links.has(sid) or event.tick != link.activation_tick:
					return _fail("Contradictory redirect creation")
				# Fixture commands precede automatic invalidation at each boundary.
				# Only an explicit cancellation can free the slot for a same-tick command.
				if last_cancellation.has(sid) and last_cancellation[sid].tick == event.tick and last_cancellation[sid].reason != "explicit_cancel":
					return _fail("Successor cannot precede automatic cancellation at its boundary")
				for actor_id in [source.owner_id, link.controller_id, link.recipient_id]:
					if not actors[actor_id].present or actors[actor_id].hp <= 0 or actors[actor_id].team_id != actors[source.owner_id].team_id:
						return _fail("Redirect creation has visibly ineligible actors")
				links[link.link_id] = {"spec": link, "active": true}
				active_links[sid] = link.link_id
			"link_cancelled":
				if link == null or not links.has(link.link_id) or not links[link.link_id].active or links[link.link_id].spec != link:
					return _fail("Termination of unknown or inactive redirect")
				if pending.has(link.link_id):
					var cause: Dictionary = pending[link.link_id]
					if event.tick != cause.tick or event.seq != cause.seq or record.cancellation_reason != cause.reason:
						return _fail("Contradictory dependent termination")
					pending.erase(link.link_id)
				elif not sources[sid].active or SOURCE_REASONS.has(record.cancellation_reason):
					return _fail("Redirect lacks matching source termination")
				if record.cancellation_reason == "link_expired" and event.tick != link.expiry_tick:
					return _fail("Redirect expiration differs from complete boundary history")
				for role in ["controller", "recipient"]:
					var actor: Dictionary = actors[link[role + "_id"]]
					if record.cancellation_reason == role + "_missing" and actor.present:
						return _fail("Missing actor reason contradicts visible presence")
					if record.cancellation_reason == role + "_dead" and actor.hp != 0:
						return _fail("Dead actor reason contradicts visible HP")
				if record.cancellation_reason == "insufficient_stamina" and actors[link.controller_id].stamina >= link.upkeep_stamina:
					return _fail("Insufficient upkeep reason contradicts displayed stamina")
				if record.cancellation_reason == "team_changed" and actors[source.owner_id].team_id == actors[link.controller_id].team_id and actors[source.owner_id].team_id == actors[link.recipient_id].team_id:
					return _fail("Team change reason contradicts visible teams")
				links[link.link_id].active = false
				active_links.erase(sid)
				last_cancellation[sid] = {"tick": event.tick, "reason": record.cancellation_reason}
			"source_ended":
				if not sources[sid].active or link != null or not SOURCE_REASONS.has(record.cancellation_reason) or sources[sid].next_due < event.tick and sources[sid].next_due < source.expiry_tick:
					return _fail("Contradictory source termination or missing pulse history")
				if record.cancellation_reason == "source_expired" and event.tick != source.expiry_tick:
					return _fail("Source expiration differs from complete boundary history")
				if record.cancellation_reason == "source_dead" and actors[source.owner_id].hp != 0:
					return _fail("Dead source reason contradicts visible HP")
				sources[sid].active = false
				if active_links.has(sid):
					pending[active_links[sid]] = {"tick": event.tick, "seq": event.seq, "reason": record.cancellation_reason}
			"pulse":
				if not sources[sid].active or event.tick != sources[sid].next_due or event.tick >= source.expiry_tick:
					return _fail("Unscheduled, missing, or post-terminal pulse")
				var expected_link: Variant = active_links.get(sid)
				if record.link_id != expected_link or (link != null and (links[link.link_id].spec != link or event.tick >= link.expiry_tick)):
					return _fail("Pulse uses a missing, stale, or inactive redirect")
				var roles: Array = [source.owner_id]
				if link != null:
					roles.append_array([link.controller_id, link.recipient_id])
				for actor_id in roles:
					if not actors[actor_id].present or previous_actors[actor_id].hp <= 0 or actors[actor_id].team_id != actors[source.owner_id].team_id:
						return _fail("Pulse has visibly ineligible participants")
				var fraction: int = int(link.fraction_ppm) if link != null else 0
				var recipient: int = _recipient_allocation(int(source.budget_hp), fraction)
				if record.pulse_id != "%s@%d" % [sid, int(event.tick)] or record.source_raw != source.budget_hp or record.fraction_ppm != fraction or record.recipient_raw != recipient or record.donor_raw != source.budget_hp - recipient:
					return _fail("Contradictory pulse allocation or identity")
				if record.donor_restored > record.donor_raw or record.donor_overheal > record.donor_raw or record.recipient_restored > record.recipient_raw or record.recipient_overheal > record.recipient_raw or int(record.donor_restored) + int(record.donor_overheal) != int(record.donor_raw) or int(record.recipient_restored) + int(record.recipient_overheal) != int(record.recipient_raw):
					return _fail("Restoration and overheal do not conserve allocation")
				if record.payer_id != (link.controller_id if link != null else null) or record.paid_stamina != (link.upkeep_stamina if link != null else 0):
					return _fail("Contradictory displayed payer or upkeep")
				var donor_before: Dictionary = previous_actors[source.owner_id]
				if int(record.donor_restored) != mini(int(record.donor_raw), int(donor_before.max_hp) - int(donor_before.hp)):
					return _fail("Donor restoration contradicts visible missing HP")
				if link != null:
					var recipient_before: Dictionary = previous_actors[link.recipient_id]
					if int(record.recipient_restored) != mini(int(record.recipient_raw), int(recipient_before.max_hp) - int(recipient_before.hp)):
						return _fail("Recipient restoration contradicts visible missing HP")
				if sources[sid].next_due > MAX_INTEGER - int(source.interval_ticks):
					sources[sid].next_due = MAX_INTEGER
				else:
					sources[sid].next_due += int(source.interval_ticks)
		previous_actors = actors
	if not pending.is_empty():
		return _fail("Incomplete dependent termination history")
	if role_ids.size() != original.size():
		return _fail("Actor snapshot includes identities outside the complete role history")
	for sid in sources:
		var state: Dictionary = sources[sid]
		if state.active:
			return _fail("Presentation must include complete terminal source history")
	for lid in links:
		if links[lid].active:
			return _fail("Presentation must include complete terminal redirect history")
	return {"ok": true, "error": "", "fixture": raw.duplicate(true)}
