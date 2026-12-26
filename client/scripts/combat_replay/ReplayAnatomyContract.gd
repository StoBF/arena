extends RefCounted

const ZONES := ["HEAD", "TORSO", "LEFT_ARM", "RIGHT_ARM", "LEFT_LEG", "RIGHT_LEG"]
const LEGACY_ZONES := ["HEAD", "TORSO", "ARMS", "LEGS"]
const NAMES := {"HEAD": "Head", "TORSO": "Torso", "ARMS": "Arm", "LEGS": "Leg", "LEFT_ARM": "Left arm", "RIGHT_ARM": "Right arm", "LEFT_LEG": "Left leg", "RIGHT_LEG": "Right leg"}
const SEVERITIES := ["MINOR", "MODERATE", "SEVERE"]
const VERSIONS := ["schema_version", "replay_schema_version", "event_schema_version", "checkpoint_schema_version", "anatomy_version"]

static func number(value: Variant) -> bool:
	return (value is int or value is float) and is_finite(float(value))

static func state_error(state: Variant) -> String:
	if not state is Dictionary:
		return "Anatomical state must be an object."
	if not number(state.get("anatomy_version")) or state.get("anatomy_version") != 2:
		return "Missing or invalid anatomy_version."
	if state.get("zone_order") != ZONES:
		return "Missing or invalid canonical zone order."
	var trauma: Variant = state.get("zone_trauma")
	var injuries: Variant = state.get("injuries")
	if not trauma is Dictionary or trauma.size() != ZONES.size() or not injuries is Dictionary:
		return "Missing six-zone trauma or injury state."
	for zone in ZONES:
		if not number(trauma.get(zone)) or trauma[zone] < 0 or trauma[zone] > 100:
			return "Invalid trauma for %s." % zone
	for zone in injuries:
		if not zone in ZONES or not injuries[zone] in SEVERITIES:
			return "Unknown anatomical injury or severity."
	if state.get("last_hit_zone") != null and state.get("last_hit_zone") != "" and not state.get("last_hit_zone") in ZONES:
		return "Unknown anatomical last hit zone."
	return ""

static func manifest_error(manifest: Dictionary) -> String:
	var initial: Variant = manifest.get("initial_state", {})
	var six := false
	for source in [manifest, initial]:
		if source is Dictionary:
			for key in VERSIONS:
				if source.get(key, 1) == 2:
					six = true
	if initial is Dictionary:
		if initial.get("zone_order") == ZONES:
			six = true
		if initial.get("participants") is Array:
			for participant in initial.participants:
				if participant is Dictionary and (participant.get("anatomy_version", 1) == 2 or participant.get("zone_order") == ZONES):
					six = true
	if not six:
		return ""
	if not initial is Dictionary:
		return "Missing v2 initial state."
	for source in [manifest, initial]:
		for key in VERSIONS:
			var expected := 3 if manifest.get("replay_schema_version") == 3 and key in ["schema_version", "replay_schema_version"] else 2
			if not number(source.get(key)) or source.get(key) != expected:
				return "Missing or mismatched v2 %s." % key
	if initial.get("zone_order") != ZONES or not initial.get("participants") is Array or initial.participants.is_empty():
		return "Missing canonical initial roster."
	var ids := {}
	for participant in initial.participants:
		var failure := state_error(participant)
		if failure != "":
			return failure
		var id: String = str(participant.get("combatant_id", ""))
		if id == "" or ids.has(id):
			return "Invalid initial combatant identity."
		ids[id] = true
	return ""

static func event_error(event: Dictionary) -> String:
	var payload: Variant = event.get("payload", event.get("payload_json"))
	if not payload is Dictionary:
		return "Missing event payload."
	if payload.has("hit_zone") and not payload.hit_zone in ZONES:
		return "Unknown v2 hit zone."
	var kind := str(event.get("event_type", ""))
	if kind == "SPAWN":
		return state_error(payload)
	if kind in ["TRAUMA_CHANGED", "INJURY_APPLIED", "INJURY_WORSENED"]:
		var targets: Variant = event.get("target_ids", event.get("target_ids_json"))
		if not payload.get("hit_zone") in ZONES or not targets is Array or targets.is_empty():
			return "Missing trauma zone or target."
		for target in targets:
			if not target is String or target == "":
				return "Invalid trauma target."
		for key in ["trauma_before", "trauma_after"]:
			if not number(payload.get(key)) or payload[key] < 0 or payload[key] > 100:
				return "Missing or invalid trauma delta."
		if not payload.has("new_severity") or (payload.new_severity != null and not payload.new_severity in SEVERITIES):
			return "Missing or invalid severity."
		if kind != "TRAUMA_CHANGED" and payload.new_severity == null:
			return "Missing injury severity."
	return ""

static func rows_error(raw: Variant, kind: String, roster: Array) -> String:
	if raw == null and kind == "checkpoints":
		return ""
	var rows: Variant = raw
	if raw is Dictionary:
		rows = raw.get(kind)
	if not rows is Array:
		return "Invalid v2 %s collection." % kind
	for row in rows:
		if not row is Dictionary:
			return "Malformed v2 row."
		# Canonical raid HTTP exposes durable column names. This is an
		# explicit alias, never an inferred/default contract version.
		var version: Variant = row.get("schema_version", row.get("event_schema_version" if kind == "events" else "checkpoint_schema_version"))
		if not number(version) or version != 2:
			return "Missing or mismatched v2 row schema."
		if kind == "events" and row.has("event_schema_version") and (not number(row.event_schema_version) or row.event_schema_version != version):
			return "Conflicting event contract versions."
		if kind == "events":
			var failure := event_error(row)
			if failure != "":
				return failure
		else:
			for key in ["tick", "seq_after"]:
				if not number(row.get(key)) or row[key] < 0 or row[key] != floor(row[key]):
					return "Missing or invalid checkpoint position."
			if not number(row.get("checkpoint_schema_version")) or row.get("checkpoint_schema_version") != 2:
				return "Missing checkpoint contract."
			var states: Variant = row.get("combatant_states", row.get("combatant_states_json"))
			if not states is Array or states.size() != roster.size():
				return "Incomplete checkpoint roster."
			var ids := {}
			for state in states:
				var failure := state_error(state)
				if failure != "":
					return failure
				var id: String = str(state.get("combatant_id", ""))
				if not id in roster or ids.has(id):
					return "Invalid checkpoint combatant identity."
				ids[id] = true
	return ""
