extends RefCounted

## Client-side Combat V2 replay compatibility gate.
##
## The numeric values are serialized contract versions.  ``engine_version`` is
## diagnostic only: a different engine build is allowed when the contracts
## match.  Missing fields use one explicit bounded legacy adapter for the
## captured pre-versioned debug package; the adapter is reported in the result
## and is never applied silently to a server manifest marked legacy v0.

const CURRENT_REPLAY_SCHEMA_VERSION := 2
const CURRENT_EVENT_SCHEMA_VERSION := 2
const CURRENT_CHECKPOINT_SCHEMA_VERSION := 2
const CURRENT_ARENA_SCHEMA_VERSION := 1
const CURRENT_ENGINE_VERSION := "combat-v2"
const LEGACY_REPLAY_SCHEMA_VERSION := 0

const REPLAY_SCHEMA_UNSUPPORTED := "REPLAY_SCHEMA_UNSUPPORTED"
const EVENT_SCHEMA_UNSUPPORTED := "EVENT_SCHEMA_UNSUPPORTED"
const CHECKPOINT_SCHEMA_UNSUPPORTED := "CHECKPOINT_SCHEMA_UNSUPPORTED"
const ARENA_SCHEMA_UNSUPPORTED := "ARENA_SCHEMA_UNSUPPORTED"
const ARENA_CHECKSUM_MISMATCH := "ARENA_CHECKSUM_MISMATCH"
const UNKNOWN_CRITICAL_EVENT := "UNKNOWN_CRITICAL_EVENT"
const MALFORMED_EVENT_PAYLOAD := "MALFORMED_EVENT_PAYLOAD"
const MALFORMED_CHECKPOINT := "MALFORMED_CHECKPOINT"
const VERSION_MISSING := "VERSION_MISSING"
const LEGACY_ADAPTER_APPLIED := "LEGACY_ADAPTER_APPLIED"

const CRITICAL_EVENT_TYPES := {
	"BATTLE_STARTED": true, "SPAWN": true, "MOVE": true,
	"TRAVERSAL_START": true, "TRAVERSAL_LANDED": true, "TRAVERSAL_INTERRUPTED": true,
	"ATTACK_START": true, "BASIC_ATTACK_START": true, "ATTACK": true,
	"MISS": true, "DODGE": true, "DAMAGE": true, "HEAL": true,
	"HAZARD_DAMAGE": true, "PROJECTILE_SPAWNED": true,
	"PROJECTILE_IMPACT": true, "PROJECTILE_BLOCKED": true,
	"SKILL_CAST_START": true, "SKILL_CAST_COMMIT": true,
	"SKILL_CAST_END": true, "SKILL_INTERRUPTED": true,
	"TARGET_LOCKED": true, "TARGET_SPOTTED": true, "TARGET_REVEALED": true,
	"TARGET_LOST": true, "TERRAIN_ENTERED": true, "TERRAIN_EXITED": true,
	"STAMINA_SPENT": true, "STAMINA_RESTORED": true,
	"STAMINA_RECOVERED": true, "DEATH": true, "KILL": true,
	"BATTLE_ENDED": true,
}

