extends RefCounted
## Local structural compatibility, not cryptographic authenticity or authorization.
## The server validates its retained live capture. This consumer checks the exact
## supported projection and independently derives action policy from original rows.

const Hp = preload("res://HpLinkFixture.gd")
const VERSION := "hp_link_encounter_presentation_v1"
const POLICY := "action_visual_policy_v1"
const MAX_SAFE: int = 9007199254740991
const PACKET_KEYS := ["contract_version", "hp_link_contract_version", "fixture_experiment", "case_id", "label", "battle_uuid", "tick_rate", "start_tick", "end_tick", "complete_history", "visual_policy_version", "initial_actors", "ordinary_events", "hp_link_events", "frames", "actions", "ordering", "provenance", "limitations"]
const ACTOR_KEYS := ["id", "label", "team_id", "position_cm", "facing_deg", "hp", "max_hp", "stamina", "max_stamina", "present"]
const EVENT_KEYS := ["schema_version", "battle_uuid", "seq", "tick", "time_ms", "phase", "event_type", "actor_combatant_id", "target_ids", "position_x_cm", "position_z_cm", "facing_deg", "importance", "cinematic_tags", "presentation_hints", "payload"]
const HP_KEYS := ["fixture_experiment", "battle_uuid", "event_id", "required", "event_type", "seq", "tick", "time_ms", "phase", "transition", "source", "link"]
const ACTION_KEYS := ["battle_uuid", "instance_id", "actor_id", "action_type", "animation_hint", "start_tick", "start_seq", "end_tick", "timing_basis", "authoritative_timing", "completion_reason", "end_event_seq", "interrupted_action_id", "provenance_seqs"]
const TIMING_KEYS := ["startup_ticks", "active_ticks", "recovery_ticks", "active_tick", "recovery_until_tick", "attack_interval_ticks", "effective_attack_interval_ticks", "cast_time_ticks", "cast_duration_ms", "duration_ms", "movement_duration_ms", "hit_stagger_ticks", "hit_stagger_until_tick", "downed_until_tick", "knockdown_recovery_until_tick", "get_up_ticks"]
const EVENT_TYPES := "BATTLE_PREPARED BATTLE_STARTED PHASE_CHANGED SPAWN TARGET_LOCKED TARGET_SPOTTED TARGET_REVEALED TARGET_LOST SEARCH_POINT_SELECTED SEARCH_POINT_REACHED DECISION_BLOCKED RETREAT_ENTER RETREAT_EXIT COUNTER_WINDOW_OPEN COUNTER_WINDOW_OPENED COUNTER_WINDOW_CLOSE COUNTER_ATTACK_START COUNTER_ATTACK COUNTER_MISS COUNTER_DODGE COUNTER_DAMAGE MOVE STOP TERRAIN_ENTERED TERRAIN_EXITED HAZARD_DAMAGE ATTACK_START BASIC_ATTACK_START ATTACK MISS DODGE SKILL_CAST_START SKILL_CAST_COMMIT SKILL_CAST_END SKILL_INTERRUPTED SKILL_FAILED PROJECTILE_SPAWNED PROJECTILE_IMPACT PROJECTILE_BLOCKED GUARD_ENTER GUARD_EXIT BLOCK PERFECT_BLOCK PARRY_START PARRY PARRY_FAILED POSTURE_DAMAGE POSTURE_RECOVERED GUARD_BREAK ATTACK_CANCELLED KNOCKDOWN DOWNED GET_UP_START GET_UP_COMPLETE WALL_IMPACT HIT_REACTION TRAUMA_CHANGED INJURY_APPLIED INJURY_WORSENED DAMAGE HEAL STAMINA_SPENT STAMINA_RESTORED STAMINA_EXHAUSTED STAMINA_RECOVERED COOLDOWN_STARTED COOLDOWN_READY BUFF_APPLIED BUFF_REFRESHED BUFF_EXPIRED DEBUFF_APPLIED DEBUFF_REFRESHED DEBUFF_EXPIRED CONTROL_APPLIED CONTROL_REFRESHED CONTROL_EXPIRED DEATH KILL CHECKPOINT_WRITTEN BATTLE_ENDED EFFECTIVE_COMBAT_STATS"
const PHASES := ["ENGAGEMENT", "MID_FIGHT", "FATIGUE", "ENDED"]
var _hp = Hp.new()
var _projection_error := ""

func _fail(message: String) -> Dictionary:
	return {"ok": false, "error": message}

func _keys(value: Variant, keys: Array) -> bool:
	return _hp._keys(value, keys)

func _integer(value: Variant, minimum: int = 0, maximum: int = MAX_SAFE) -> bool:
	return _hp._integer(value, minimum, maximum)

func _number(value: Variant, minimum: float = 0.0) -> bool:
	return (typeof(value) == TYPE_INT or typeof(value) == TYPE_FLOAT) and is_finite(float(value)) and value >= minimum and value <= MAX_SAFE

