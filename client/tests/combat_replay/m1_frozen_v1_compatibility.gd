extends RefCounted

## Client-side Combat V2 replay compatibility gate.
##
## The numeric values are serialized contract versions.  ``engine_version`` is
## diagnostic only: a different engine build is allowed when the contracts
## match.  Missing fields use one explicit bounded legacy adapter for the
## captured pre-versioned debug package; the adapter is reported in the result
## and is never applied silently to a server manifest marked legacy v0.

const CURRENT_REPLAY_SCHEMA_VERSION := 1
const CURRENT_EVENT_SCHEMA_VERSION := 1
const CURRENT_CHECKPOINT_SCHEMA_VERSION := 1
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
	"BATTLE_PREPARED": "defer", "BATTLE_STARTED": "state", "PHASE_CHANGED": "defer",
	"SPAWN": "state", "TARGET_LOCKED": "state", "TARGET_SPOTTED": "state",
	"TARGET_REVEALED": "state", "TARGET_LOST": "state", "SEARCH_POINT_SELECTED": "defer",
	"SEARCH_POINT_REACHED": "defer", "DECISION_BLOCKED": "defer", "RETREAT_ENTER": "defer",
	"RETREAT_EXIT": "defer", "COUNTER_WINDOW_OPEN": "defer", "COUNTER_WINDOW_OPENED": "defer",
	"COUNTER_WINDOW_CLOSE": "defer", "COUNTER_ATTACK_START": "defer", "COUNTER_ATTACK": "defer",
	"COUNTER_MISS": "defer", "COUNTER_DODGE": "defer", "COUNTER_DAMAGE": "defer",
	"KNOCKDOWN": "visual", "DOWNED": "visual", "GET_UP_START": "visual", "GET_UP_COMPLETE": "visual", "WALL_IMPACT": "defer",
	"GUARD_ENTER": "state", "GUARD_EXIT": "state", "BLOCK": "visual", "PERFECT_BLOCK": "visual", "POSTURE_DAMAGE": "state", "POSTURE_RECOVERED": "state", "GUARD_BREAK": "visual", "ATTACK_CANCELLED": "visual",
	"PARRY_START": "state", "PARRY": "visual", "PARRY_FAILED": "state",
	"TRAUMA_CHANGED": "state", "INJURY_APPLIED": "state", "INJURY_WORSENED": "state",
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
			missing.size() == required.size() or int(manifest.get("schema_version", 0)) == CURRENT_REPLAY_SCHEMA_VERSION
		):
			warnings.append("Legacy replay adapter applied for missing compatibility fields: %s" % ", ".join(missing))
			manifest["replay_schema_version"] = CURRENT_REPLAY_SCHEMA_VERSION
			manifest["event_schema_version"] = CURRENT_EVENT_SCHEMA_VERSION
			manifest["checkpoint_schema_version"] = CURRENT_CHECKPOINT_SCHEMA_VERSION
			manifest["arena_schema_version"] = CURRENT_ARENA_SCHEMA_VERSION
		else:
			return error(VERSION_MISSING, "Replay is missing required compatibility version fields: %s." % ", ".join(missing), missing[0])
	var replay_version := int(manifest.get("replay_schema_version", -1))
	if replay_version == LEGACY_REPLAY_SCHEMA_VERSION:
		return error(REPLAY_SCHEMA_UNSUPPORTED, "Legacy Replay schema v0 is not supported by this client.", "replay_schema_version")
	if replay_version != CURRENT_REPLAY_SCHEMA_VERSION:
		return error(REPLAY_SCHEMA_UNSUPPORTED, "Replay schema version %d is not supported." % replay_version, "replay_schema_version")
	var event_version := int(manifest.get("event_schema_version", -1))
	if event_version != CURRENT_EVENT_SCHEMA_VERSION:
		return error(EVENT_SCHEMA_UNSUPPORTED, "Event schema version %d is not supported." % event_version, "event_schema_version")
	var checkpoint_version := int(manifest.get("checkpoint_schema_version", -1))
	if checkpoint_version != CURRENT_CHECKPOINT_SCHEMA_VERSION:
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
	result["checkpoint_seek_supported"] = checkpoint_version == CURRENT_CHECKPOINT_SCHEMA_VERSION
	result["legacy_adapter_applied"] = not missing.is_empty()
	return result


func validate_event(event: Dictionary) -> Dictionary:
	var event_type := str(event.get("event_type", "")).to_upper()
	var payload: Dictionary = event.get("payload", {}) as Dictionary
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


func validate_events(events: Array) -> Dictionary:
	var warnings: Array[String] = []
	for raw_event in events:
		if not raw_event is Dictionary:
			return error(MALFORMED_EVENT_PAYLOAD, "Replay event is not an object.", "events")
		var result := validate_event(raw_event as Dictionary)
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