## Every active server enum value has a policy.  ``defer`` is an explicit
## state/debug no-op; visual handlers are still selected by CombatEventApplier.
const EVENT_POLICY := {
	"BATTLE_PREPARED": "defer", "BATTLE_STARTED": "state", "PHASE_CHANGED": "visual",
	"SPAWN": "state", "TARGET_LOCKED": "state", "TARGET_SPOTTED": "state",
	"TARGET_REVEALED": "state", "TARGET_LOST": "state", "SEARCH_POINT_SELECTED": "defer",
	"SEARCH_POINT_REACHED": "defer", "DECISION_BLOCKED": "state", "RETREAT_ENTER": "defer",
	"RETREAT_EXIT": "defer", "COUNTER_WINDOW_OPEN": "defer", "COUNTER_WINDOW_OPENED": "defer",
	"COUNTER_WINDOW_CLOSE": "defer", "COUNTER_ATTACK_START": "defer", "COUNTER_ATTACK": "defer",
	"COUNTER_MISS": "defer", "COUNTER_DODGE": "defer", "COUNTER_DAMAGE": "defer",
	"KNOCKDOWN": "visual", "DOWNED": "visual", "GET_UP_START": "visual", "GET_UP_COMPLETE": "visual", "WALL_IMPACT": "defer",
	"GUARD_ENTER": "state", "GUARD_EXIT": "state", "BLOCK": "visual", "PERFECT_BLOCK": "visual", "POSTURE_DAMAGE": "state", "POSTURE_RECOVERED": "state", "GUARD_BREAK": "visual", "ATTACK_CANCELLED": "visual",
	"PARRY_START": "state", "PARRY": "visual", "PARRY_FAILED": "state",
	"TRAUMA_CHANGED": "state", "INJURY_APPLIED": "state", "INJURY_WORSENED": "state",
	# The explicit capability gate in validate_event precedes this inventory.
	"TRAVERSAL_START": "state", "TRAVERSAL_LANDED": "state", "TRAVERSAL_INTERRUPTED": "state",
	"HIT_REACTION": "visual", "MOVE": "state", "STOP": "state", "TERRAIN_ENTERED": "state", "TERRAIN_EXITED": "state",
	"HAZARD_DAMAGE": "state", "ATTACK_START": "visual", "BASIC_ATTACK_START": "visual",
	"ATTACK": "visual", "MISS": "visual", "DODGE": "visual", "SKILL_CAST_START": "visual",
	"SKILL_CAST_COMMIT": "state", "SKILL_CAST_END": "visual", "SKILL_INTERRUPTED": "state",
	"SKILL_FAILED": "defer", "PROJECTILE_SPAWNED": "visual", "PROJECTILE_IMPACT": "visual",
	"PROJECTILE_BLOCKED": "visual", "DAMAGE": "state", "HEAL": "state", "STAMINA_SPENT": "state",
	"STAMINA_RESTORED": "state", "STAMINA_EXHAUSTED": "state", "STAMINA_RECOVERED": "state",
	"COOLDOWN_STARTED": "state", "COOLDOWN_READY": "state", "BUFF_APPLIED": "state",
	"BUFF_REFRESHED": "state", "BUFF_EXPIRED": "state", "DEBUFF_APPLIED": "state",
	"DEBUFF_REFRESHED": "state", "DEBUFF_EXPIRED": "state", "CONTROL_APPLIED": "state",
	"CONTROL_REFRESHED": "state", "CONTROL_EXPIRED": "state", "DEATH": "state", "KILL": "state",
	"CHECKPOINT_WRITTEN": "defer", "BATTLE_ENDED": "state", "EFFECTIVE_COMBAT_STATS": "defer",
}


static func ok(message: String = "Replay compatibility accepted.", warnings: Array = []) -> Dictionary:
	return {"ok": true, "code": "OK", "message": message, "warnings": warnings}


static func error(code: String, message: String, field: String = "") -> Dictionary:
	var result := {"ok": false, "code": code, "error": message, "message": message}
	if field != "":
		result["field"] = field
	return result