func _text(value: Variant, limit: int = 384) -> bool:
	return _hp._text(value, limit)

func _same_json(a: Variant, b: Variant) -> bool:
	# Godot nested Array/Dictionary equality distinguishes parsed float from int.
	# Numeric JSON equivalence is intentional; bool is never a numeric value.
	if (typeof(a) == TYPE_INT or typeof(a) == TYPE_FLOAT) and (typeof(b) == TYPE_INT or typeof(b) == TYPE_FLOAT):
		return a == b
	if typeof(a) != typeof(b): return false
	if a is Dictionary:
		if a.size() != b.size(): return false
		for key in a:
			if not b.has(key) or not _same_json(a[key], b[key]): return false
		return true
	if a is Array:
		if a.size() != b.size(): return false
		for index in a.size():
			if not _same_json(a[index], b[index]): return false
		return true
	return a == b

func _json_value(value: Variant, depth: int = 0) -> bool:
	if depth > 32:
		return false
	match typeof(value):
		TYPE_NIL, TYPE_BOOL, TYPE_STRING:
			return true
		TYPE_INT, TYPE_FLOAT:
			return _number(value, -MAX_SAFE)
		TYPE_ARRAY:
			if value.size() > 100000:
				return false
			for item in value:
				if not _json_value(item, depth + 1):
					return false
			return true
		TYPE_DICTIONARY:
			if value.size() > 10000:
				return false
			for key in value:
				if not key is String or not _json_value(value[key], depth + 1):
					return false
			return true
	return false

func load_file(path: String) -> Dictionary:
	var file := FileAccess.open(path, FileAccess.READ)
	if file == null or file.get_length() > 67108864:
		return _fail("Recording unavailable or larger than 64 MiB")
	var parser := JSON.new()
	if parser.parse(file.get_as_text()) != OK:
		return _fail("Invalid recording JSON: " + parser.get_error_message())
	return validate_recording(parser.data)

func _actors(value: Variant, original: Dictionary = {}) -> Dictionary:
	if not value is Array or value.is_empty() or value.size() > 128:
		return _fail("Invalid actor roster")
	var actors := {}
	var previous := ""
	for row in value:
		if not _keys(row, ACTOR_KEYS):
			return _fail("Invalid actor fields")
		for key in ["id", "label", "team_id"]:
			if not _text(row[key]):
				return _fail("Invalid actor identity")
		if row.id <= previous or typeof(row.present) != TYPE_BOOL or not row.present:
			return _fail("Actor roster must be sorted, unique and retained")
		previous = row.id
		if not _integer(row.hp) or not _integer(row.max_hp, 1) or row.hp > row.max_hp or not _number(row.stamina) or not _number(row.max_stamina, 1) or row.stamina > row.max_stamina:
			return _fail("Invalid absolute actor resources")
		if not _number(row.facing_deg, -MAX_SAFE) or not row.position_cm is Array or row.position_cm.size() != 3:
			return _fail("Invalid actor transform")
		for coordinate in row.position_cm:
			if not _integer(coordinate, -MAX_SAFE):
				return _fail("Invalid actor coordinate")
		if row.position_cm[1] != 0:
			return _fail("Unsupported server ground plane")
		if not original.is_empty():
			if not original.has(row.id):
				return _fail("Actor identity added after initial state")
			for key in ["label", "team_id", "max_hp", "max_stamina"]:
				if row[key] != original[row.id][key]:
					return _fail("Immutable actor identity or capacity changed")
		actors[row.id] = row
	if not original.is_empty() and actors.size() != original.size():
		return _fail("Incomplete actor frame")
	return {"ok": true, "actors": actors}