func evaluate_manifest(manifest: Dictionary) -> Dictionary:
	var profile_error := preload("res://scripts/combat_replay/ReplayRaidContract.gd").manifest_error(manifest)
	if profile_error != "":
		return error(REPLAY_SCHEMA_UNSUPPORTED, profile_error)
	var anatomy_error := preload("res://scripts/combat_replay/ReplayAnatomyContract.gd").manifest_error(manifest)
	if anatomy_error != "":
		return error(REPLAY_SCHEMA_UNSUPPORTED, anatomy_error, "anatomy_version")
	var warnings: Array[String] = []
	var source_presence: Dictionary = manifest.get("_version_presence", {}) as Dictionary
	var required := ["replay_schema_version", "event_schema_version", "checkpoint_schema_version", "arena_schema_version"]
	var missing: Array[String] = []
	for field: String in required:
		if not bool(source_presence.get(field, manifest.has(field))):
			missing.append(field)
	if not missing.is_empty():
		# Bounded adapter for the captured pre-versioned package shape.  It is
		# explicit and logged; server rows marked v0 never reach this adapter.
		if manifest.has("initial_state") and manifest.has("arena_id") and (
			missing.size() == required.size() or int(manifest.get("schema_version", 0)) == 1
		):
			warnings.append("Legacy replay adapter applied for missing compatibility fields: %s" % ", ".join(missing))
			manifest["replay_schema_version"] = 1
			manifest["event_schema_version"] = 1
			manifest["checkpoint_schema_version"] = 1
			manifest["arena_schema_version"] = CURRENT_ARENA_SCHEMA_VERSION
		else:
			return error(VERSION_MISSING, "Replay is missing required compatibility version fields: %s." % ", ".join(missing), missing[0])
	var replay_version := int(manifest.get("replay_schema_version", -1))
	if replay_version == LEGACY_REPLAY_SCHEMA_VERSION:
		return error(REPLAY_SCHEMA_UNSUPPORTED, "Legacy Replay schema v0 is not supported by this client.", "replay_schema_version")
	if not replay_version in [1, 2, 3]:
		return error(REPLAY_SCHEMA_UNSUPPORTED, "Replay schema version %d is not supported." % replay_version, "replay_schema_version")
	var event_version := int(manifest.get("event_schema_version", -1))
	if event_version != (2 if replay_version == 3 else replay_version):
		return error(EVENT_SCHEMA_UNSUPPORTED, "Event schema version %d is not supported." % event_version, "event_schema_version")
	var checkpoint_version := int(manifest.get("checkpoint_schema_version", -1))
	if replay_version in [2, 3] and checkpoint_version != 2:
		return error(CHECKPOINT_SCHEMA_UNSUPPORTED, "Mismatched six-zone checkpoint contract.")
	if checkpoint_version != (2 if replay_version == 3 else replay_version):
		warnings.append("Checkpoint schema v%d is unsupported; sequential playback will continue without seek checkpoints." % checkpoint_version)
	var arena_version := int(manifest.get("arena_schema_version", manifest.get("arena_version", -1)))
	if arena_version != CURRENT_ARENA_SCHEMA_VERSION:
		return error(ARENA_SCHEMA_UNSUPPORTED, "Arena schema version %d is not supported." % arena_version, "arena_schema_version")
	var engine_version := str(manifest.get("engine_version", "")).strip_edges()
	if engine_version == "":
		warnings.append("Legacy engine diagnostic missing; schema compatibility remains authoritative.")
	elif engine_version != CURRENT_ENGINE_VERSION:
		warnings.append("Engine version differs (%s); schema-compatible playback is permitted." % engine_version)
	var result := ok("Replay compatibility accepted.", warnings)
	result["replay_schema_version"] = replay_version
	result["checkpoint_schema_version"] = checkpoint_version
	result["checkpoint_seek_supported"] = checkpoint_version == (2 if replay_version == 3 else replay_version)
	result["legacy_adapter_applied"] = not missing.is_empty()
	result["arena_traversal_v1"] = manifest.get("required_capabilities", []) == ["arena_traversal_v1"]
	return result