func validate_recording(raw: Variant) -> Dictionary:
	if not _keys(raw, PACKET_KEYS):
		return _fail("Unsupported recording fields")
	if raw.contract_version != VERSION or raw.hp_link_contract_version != "hp_link_events_v1" or raw.visual_policy_version != POLICY or raw.fixture_experiment != Hp.MARKER:
		return _fail("Unsupported recording, HP contract, visual policy or marker")
	for key in ["case_id", "label", "battle_uuid"]:
		if not _text(raw[key]):
			return _fail("Invalid recording identity")
	if typeof(raw.complete_history) != TYPE_BOOL or not raw.complete_history or not _integer(raw.start_tick, 0, 0) or not _integer(raw.end_tick, 0, 100000) or not _integer(raw.tick_rate, 1, 1000):
		return _fail("Invalid or incomplete bounded recording clock")
	for key in ["ordinary_events", "hp_link_events", "frames", "actions", "ordering"]:
		if not raw[key] is Array or raw[key].size() > 200000:
			return _fail("Invalid recording array " + key)
	if raw.ordinary_events.is_empty() or raw.hp_link_events.is_empty():
		return _fail("Both original event streams are required")
	if not _keys(raw.provenance, ["producer", "capture", "ordinary_sha256", "hp_link_sha256"]) or raw.provenance.producer != "CombatV2SimulationKernel" or raw.provenance.capture != "post_tick_observer_v1":
		return _fail("Unsupported declared capture provenance")
	for key in ["ordinary_sha256", "hp_link_sha256"]:
		var digest: Variant = raw.provenance[key]
		if not digest is String or digest.length() != 64:
			return _fail("Invalid provenance digest")
		for character in digest:
			if not "0123456789abcdef".contains(character):
				return _fail("Invalid provenance digest encoding")
	if not raw.limitations is Array or raw.limitations.is_empty() or raw.limitations.size() > 32:
		return _fail("Recording limitations are required")
	for limitation in raw.limitations:
		if not _text(limitation, 1024):
			return _fail("Invalid recording limitation")
	var result: Dictionary = _actors(raw.initial_actors)
	if not result.ok:
		return result
	var original: Dictionary = result.actors
	var previous_tick := -1
	var known: PackedStringArray = EVENT_TYPES.split(" ")
	for index in raw.ordinary_events.size():
		var event: Variant = raw.ordinary_events[index]
		if not _keys(event, EVENT_KEYS):
			return _fail("Unsupported ordinary event fields")
		if not _integer(event.schema_version, 1, 2) or event.battle_uuid != raw.battle_uuid or not _integer(event.seq, index, index) or not _integer(event.tick, 0, int(raw.end_tick)) or event.tick < previous_tick or not _integer(event.time_ms) or event.time_ms != _hp._timestamp(int(event.tick), int(raw.tick_rate)):
			return _fail("Ordinary event identity, sequence or clock mismatch")
		previous_tick = int(event.tick)
		if not event.event_type is String or not known.has(event.event_type) or not event.phase is String or not PHASES.has(event.phase) or not _integer(event.importance):
			return _fail("Unsupported ordinary event type or phase")
		if event.actor_combatant_id != null and (not _text(event.actor_combatant_id) or not original.has(event.actor_combatant_id)):
			return _fail("Unknown ordinary actor")
		if not event.target_ids is Array or event.target_ids.size() > original.size():
			return _fail("Invalid ordinary targets")
		var targets := {}
		for target in event.target_ids:
			if not _text(target) or not original.has(target) or targets.has(target):
				return _fail("Unknown or duplicate ordinary target")
			targets[target] = true
		for key in ["position_x_cm", "position_z_cm", "facing_deg"]:
			if event[key] != null and not _integer(event[key], -MAX_SAFE):
				return _fail("Invalid ordinary transform")
		if not event.cinematic_tags is Array or event.cinematic_tags.size() > 128 or not event.presentation_hints is Dictionary or not event.payload is Dictionary or not _json_value(event.payload) or not _json_value(event.presentation_hints):
			return _fail("Malformed ordinary payload")
		for tag in event.cinematic_tags:
			if not _text(tag):
				return _fail("Malformed cinematic tag")
		for timing in TIMING_KEYS:
			if event.payload.has(timing) and not _integer(event.payload[timing]):
				return _fail("Malformed authoritative timing value")
		if event.payload.has("interrupts_cast") and typeof(event.payload.interrupts_cast) != TYPE_BOOL:
			return _fail("Malformed gameplay interruption flag")
		if event.payload.get("attack_seq") != null and not _integer(event.payload.attack_seq):
			return _fail("Malformed action correlation sequence")
	if raw.ordinary_events.back().event_type != "BATTLE_ENDED" or raw.ordinary_events.back().tick != raw.end_tick:
		return _fail("Missing terminal ordinary boundary")
	result = _validate_hp(raw, original)
	if not result.ok:
		return result
	result = _validate_hp_ledger(raw, original)
	if not result.ok:
		return result
	var expected_order: Array = []
	for index in raw.ordinary_events.size():
		expected_order.append({"kind": "ordinary", "index": index, "seq": index, "subsequence": 0})
	for index in raw.hp_link_events.size():
		expected_order.append({"kind": "hp_link", "index": index, "seq": int(raw.hp_link_events[index].seq), "subsequence": index})
	expected_order.sort_custom(func(a: Dictionary, b: Dictionary) -> bool:
		if a.seq != b.seq: return a.seq < b.seq
		if a.kind != b.kind: return a.kind == "hp_link"
		return a.subsequence < b.subsequence)
	for entry in raw.ordering:
		if not _keys(entry, ["kind", "index", "seq", "subsequence"]) or not entry.kind is String or not _integer(entry.index) or not _integer(entry.seq) or not _integer(entry.subsequence):
			return _fail("Malformed merged ordering entry")
	if not _same_json(raw.ordering, expected_order):
		return _fail("Merged ordering omits, duplicates or reorders an original event")
	previous_tick = -1
	for entry in expected_order:
		var event: Dictionary = raw.ordinary_events[entry.index] if entry.kind == "ordinary" else raw.hp_link_events[entry.index]
		if event.tick < previous_tick:
			return _fail("Merged event clock runs backwards")
		previous_tick = int(event.tick)
	if raw.frames.size() != int(raw.end_tick) + 1:
		return _fail("Missing completed frame boundary")
	var ordinary_cursor := 0
	var hp_cursor := 0
	var absolute_hp := {}
	for id in original:
		absolute_hp[id] = original[id].hp
	for index in raw.frames.size():
		var frame: Variant = raw.frames[index]
		if not _keys(frame, ["tick", "boundary", "ordinary_seq_after", "hp_transition_count", "actors"]) or not _integer(frame.tick, index, index) or frame.boundary != ("terminal" if index == raw.frames.size() - 1 else "tick") or not _integer(frame.ordinary_seq_after) or not _integer(frame.hp_transition_count):
			return _fail("Invalid frame boundary")
		while ordinary_cursor < raw.ordinary_events.size() and raw.ordinary_events[ordinary_cursor].tick <= index:
			if not _observe_absolute_hp(raw.ordinary_events[ordinary_cursor], absolute_hp, original):
				return _fail("Malformed or contradictory original absolute HP evidence")
			ordinary_cursor += 1
		while hp_cursor < raw.hp_link_events.size() and raw.hp_link_events[hp_cursor].tick <= index:
			hp_cursor += 1
		if frame.ordinary_seq_after != ordinary_cursor or frame.hp_transition_count != hp_cursor:
			return _fail("Frame cursors contradict original event prefixes")
		result = _actors(frame.actors, original)
		if not result.ok:
			return result
		for actor in frame.actors:
			if actor.hp != absolute_hp[actor.id]:
				return _fail("Completed actor HP differs from original absolute resource evidence")
	for action in raw.actions:
		if not _keys(action, ACTION_KEYS):
			return _fail("Malformed action projection")
		for key in ["battle_uuid", "instance_id", "actor_id", "action_type", "animation_hint", "timing_basis", "completion_reason"]:
			if not _text(action[key]):
				return _fail("Invalid action text field")
		for key in ["start_tick", "start_seq", "end_tick"]:
			if not _integer(action[key]):
				return _fail("Invalid action timing")
		if action.end_event_seq != null and not _integer(action.end_event_seq):
			return _fail("Invalid action completion provenance")
		if action.interrupted_action_id != null and not _text(action.interrupted_action_id):
			return _fail("Invalid interrupted action identity")
		if not action.authoritative_timing is Dictionary or not action.provenance_seqs is Array:
			return _fail("Invalid action provenance container")
		for value in action.authoritative_timing.values():
			if not _integer(value):
				return _fail("Invalid projected authoritative timing")
		for value in action.provenance_seqs:
			if not _integer(value):
				return _fail("Invalid action provenance sequence")
	var expected_actions: Array = _derive_actions(raw)
	if not _projection_error.is_empty():
		return _fail(_projection_error)
	if not _same_json(raw.actions, expected_actions):
		return _fail("Action identity, timing, lifecycle or provenance contradicts original events and visual policy")
	return {"ok": true, "error": "", "recording": raw.duplicate(true)}