func validate_event(event: Dictionary, traversal_enabled: bool = false) -> Dictionary:
	var schema := int(event.get("schema_version", 1))
	if not schema in [1, 2]:
		return error(EVENT_SCHEMA_UNSUPPORTED, "Unsupported event schema.")
	if schema == 2:
		var anatomy_error := preload("res://scripts/combat_replay/ReplayAnatomyContract.gd").event_error(event)
		if anatomy_error != "":
			return error(MALFORMED_EVENT_PAYLOAD, anatomy_error)
	var event_type := str(event.get("event_type", "")).to_upper()
	var payload: Dictionary = event.get("payload", {}) as Dictionary
	if event_type == "MOVE" and (payload.has("traversal_id") or str(payload.get("movement_reason", "")) == "traversal"):
		return validate_experimental_traversal_move(payload) if traversal_enabled else error(UNKNOWN_CRITICAL_EVENT, "Traversal MOVE capability is not supported.", "payload")
	if event_type in ["TRAVERSAL_START", "TRAVERSAL_LANDED", "TRAVERSAL_INTERRUPTED"]:
		# The synthetic presentation fixture is not a negotiated capability.
		# Reject even a mislabeled noncritical row instead of showing a false
		# grounded route through an obstacle.
		return validate_experimental_traversal(event_type, payload) if traversal_enabled else error(UNKNOWN_CRITICAL_EVENT, "Traversal replay capability is not supported.", "event_type")
	var known := EVENT_POLICY.has(event_type)
	if not known:
		# Protocol criticality belongs to the envelope. payload.critical is a
		# gameplay critical-hit flag, even for unknown forward-compatible events.
		# Preserve the existing envelope flag and importance threshold contract.
		var critical := bool(event.get("critical", false)) or int(event.get("importance", 0)) >= 50
		if critical:
			return error(UNKNOWN_CRITICAL_EVENT, "Unknown critical replay event '%s'." % event_type, "event_type")
		return ok("Unknown non-critical/debug event ignored.")
	var required: Array[String] = []
	match event_type:
		"BATTLE_STARTED": required = ["mode", "arena_id", "arena_version", "arena_checksum", "tick_rate"]
		"SPAWN": required = ["hero_id", "team_id", "hp", "max_hp", "stamina"]
		"MOVE": required = ["from", "to"]
		"ATTACK_START", "BASIC_ATTACK_START", "ATTACK": required = ["attack_type"]
		"DAMAGE": required = ["remaining_hp"]
		"PROJECTILE_SPAWNED": required = ["projectile_id", "spawn_position", "impact_position", "impact_tick"]
		"PROJECTILE_IMPACT", "PROJECTILE_BLOCKED": required = ["projectile_id", "impact_position"]
		"DEATH": required = ["remaining_hp"]
		"BATTLE_ENDED": required = ["winner_team", "end_reason"]
		_: required = []
	for field: String in required:
		if not payload.has(field) and not (event_type == "DEATH" and field == "remaining_hp" and event.has("target_ids")):
			return error(MALFORMED_EVENT_PAYLOAD, "Critical %s event is missing required payload field '%s'." % [event_type, field], "payload")
	return ok()