func _observe_absolute_hp(event: Dictionary, hp_values: Dictionary, actors: Dictionary) -> bool:
	var kind: String = event.event_type
	if kind not in ["HEAL", "DAMAGE", "COUNTER_DAMAGE", "HAZARD_DAMAGE", "DEATH"]:
		return true
	var target: Variant = event.actor_combatant_id if kind == "DEATH" else event.payload.get("target_id")
	if target == null and event.target_ids.size() == 1:
		target = event.target_ids[0]
	if not _text(target) or not actors.has(target):
		return false
	var after: Variant = event.payload.get("resulting_hp") if kind == "HEAL" else event.payload.get("remaining_hp")
	if not _integer(after, 0, int(actors[target].max_hp)):
		return false
	if kind == "DEATH" and after != 0:
		return false
	if kind == "HEAL" and event.payload.get("source_kind") == "hp_link_fixture":
		var payload: Dictionary = event.payload
		if not _integer(payload.get("amount")) or not _integer(payload.get("raw_amount")) or payload.amount != mini(int(payload.raw_amount), int(actors[target].max_hp) - int(hp_values[target])) or after != hp_values[target] + payload.amount:
			return false
	hp_values[target] = after
	return true

func _validate_hp_ledger(raw: Dictionary, actors: Dictionary) -> Dictionary:
	# Structural agreement with original rows, not authentication of detached data.
	# Actual fractional stamina frames remain untouched: only the already emitted
	# HP-link debit's before/after relation is checked, never replayed into actors.
	var resources := {}
	for event in raw.ordinary_events:
		var payload: Dictionary = event.payload
		if not ((event.event_type == "HEAL" and payload.get("source_kind") == "hp_link_fixture") or (event.event_type == "STAMINA_SPENT" and payload.get("reason") == "hp_link_upkeep")):
			continue
		if payload.get("fixture_experiment") != Hp.MARKER or not _text(payload.get("pulse_id")):
			return _fail("HP resource row lost experimental identity")
		if not resources.has(payload.pulse_id): resources[payload.pulse_id] = []
		resources[payload.pulse_id].append(event)
	var consumed := {}
	var previous_anchor := -1
	for event in raw.hp_link_events:
		var row: Dictionary = event.transition
		if row.kind == "pulse":
			var evidence: Array = resources.get(row.pulse_id, [])
			var heals: Array = []
			var payments: Array = []
			for item in evidence:
				if item.tick != event.tick or item.seq < previous_anchor or item.seq >= event.seq:
					return _fail("HP resource evidence lies outside its completed pulse anchor")
				if item.event_type == "HEAL": heals.append(item)
				else: payments.append(item)
			var expected: Array = [[row.owner_id, row.donor_raw, row.donor_restored, row.donor_overheal]]
			if event.link != null: expected.append([row.recipient_id, row.recipient_raw, row.recipient_restored, row.recipient_overheal])
			if heals.size() != expected.size() or payments.size() != (1 if row.paid_stamina > 0 else 0):
				return _fail("Completed HP pulse differs from original heal/debit count")
			for index in heals.size():
				var item: Dictionary = heals[index]
				var payload: Dictionary = item.payload
				var target: String = expected[index][0]
				for key in ["amount", "raw_amount", "overheal", "resulting_hp", "source_skill_id"]:
					if not _integer(payload.get(key)):
						return _fail("Malformed original HP heal amount")
				if item.actor_combatant_id != row.owner_id or item.target_ids != [target] or payload.get("target_id") != target or payload.get("source_id") != row.source_id or payload.get("source_skill_id") != row.origin_skill_id or payload.get("link_id") != row.link_id or payload.get("controller_id") != row.controller_id or [payload.raw_amount, payload.amount, payload.overheal] != expected[index].slice(1) or payload.resulting_hp < payload.amount or payload.resulting_hp > actors[target].max_hp:
					return _fail("Original heal attribution or allocation differs from HP transition")
			if not payments.is_empty():
				var item: Dictionary = payments[0]
				var payload: Dictionary = item.payload
				for key in ["before", "after", "amount", "remaining_stamina"]:
					if not _number(payload.get(key)):
						return _fail("Malformed original HP upkeep")
				if item.actor_combatant_id != row.payer_id or payload.get("source_id") != row.source_id or payload.get("link_id") != row.link_id or payload.amount != row.paid_stamina or payload.before - payload.after != payload.amount or payload.remaining_stamina != payload.after or item.seq >= heals[0].seq:
					return _fail("Original upkeep attribution or debit differs from HP transition")
			consumed[row.pulse_id] = true
		previous_anchor = int(event.seq)
	if consumed.size() != resources.size():
		return _fail("Original HP resource effect lacks completed transition")
	return {"ok": true}

func _validate_hp(raw: Dictionary, actors: Dictionary) -> Dictionary:
	var sources := {}
	var links := {}
	var slots := {}
	var pending := {}
	var cancelled := {}
	var previous_seq := -1
	var previous_tick := -1
	for index in raw.hp_link_events.size():
		var event: Variant = raw.hp_link_events[index]
		if not _keys(event, HP_KEYS) or not _hp._transition(event.transition):
			return _fail("Malformed required HP transition")
		var record: Dictionary = event.transition
		if event.fixture_experiment != Hp.MARKER or event.battle_uuid != raw.battle_uuid or typeof(event.required) != TYPE_BOOL or not event.required or event.event_type != Hp.TYPES[record.kind] or not event.phase is String or not PHASES.has(event.phase):
			return _fail("Unsupported required HP event")
		if not _integer(event.seq, 0, raw.ordinary_events.size()) or event.seq < previous_seq or not _integer(event.tick, 0, int(raw.end_tick)) or event.tick < previous_tick or not _integer(event.time_ms) or event.time_ms != _hp._timestamp(int(event.tick), int(raw.tick_rate)) or record.tick != event.tick or record.sequence != index:
			return _fail("HP event ordering or clock mismatch")
		if event.event_id != "%s:hp-link:%d:%d" % [raw.battle_uuid, int(event.seq), index]:
			return _fail("Invalid HP event identity")
		previous_seq = int(event.seq)
		previous_tick = int(event.tick)
		if not _hp._source(event.source, actors) or (event.link != null and not _hp._link(event.link, event.source, actors)):
			return _fail("Malformed HP source or redirect")
		var source: Dictionary = event.source
		var link: Variant = event.link
		var sid: String = source.source_id
		if record.source_id != sid or record.origin_skill_id != source.origin_skill_id or record.owner_id != source.owner_id or record.link_id != (link.link_id if link != null else null) or record.controller_id != (link.controller_id if link != null else null) or record.recipient_id != (link.recipient_id if link != null else null):
			return _fail("HP role attribution mismatch")
		for state in sources.values():
			if state.active and event.tick > state.spec.expiry_tick:
				return _fail("Missing source expiry boundary")
		for state in links.values():
			if state.active and event.tick > state.spec.expiry_tick:
				return _fail("Missing redirect expiry boundary")
		if not pending.is_empty() and (record.kind != "link_cancelled" or link == null or not pending.has(link.link_id)):
			return _fail("Missing dependent redirect termination")
		if record.kind != "source_created" and (not sources.has(sid) or sources[sid].spec != source):
			return _fail("Unknown or changed HP source")
		if record.kind != "pulse":
			for key in Hp.AMOUNTS:
				if record[key] != 0:
					return _fail("Lifecycle event contains pulse amounts")
			if record.pulse_id != null or record.payer_id != null:
				return _fail("Lifecycle event contains pulse identity")
		var terminal: bool = record.kind in ["source_ended", "link_cancelled"]
		if terminal == (record.cancellation_reason == null):
			return _fail("Contradictory HP terminal reason")
		match record.kind:
			"source_created":
				if sources.has(sid) or link != null or event.tick != source.activation_tick:
					return _fail("Invalid HP source creation")
				sources[sid] = {"spec": source, "active": true, "next_due": source.first_due_tick}
			"link_created":
				if link == null or not sources[sid].active or links.has(link.link_id) or slots.has(sid) or event.tick != link.activation_tick:
					return _fail("Invalid HP redirect creation")
				if cancelled.has(sid) and cancelled[sid].tick == event.tick and cancelled[sid].reason != "explicit_cancel":
					return _fail("Successor precedes automatic cancellation boundary")
				links[link.link_id] = {"spec": link, "active": true}
				slots[sid] = link.link_id
			"link_cancelled":
				if link == null or not links.has(link.link_id) or not links[link.link_id].active or links[link.link_id].spec != link:
					return _fail("Unknown or inactive HP redirect termination")
				if pending.has(link.link_id):
					var cause: Dictionary = pending[link.link_id]
					if cause.tick != event.tick or cause.seq != event.seq or cause.reason != record.cancellation_reason:
						return _fail("Contradictory dependent termination")
					pending.erase(link.link_id)
				elif not sources[sid].active or Hp.SOURCE_REASONS.has(record.cancellation_reason):
					return _fail("Missing matching source termination")
				if record.cancellation_reason == "link_expired" and event.tick != link.expiry_tick:
					return _fail("Invalid HP link expiry time")
				links[link.link_id].active = false
				slots.erase(sid)
				cancelled[sid] = {"tick": event.tick, "reason": record.cancellation_reason}
			"source_ended":
				if not sources[sid].active or link != null or not Hp.SOURCE_REASONS.has(record.cancellation_reason) or sources[sid].next_due < event.tick and sources[sid].next_due < source.expiry_tick:
					return _fail("Invalid source termination or missing pulse")
				if record.cancellation_reason == "source_expired" and event.tick != source.expiry_tick:
					return _fail("Invalid source expiry time")
				sources[sid].active = false
				if slots.has(sid):
					pending[slots[sid]] = {"tick": event.tick, "seq": event.seq, "reason": record.cancellation_reason}
			"pulse":
				if not sources[sid].active or event.tick != sources[sid].next_due or event.tick >= source.expiry_tick or record.link_id != slots.get(sid) or (link != null and (links[link.link_id].spec != link or event.tick >= link.expiry_tick)):
					return _fail("Unscheduled, stale or post-terminal HP pulse")
				var fraction: int = int(link.fraction_ppm) if link != null else 0
				var redirected: int = _hp._recipient_allocation(int(source.budget_hp), fraction)
				if record.pulse_id != "%s@%d" % [sid, int(event.tick)] or record.source_raw != source.budget_hp or record.fraction_ppm != fraction or record.recipient_raw != redirected or record.donor_raw != source.budget_hp - redirected or record.payer_id != (link.controller_id if link != null else null) or record.paid_stamina != (link.upkeep_stamina if link != null else 0):
					return _fail("HP allocation, payment attribution or pulse identity mismatch")
				for role in ["donor", "recipient"]:
					if record[role + "_restored"] > record[role + "_raw"] or record[role + "_overheal"] > record[role + "_raw"] or int(record[role + "_restored"]) + int(record[role + "_overheal"]) != int(record[role + "_raw"]):
						return _fail("HP allocation is not conserved")
				sources[sid].next_due = mini(MAX_SAFE, int(sources[sid].next_due) + int(source.interval_ticks))
	if not pending.is_empty():
		return _fail("Incomplete dependent HP termination")
	for state in sources.values():
		if state.active:
			return _fail("Incomplete HP source history")
	for state in links.values():
		if state.active:
			return _fail("Incomplete HP redirect history")
	return {"ok": true}