static func validate_experimental_traversal(event_type: String, payload: Dictionary) -> Dictionary:
	# Isolated fixture contract, not a negotiated production replay capability.
	if event_type not in ["TRAVERSAL_START", "TRAVERSAL_LANDED", "TRAVERSAL_INTERRUPTED"]:
		return error(MALFORMED_EVENT_PAYLOAD, "Unknown experimental traversal event.", "event_type")
	if not payload.get("traversal_id") is String or str(payload.get("traversal_id", "")).strip_edges() == "":
		return error(MALFORMED_EVENT_PAYLOAD, "Traversal ID is missing.", "payload.traversal_id")
	var terminal_airborne: bool = event_type == "TRAVERSAL_INTERRUPTED" and str(payload.get("outcome", "")) == "terminal_airborne"
	if terminal_airborne:
		var terminal_height: Variant = payload.get("height_cm")
		if str(payload.get("reason", "")) not in ["death", "battle_ended"] or not _experimental_point_valid(payload.get("position")) or not _experimental_integer(payload.get("terminal_tick")) or int(payload.terminal_tick) < 0 or not (terminal_height is int or terminal_height is float) or not is_finite(float(terminal_height)) or float(terminal_height) < 0.0:
			return error(MALFORMED_EVENT_PAYLOAD, "Terminal airborne pose is malformed.", "payload")
		if not payload.has("settle_tick"):
			return error(MALFORMED_EVENT_PAYLOAD, "Terminal settle tick is missing.", "payload.settle_tick")
		if payload.has("settle_tick"):
			var peak: Variant = payload.get("arc_height_cm")
			var numerator: Variant = payload.get("arc_progress")
			var denominator: Variant = payload.get("arc_progress_denominator")
			if not _experimental_integer(payload.settle_tick) or int(payload.settle_tick) < int(payload.terminal_tick) or int(payload.settle_tick) > int(payload.terminal_tick) + 1 or not (peak is int or peak is float) or not is_finite(float(peak)) or float(peak) <= 0.0 or not _experimental_integer(numerator) or not _experimental_integer(denominator) or int(denominator) <= 0 or int(numerator) < 0 or int(numerator) > int(denominator):
				return error(MALFORMED_EVENT_PAYLOAD, "Terminal settle timeline is malformed.", "payload")
			var fraction: float = float(numerator) / float(denominator)
			if absf(float(terminal_height) - 4.0 * float(peak) * fraction * (1.0 - fraction)) > 1.0:
				return error(MALFORMED_EVENT_PAYLOAD, "Terminal height disagrees with its arc.", "payload.height_cm")
	elif not _experimental_point_valid(payload.get("landing")):
		return error(MALFORMED_EVENT_PAYLOAD, "Traversal landing is malformed.", "payload.landing")
	if event_type == "TRAVERSAL_START":
		if not _experimental_point_valid(payload.get("from")) or not payload.get("link_id") is String or str(payload.get("link_id", "")).strip_edges() == "":
			return error(MALFORMED_EVENT_PAYLOAD, "Traversal origin or link is malformed.", "payload")
		if not _experimental_integer(payload.get("start_tick")) or not _experimental_integer(payload.get("landing_tick")) or int(payload.start_tick) < 0 or int(payload.landing_tick) <= int(payload.start_tick):
			return error(MALFORMED_EVENT_PAYLOAD, "Traversal duration is invalid.", "payload")
		var height: Variant = payload.get("arc_height_cm")
		if not (height is int or height is float) or not is_finite(float(height)) or float(height) <= 0.0:
			return error(MALFORMED_EVENT_PAYLOAD, "Traversal height is invalid.", "payload.arc_height_cm")
	else:
		if not _experimental_integer(payload.get("recovery_until_tick")) or int(payload.recovery_until_tick) < 0:
			return error(MALFORMED_EVENT_PAYLOAD, "Traversal recovery is invalid.", "payload.recovery_until_tick")
		if event_type == "TRAVERSAL_INTERRUPTED" and (not payload.get("reason") is String or str(payload.reason).strip_edges() == "" or not payload.get("outcome") is String or str(payload.outcome).strip_edges() == ""):
			return error(MALFORMED_EVENT_PAYLOAD, "Traversal interruption is invalid.", "payload")
		if event_type == "TRAVERSAL_INTERRUPTED" and str(payload.outcome) not in ["ballistic_landing", "terminal_airborne"]:
			return error(MALFORMED_EVENT_PAYLOAD, "Unknown traversal interruption outcome.", "payload.outcome")
	return ok()


static func validate_experimental_traversal_move(payload: Dictionary) -> Dictionary:
	if not payload.get("traversal_id") is String or str(payload.traversal_id).strip_edges() == "" or not _experimental_point_valid(payload.get("from")) or not _experimental_point_valid(payload.get("to")):
		return error(MALFORMED_EVENT_PAYLOAD, "Traversal MOVE identity or geometry is malformed.", "payload")
	var a: Variant = payload.get("arc_progress_from")
	var b: Variant = payload.get("arc_progress_to")
	var d: Variant = payload.get("arc_progress_denominator")
	if not _experimental_integer(a) or not _experimental_integer(b) or not _experimental_integer(d) or int(d) <= 0 or int(a) < 0 or int(b) < int(a) or int(b) > int(d):
		return error(MALFORMED_EVENT_PAYLOAD, "Traversal MOVE arc is malformed.", "payload")
	var reason := str(payload.get("movement_reason", ""))
	if (reason == "traversal" and int(b) != int(a) + 1) or (reason == "forced_knockback" and int(a) != int(b)) or reason not in ["traversal", "forced_knockback"]:
		return error(MALFORMED_EVENT_PAYLOAD, "Traversal MOVE progress disagrees with movement reason.", "payload")
	return ok()