func _new_action(rows: Array, raw: Dictionary, event: Dictionary, kind: String, actor: Variant, end_tick: int, basis: String, reason: String) -> Dictionary:
	var hint: Variant = event.payload.get("animation_hint", event.presentation_hints.get("animation_hint"))
	if not _text(hint) or actor == null:
		_projection_error = "Action lacks its original actor or animation hint"
	var timing := {}
	for key in TIMING_KEYS:
		if event.payload.has(key):
			timing[key] = event.payload[key]
	var row := {"battle_uuid": raw.battle_uuid, "instance_id": "%s:action:%d:%s" % [raw.battle_uuid, int(event.seq), str(actor)], "actor_id": actor, "action_type": kind, "animation_hint": hint, "start_tick": event.tick, "start_seq": event.seq, "end_tick": end_tick, "timing_basis": basis, "authoritative_timing": timing, "completion_reason": reason, "end_event_seq": null, "interrupted_action_id": null, "provenance_seqs": [event.seq]}
	rows.append(row)
	return row

func _close_action(row: Dictionary, event: Dictionary, reason: String) -> void:
	# Actual observed completion overrides the original scheduled deadline.
	row.end_tick = event.tick
	row.end_event_seq = event.seq
	row.completion_reason = reason
	if not row.provenance_seqs.has(event.seq):
		row.provenance_seqs.append(event.seq)

func _latest(rows: Array, actor: Variant, kind: String) -> Dictionary:
	for index in range(rows.size() - 1, -1, -1):
		if rows[index].actor_id == actor and rows[index].action_type == kind:
			return rows[index]
	return {}

func _target(event: Dictionary) -> Variant:
	var target: Variant = event.payload.get("target_id")
	if target == null and event.target_ids.size() == 1:
		target = event.target_ids[0]
	if not _text(target) or not event.target_ids.has(target):
		_projection_error = "Ambiguous action target provenance"
	return target

func _derive_actions(raw: Dictionary) -> Array:
	_projection_error = ""
	var rows: Array = []
	var attacks := {}
	var casts := {}
	var closed_casts := {}
	for event in raw.ordinary_events:
		var kind: String = event.event_type
		var actor: Variant = event.actor_combatant_id
		var tick: int = int(event.tick)
		var payload: Dictionary = event.payload
		if kind == "ATTACK_START" and payload.get("attack_type") == "basic":
			if attacks.has(actor) and attacks[actor].start_tick <= tick and tick < attacks[actor].end_tick:
				_close_action(attacks[actor], event, "superseded_by_server_start")
			var recovery: Variant = payload.get("recovery_until_tick")
			var server_window: bool = _integer(recovery) and recovery > tick
			var row: Dictionary = _new_action(rows, raw, event, "attack", actor, int(recovery) if server_window else tick + 6, "server_lifecycle" if server_window else "visual_policy", "scheduled_recovery" if server_window else "visual_window_elapsed")
			if event.seq > 0:
				var prior: Dictionary = raw.ordinary_events[int(event.seq) - 1]
				if prior.event_type == "BASIC_ATTACK_START" and prior.actor_combatant_id == actor and prior.tick == tick and prior.payload == payload:
					row.provenance_seqs.push_front(prior.seq)
			attacks[actor] = row
		elif kind == "ATTACK_START" and payload.get("attack_type") == "skill":
			var row: Dictionary = casts.get(actor, {})
			if row.is_empty():
				for index in range(rows.size() - 1, -1, -1):
					var candidate: Dictionary = rows[index]
					if candidate.actor_id == actor and candidate.action_type == "cast" and candidate.completion_reason == "cast_committed" and candidate.end_tick == tick and raw.ordinary_events[int(candidate.start_seq)].payload.get("skill_id") == payload.get("skill_id"):
						row = candidate
						break
			if row.is_empty() or raw.ordinary_events[int(row.start_seq)].payload.get("skill_id") != payload.get("skill_id"):
				_projection_error = "Skill attack alias lacks its matching original cast"
				break
			row.provenance_seqs.append(event.seq)
		elif kind == "COUNTER_ATTACK_START":
			if attacks.has(actor) and attacks[actor].start_tick <= tick and tick < attacks[actor].end_tick:
				_close_action(attacks[actor], event, "superseded_by_server_start")
			attacks[actor] = _new_action(rows, raw, event, "attack", actor, tick + 6, "visual_policy", "visual_window_elapsed")
		elif kind in ["ATTACK", "COUNTER_ATTACK"]:
			if attacks.has(actor) and attacks[actor].start_tick <= tick and tick <= attacks[actor].end_tick:
				attacks[actor].provenance_seqs.append(event.seq)
		elif kind == "ATTACK_CANCELLED":
			var skill_cancel: bool = payload.get("attack_variant") == "skill"
			var row: Dictionary = casts.get(actor, {}) if skill_cancel else attacks.get(actor, {})
			if row.is_empty() or tick < row.start_tick or (not skill_cancel and tick > row.end_tick):
				_projection_error = "Attack cancellation lacks preceding instance"
				break
			if payload.get("attack_seq") != null and not row.provenance_seqs.has(payload.attack_seq):
				_projection_error = "Cancellation refers to another action instance"
				break
			_close_action(row, event, "attack_cancelled:" + str(payload.get("reason", "unspecified")))
			if skill_cancel: casts.erase(actor)
			else: attacks.erase(actor)
		elif kind == "SKILL_CAST_START":
			if not _integer(payload.get("cast_time_ticks")) or casts.has(actor):
				_projection_error = "Invalid cast duration or overlapping cast lifecycle"
				break
			casts[actor] = _new_action(rows, raw, event, "cast", actor, tick + int(payload.cast_time_ticks), "server_lifecycle", "scheduled_cast_commit")
		elif kind in ["SKILL_INTERRUPTED", "SKILL_CAST_COMMIT"]:
			if not casts.has(actor):
				_projection_error = "Cast completion lacks preceding instance"
				break
			var row: Dictionary = casts[actor]
			casts.erase(actor)
			if kind == "SKILL_INTERRUPTED":
				_close_action(row, event, "skill_interrupted:" + str(payload.get("interrupted_by_control", "unspecified")))
				closed_casts[JSON.stringify([actor, tick])] = row
			else:
				_close_action(row, event, "cast_committed")
				_new_action(rows, raw, event, "release", actor, tick + 4, "visual_policy", "visual_window_elapsed")
		elif kind == "SKILL_CAST_END":
			if casts.has(actor):
				_close_action(casts[actor], event, "cast_ended:" + str(payload.get("reason", "completed")))
				casts.erase(actor)
			else:
				var prior: Dictionary = _latest(rows, actor, "cast")
				if prior.is_empty():
					_projection_error = "Cast end lacks preceding instance"
					break
				prior.provenance_seqs.append(event.seq)
		elif kind == "MOVE":
			if not _integer(payload.get("movement_duration_ms")):
				_projection_error = "Missing original movement duration"
				break
			var duration: float = float(payload.movement_duration_ms) * float(raw.tick_rate) / 1000.0
			if not _integer(duration, 1):
				_projection_error = "Movement duration does not use complete server ticks"
				break
			_new_action(rows, raw, event, "move", actor, tick + int(duration), "server_lifecycle", "movement_window_elapsed")
		elif kind == "HIT_REACTION" and payload.get("reaction") != "none":
			var target: Variant = _target(event)
			var row: Dictionary = _new_action(rows, raw, event, "hit", target, maxi(tick + 3, int(payload.get("hit_stagger_until_tick", tick))), "visual_policy", "visual_window_elapsed")
			if payload.get("interrupts_cast") == true:
				var key := JSON.stringify([target, tick])
				if not closed_casts.has(key):
					_projection_error = "Interrupting hit lacks explicit matching cast interruption"
					break
				row.interrupted_action_id = closed_casts[key].instance_id
		elif kind in ["KNOCKDOWN", "GET_UP_START", "DEATH"]:
			var target: Variant = _target(event) if kind == "KNOCKDOWN" else actor
			if kind == "KNOCKDOWN":
				if not _integer(payload.get("downed_until_tick")):
					_projection_error = "Missing knockdown deadline"
					break
				_new_action(rows, raw, event, "knockdown", target, int(payload.downed_until_tick), "server_lifecycle", "scheduled_get_up")
			elif kind == "GET_UP_START":
				if not _integer(payload.get("knockdown_recovery_until_tick")):
					_projection_error = "Missing get-up deadline"
					break
				_new_action(rows, raw, event, "get_up", target, int(payload.knockdown_recovery_until_tick), "server_lifecycle", "scheduled_recovery")
			else:
				var row: Dictionary = _new_action(rows, raw, event, "death", target, int(raw.end_tick) + 1, "visual_policy", "terminal_pose_hold")
				var prior: Dictionary = casts.get(target, attacks.get(target, {}))
				if casts.has(target): casts.erase(target)
				else: attacks.erase(target)
				if not prior.is_empty() and prior.start_tick <= tick and (prior.action_type == "cast" or tick < prior.end_tick):
					_close_action(prior, event, "death")
					row.interrupted_action_id = prior.instance_id
		elif kind == "GET_UP_COMPLETE":
			var prior: Dictionary = _latest(rows, actor, "get_up")
			if prior.is_empty():
				_projection_error = "Get-up completion lacks preceding instance"
				break
			_close_action(prior, event, "get_up_complete")
		elif kind == "BATTLE_ENDED":
			for prior in casts.values():
				_close_action(prior, event, "battle_ended")
			casts.clear()
			for prior in rows:
				if prior.action_type != "death" and prior.start_tick <= tick and tick < prior.end_tick:
					_close_action(prior, event, "battle_ended")
	for row in rows:
		if row.end_tick < row.start_tick:
			_projection_error = "Action lifecycle runs backwards"
		var unique: Array = []
		for seq in row.provenance_seqs:
			if not unique.has(seq): unique.append(seq)
		unique.sort()
		row.provenance_seqs = unique
	return rows