static func _experimental_point_valid(point: Variant) -> bool:
	if not point is Dictionary:
		return false
	for axis: String in ["x", "z"]:
		var value: Variant = point.get(axis)
		if not _experimental_integer(value):
			return false
	return true


static func _experimental_integer(value: Variant) -> bool:
	return (value is int or value is float) and is_finite(float(value)) and floor(float(value)) == float(value)


func validate_events(events: Array, expected_version: int = 0, traversal_enabled: bool = false) -> Dictionary:
	var warnings: Array[String] = []
	for raw_event in events:
		if not raw_event is Dictionary:
			return error(MALFORMED_EVENT_PAYLOAD, "Replay event is not an object.", "events")
		if expected_version > 0 and int(raw_event.get("schema_version", 1)) != expected_version:
			return error(EVENT_SCHEMA_UNSUPPORTED, "Event does not match replay contract.")
		var result := validate_event(raw_event as Dictionary, traversal_enabled)
		if not bool(result.get("ok", false)):
			return result
		if str(result.get("message", "")).begins_with("Unknown non-critical"):
			warnings.append(result.get("message", ""))
	return ok("Event payloads accepted.", warnings)


func validate_checkpoints(checkpoints: Array, manifest: Dictionary) -> Dictionary:
	if not manifest.get("checkpoint_seek_supported", true):
		return ok("Unsupported checkpoint schema; sequential playback is supported without seeking.")
	for raw_checkpoint in checkpoints:
		if not raw_checkpoint is Dictionary:
			return error(MALFORMED_CHECKPOINT, "Replay checkpoint is not an object.", "checkpoints")
		var checkpoint: Dictionary = raw_checkpoint as Dictionary
		var expected_version := int(manifest.get("checkpoint_schema_version", 1))
		if int(checkpoint.get("checkpoint_schema_version", 1)) != expected_version:
			return error(MALFORMED_CHECKPOINT, "Checkpoint does not match replay contract.")
		if checkpoint.has("combatant_states") and not checkpoint.get("combatant_states") is Array:
			return error(MALFORMED_CHECKPOINT, "Malformed checkpoint states.")
		for state in checkpoint.get("combatant_states", []):
			if state is Dictionary and not bool(manifest.get("arena_traversal_v1", false)) and (state.get("active_traversal") != null or state.get("terminal_airborne") != null):
				return error(MALFORMED_CHECKPOINT, "Traversal checkpoint capability is not supported.")
			if expected_version == 2:
				var anatomy_error := preload("res://scripts/combat_replay/ReplayAnatomyContract.gd").state_error(state)
				if anatomy_error != "":
					return error(MALFORMED_CHECKPOINT, anatomy_error)
			elif state is Dictionary and int(state.get("anatomy_version", 1)) != 1:
				return error(MALFORMED_CHECKPOINT, "Six-zone state in legacy checkpoint.")
		if not checkpoint.has("tick") or not checkpoint.has("seq_after"):
			return error(MALFORMED_CHECKPOINT, "Replay checkpoint is missing tick or seq_after.", "checkpoints")
		if checkpoint.has("combatant_states") and not checkpoint.get("combatant_states") is Array:
			return error(MALFORMED_CHECKPOINT, "Replay checkpoint combatant_states is malformed.", "checkpoints")
	return ok()


func event_policy(event_type: String) -> String:
	return str(EVENT_POLICY.get(event_type, "unknown"))


func supported_event_types() -> Array[String]:
	var values: Array[String] = []
	for key in EVENT_POLICY.keys():
		values.append(str(key))
	values.sort()
	return values
