extends RefCounted

const AnatomyContract := preload("res://scripts/combat_replay/ReplayAnatomyContract.gd")
const CombatArenaRegistryScript := preload("res://scripts/combat_replay/CombatArenaRegistry.gd")
const ReplayCompatibilityScript := preload("res://scripts/combat_replay/ReplayCompatibility.gd")

## Normalizes Combat V2 replay inputs for the debug viewer.


func load_replay_package(
	manifest_input: Variant,
	event_chunk_input: Variant,
	checkpoint_input: Variant = null,
) -> Dictionary:
	var manifest_raw: Variant = _parse_input(manifest_input, "manifest")
	if manifest_raw is Dictionary:
		var recovery_error := preload("res://scripts/combat_replay/ReplayRaidContract.gd").recovery_error(manifest_raw, _parse_input(event_chunk_input, "events"), _parse_input(checkpoint_input, "checkpoints", []))
		if recovery_error != "":
			return _rejected_package(manifest_raw, {}, ReplayCompatibilityScript.error("INVALID_TERMINAL_RECOVERY", recovery_error))
		var profile_error := preload("res://scripts/combat_replay/ReplayRaidContract.gd").manifest_error(manifest_raw)
		if profile_error != "":
			return _rejected_package(manifest_raw, {}, ReplayCompatibilityScript.error("REPLAY_SCHEMA_UNSUPPORTED", profile_error))
		if manifest_raw.get("combat_profile") in ["raid_full_hero_v2_precision_v1", "raid_full_hero_v2_precision_v2"]:
			var numeric_contract = preload("res://scripts/combat_replay/ReplayRaidContract.gd")
			if not numeric_contract.public_tree_safe(_parse_input(event_chunk_input, "events")) or not numeric_contract.public_tree_safe(_parse_input(checkpoint_input, "checkpoints")):
				return _rejected_package(manifest_raw, {}, ReplayCompatibilityScript.error("UNSAFE_SERIALIZATION", "Unsafe precision replay number."))
		var anatomy_error := AnatomyContract.manifest_error(manifest_raw)
		if anatomy_error == "" and manifest_raw.get("anatomy_version", 1) == 2:
			var roster: Array = []
			for participant in manifest_raw.initial_state.participants:
				roster.append(participant.combatant_id)
			anatomy_error = AnatomyContract.rows_error(_parse_input(event_chunk_input, "events"), "events", roster)
			if anatomy_error == "":
				anatomy_error = AnatomyContract.rows_error(_parse_input(checkpoint_input, "checkpoints"), "checkpoints", roster)
		if anatomy_error != "":
			return _rejected_package(manifest_raw, {}, ReplayCompatibilityScript.error("MALFORMED_ANATOMY", anatomy_error))
	var manifest: Dictionary = _normalize_manifest(manifest_raw)
	var initial_state: Dictionary = _normalize_initial_state(manifest.get("initial_state", {}))
	if manifest_raw is Dictionary and manifest_raw.get("terminal_recovery") != null:
		manifest["terminal_recovery"] = manifest_raw.terminal_recovery.duplicate(true)
	manifest["initial_state"] = initial_state
	var compatibility: Dictionary = ReplayCompatibilityScript.new().evaluate_manifest(manifest)
	if not bool(compatibility.get("ok", false)):
		var compatibility_error: String = str(compatibility.get("error", compatibility.get("message", "Replay compatibility validation failed.")))
		push_error("[CombatReplayLoader] %s code=%s" % [compatibility_error, str(compatibility.get("code", "UNKNOWN"))])
		return _rejected_package(manifest, initial_state, compatibility)
	for warning in compatibility.get("warnings", []):
		push_warning("[CombatReplayLoader] %s" % str(warning))
	var arena_contract: Dictionary = CombatArenaRegistryScript.new().validate_replay_arena(
		str(manifest.get("arena_id", initial_state.get("arena_id", ""))),
		int(manifest.get("arena_version", initial_state.get("arena_version", 0))),
		str(manifest.get("arena_checksum", initial_state.get("arena_checksum", ""))),
	)
	if not bool(arena_contract.get("ok", false)):
		var contract_error: String = str(arena_contract.get("error", "Replay arena contract validation failed."))
		push_error("[CombatReplayLoader] %s" % contract_error)
		var contract_code := ReplayCompatibilityScript.ARENA_CHECKSUM_MISMATCH
		if int(manifest.get("arena_schema_version", 1)) != ReplayCompatibilityScript.CURRENT_ARENA_SCHEMA_VERSION:
			contract_code = ReplayCompatibilityScript.ARENA_SCHEMA_UNSUPPORTED
		return _rejected_package(manifest, initial_state, ReplayCompatibilityScript.error(contract_code, contract_error, "arena_checksum"))
	var raw_initial: Dictionary = _first_dict(_as_dictionary(manifest_raw), ["initial_state", "initialState"], {})
	var identity_contract: Dictionary = CombatArenaRegistryScript.new().validate_manifest_initial_identity(manifest, raw_initial)
	if not bool(identity_contract.get("ok", false)):
		var identity_error := str(identity_contract.get("error", "Replay arena identity mismatch."))
		push_error("[CombatReplayLoader] %s" % identity_error)
		return _rejected_package(manifest, initial_state, ReplayCompatibilityScript.error(ReplayCompatibilityScript.ARENA_CHECKSUM_MISMATCH, identity_error, "arena_id"))

	var summary: Dictionary = _normalize_summary(manifest.get("summary", {}))
	manifest["summary"] = summary

	var battle_uuid: String = str(manifest.get("battle_uuid", initial_state.get("battle_uuid", "")))
	var tick_rate: int = max(1, int(manifest.get("tick_rate", initial_state.get("tick_rate", 1))))
	var events: Array[Dictionary] = _normalize_events(
		_parse_input(event_chunk_input, "event chunk"),
		battle_uuid,
		tick_rate,
	)
	var checkpoints: Array[Dictionary] = _normalize_checkpoints(
		_parse_input(checkpoint_input, "checkpoint payload", []),
		battle_uuid,
	)
	var traversal_enabled := bool(compatibility.get("arena_traversal_v1", false))
	var event_compatibility: Dictionary = ReplayCompatibilityScript.new().validate_events(events, int(manifest.get("event_schema_version", 1)), traversal_enabled)
	if not bool(event_compatibility.get("ok", false)):
		push_error("[CombatReplayLoader] %s" % str(event_compatibility.get("error", "Replay event validation failed.")))
		return _rejected_package(manifest, initial_state, event_compatibility)
	var checkpoint_compatibility: Dictionary = ReplayCompatibilityScript.new().validate_checkpoints(checkpoints, compatibility)
	if not bool(checkpoint_compatibility.get("ok", false)):
		push_error("[CombatReplayLoader] %s" % str(checkpoint_compatibility.get("error", "Replay checkpoint validation failed.")))
		return _rejected_package(manifest, initial_state, checkpoint_compatibility)
	if traversal_enabled:
		var traversal_validation: Dictionary = preload("res://scripts/combat_replay/ReplayTraversalContract.gd").new().validate_candidate(manifest, events, checkpoints, arena_contract)
		if not bool(traversal_validation.get("ok", false)):
			return _rejected_package(manifest, initial_state, ReplayCompatibilityScript.error(ReplayCompatibilityScript.MALFORMED_EVENT_PAYLOAD, str(traversal_validation.get("error", "Invalid traversal replay."))))

	if summary.get("battle_uuid", "") == "":
		summary["battle_uuid"] = battle_uuid
	if int(summary.get("total_events", 0)) <= 0:
		summary["total_events"] = events.size()
	if int(summary.get("total_ticks", 0)) <= 0:
		summary["total_ticks"] = _derive_total_ticks(events, checkpoints)
	manifest["summary"] = summary

	if int(manifest.get("event_count", 0)) <= 0:
		manifest["event_count"] = events.size()
	if (manifest.get("checkpoint_ticks", []) as Array).is_empty():
		manifest["checkpoint_ticks"] = _checkpoint_ticks(checkpoints)

	var warnings: Array[String] = []
	if int(manifest.get("event_count", 0)) != events.size():
		warnings.append(
			"Manifest event_count=%d but normalized event count=%d." % [
				int(manifest.get("event_count", 0)),
				events.size(),
			]
		)
	if int(summary.get("total_events", 0)) != events.size():
		warnings.append(
			"Summary total_events=%d but normalized event count=%d." % [
				int(summary.get("total_events", 0)),
				events.size(),
			]
		)
	if int(summary.get("total_ticks", 0)) < _derive_total_ticks(events, checkpoints):
		warnings.append("Summary total_ticks is behind the latest event/checkpoint tick.")

	for warning: String in warnings:
		push_warning("[CombatReplayLoader] %s" % warning)

	return {
		"ok": true,
		"manifest": manifest,
		"initial_state": initial_state,
		"summary": summary,
		"events": events,
		"checkpoints": checkpoints,
		"world_bounds_cm": _derive_world_bounds_cm(initial_state, events, checkpoints),
		"warnings": warnings,
		"arena_contract": arena_contract,
		"compatibility": compatibility,
	}


func _rejected_package(manifest: Dictionary, initial_state: Dictionary, failure: Dictionary) -> Dictionary:
	return {
		"ok": false,
		"error": str(failure.get("error", failure.get("message", "Replay compatibility validation failed."))),
		"code": str(failure.get("code", "REPLAY_UNSUPPORTED")),
		"compatibility": failure.duplicate(true),
		"manifest": manifest,
		"initial_state": initial_state,
		"events": [],
		"checkpoints": [],
		"warnings": [],
	}


func _parse_input(input_value: Variant, label: String, default_value: Variant = null) -> Variant:
	if input_value == null:
		return default_value
	if input_value is Dictionary or input_value is Array:
		return input_value

	var raw_text: String = str(input_value).strip_edges()
	if raw_text == "":
		return default_value

	if FileAccess.file_exists(raw_text):
		raw_text = _read_file_text(raw_text, label)
	elif raw_text.begins_with("res://") or raw_text.begins_with("user://"):
		if not FileAccess.file_exists(raw_text):
			push_error("[CombatReplayLoader] %s file not found: %s" % [label, raw_text])
			return default_value
		raw_text = _read_file_text(raw_text, label)

	var parsed: Variant = JSON.parse_string(raw_text)
	if parsed == null:
		push_error("[CombatReplayLoader] Failed to parse %s JSON." % label)
		return default_value
	return parsed


func _read_file_text(path: String, label: String) -> String:
	var file: FileAccess = FileAccess.open(path, FileAccess.READ)
	if file == null:
		push_error("[CombatReplayLoader] Failed to open %s file: %s" % [label, path])
		return ""
	return file.get_as_text()


func _normalize_manifest(raw_manifest: Variant) -> Dictionary:
	var source: Dictionary = _as_dictionary(raw_manifest)
	var initial_state: Dictionary = _normalize_initial_state(
		_first_dict(source, ["initial_state", "initialState"], {})
	)
	var summary: Dictionary = _normalize_summary(
		_first_dict(source, ["summary", "battle_summary", "battleSummary"], {})
	)

	var battle_uuid: String = _first_string(source, ["battle_uuid", "battleUuid"], initial_state.get("battle_uuid", ""))
	var mode: String = _first_string(source, ["mode"], initial_state.get("mode", "combat_v2_debug"))
	var arena_id: String = _first_string(source, ["arena_id", "arenaId"], initial_state.get("arena_id", "debug_arena"))
	var arena_version: int = max(1, _first_int(source, ["arena_version", "arenaVersion"], int(initial_state.get("arena_version", 1))))
	var arena_checksum: String = _first_string(source, ["arena_checksum", "arenaChecksum"], initial_state.get("arena_checksum", ""))
	var tick_rate: int = max(1, _first_int(source, ["tick_rate", "tickRate"], int(initial_state.get("tick_rate", 1))))
	var version_presence := {
		"replay_schema_version": source.has("replay_schema_version") or source.has("replaySchemaVersion"),
		"event_schema_version": source.has("event_schema_version") or source.has("eventSchemaVersion"),
		"checkpoint_schema_version": source.has("checkpoint_schema_version") or source.has("checkpointSchemaVersion"),
		"arena_schema_version": source.has("arena_schema_version") or source.has("arenaSchemaVersion"),
	}

	var result: Dictionary = {
		"schema_version": max(1, _first_int(source, ["schema_version", "schemaVersion"], 1)),
		"battle_uuid": battle_uuid,
		"room_id": _first_nullable_int(source, ["room_id", "roomId"], initial_state.get("room_id", null)),
		"mode": mode,
		"arena_id": arena_id,
		"arena_version": arena_version,
		"arena_checksum": arena_checksum,
		"sim_version": _first_string(source, ["sim_version", "simVersion"], initial_state.get("sim_version", "combat_v2_debug")),
		"engine_version": _first_string(source, ["engine_version", "engineVersion"], initial_state.get("engine_version", "")),
		"event_schema_version": max(1, _first_int(source, ["event_schema_version", "eventSchemaVersion"], int(initial_state.get("event_schema_version", 1)))),
		"replay_schema_version": max(1, _first_int(source, ["replay_schema_version", "replaySchemaVersion"], int(initial_state.get("replay_schema_version", 1)))),
		"checkpoint_schema_version": _first_int(source, ["checkpoint_schema_version", "checkpointSchemaVersion"], int(initial_state.get("checkpoint_schema_version", 1))),
		"arena_schema_version": max(1, _first_int(source, ["arena_schema_version", "arenaSchemaVersion"], int(initial_state.get("arena_schema_version", arena_version)))),
		"tick_rate": tick_rate,
		"seed_fingerprint": _first_string(source, ["seed_fingerprint", "seedFingerprint"], initial_state.get("seed_fingerprint", "debug-seed")),
		"snapshot_checksum": _first_string(source, ["snapshot_checksum", "snapshotChecksum"], initial_state.get("snapshot_checksum", "debug-snapshot")),
		"initial_state": initial_state,
		"summary": summary,
		"event_count": max(0, _first_int(source, ["event_count", "eventCount"], 0)),
		"checkpoint_ticks": _to_int_array(source.get("checkpoint_ticks", [])),
		"presentation_defaults": _first_dict(source, ["presentation_defaults", "presentationDefaults"], {}),
		"_version_presence": version_presence,
	}
	for key in ["anatomy_version", "zone_order", "combat_profile", "required_capabilities"]:
		if source.has(key):
			result[key] = source[key]
	return result


func _normalize_initial_state(raw_state: Variant) -> Dictionary:
	var source: Dictionary = _as_dictionary(raw_state)
	var participants: Array[Dictionary] = []
	var raw_participants: Array = _first_array(source, ["participants", "combatants"], [])
	for raw_participant in raw_participants:
		if not (raw_participant is Dictionary):
			continue
		var participant: Dictionary = raw_participant
		var normalized: Dictionary = {
			"combatant_id": _first_string(participant, ["combatant_id", "combatantId", "id"], ""),
			"hero_id": max(0, _first_int(participant, ["hero_id", "heroId"], 0)),
			"user_id": max(0, _first_int(participant, ["user_id", "userId"], 0)),
			"team_id": _first_string(participant, ["team_id", "teamId"], "?"),
			"slot_index": max(0, _first_int(participant, ["slot_index", "slotIndex"], 0)),
			"display_name": _first_string(participant, ["display_name", "displayName", "name"], ""),
			"max_hp": max(1, _first_int(participant, ["max_hp", "maxHp"], max(1, _first_int(participant, ["starting_hp", "hp"], 1)))),
			"starting_hp": max(0, _first_int(participant, ["starting_hp", "hp", "startingHp"], _first_int(participant, ["max_hp", "maxHp"], 1))),
			"stamina_base": max(0, _first_int(participant, ["stamina_base", "staminaBase"], _first_int(participant, ["starting_stamina", "stamina"], 0))),
			"starting_stamina": max(0, _first_int(participant, ["starting_stamina", "stamina", "startingStamina"], _first_int(participant, ["stamina_base", "staminaBase"], 0))),
			"spawn_x_cm": _first_int(participant, ["spawn_x_cm", "spawnXCm", "position_x_cm", "positionXcm"], 0),
			"spawn_z_cm": _first_int(participant, ["spawn_z_cm", "spawnZCm", "position_z_cm", "positionZcm"], 0),
			"spawn_facing_deg": _first_int(participant, ["spawn_facing_deg", "spawnFacingDeg", "facing_deg", "facingDeg"], 0),
			"skills": _first_array(participant, ["skills"], []),
			# Client-only diagnostics are already persisted as part of the immutable
			# Combat V2 participant snapshot. Preserve them for visual resolvers;
			# they do not participate in compatibility, state, or event authority.
			"snapshot_diagnostics": _first_dict(participant, ["snapshot_diagnostics", "snapshotDiagnostics"], {}),
		}
		if normalized["display_name"] == "":
			normalized["display_name"] = "%s/%s" % [
				str(normalized["combatant_id"]),
				str(normalized["hero_id"]),
			]
		for key in ["anatomy_version", "zone_order", "zone_trauma", "injuries", "hero_stat_contract", "health_base", "stamina_base", "defense_base", "vision_base", "speed_base", "agility_base", "luck_base", "willpower_base", "equipment_bonus", "perk_bonus"]:
			if participant.has(key):
				normalized[key] = participant[key]
		participants.append(normalized)

	var result: Dictionary = {
		"schema_version": max(1, _first_int(source, ["schema_version", "schemaVersion"], 1)),
		"battle_uuid": _first_string(source, ["battle_uuid", "battleUuid"], ""),
		"room_id": _first_nullable_int(source, ["room_id", "roomId"], null),
		"mode": _first_string(source, ["mode"], "combat_v2_debug"),
		"arena_id": _first_string(source, ["arena_id", "arenaId"], "debug_arena"),
		"arena_version": max(1, _first_int(source, ["arena_version", "arenaVersion"], 1)),
		"arena_checksum": _first_string(source, ["arena_checksum", "arenaChecksum"], ""),
		"tick_rate": max(1, _first_int(source, ["tick_rate", "tickRate"], 1)),
		"sim_version": _first_string(source, ["sim_version", "simVersion"], "combat_v2_debug"),
		"engine_version": _first_string(source, ["engine_version", "engineVersion"], ""),
		"event_schema_version": max(1, _first_int(source, ["event_schema_version", "eventSchemaVersion"], 1)),
		"replay_schema_version": max(1, _first_int(source, ["replay_schema_version", "replaySchemaVersion"], 1)),
		"checkpoint_schema_version": _first_int(source, ["checkpoint_schema_version", "checkpointSchemaVersion"], 1),
		"arena_schema_version": max(1, _first_int(source, ["arena_schema_version", "arenaSchemaVersion"], int(source.get("arena_version", 1)))),
		"snapshot_checksum": _first_string(source, ["snapshot_checksum", "snapshotChecksum"], "debug-snapshot"),
		"seed_fingerprint": _first_string(source, ["seed_fingerprint", "seedFingerprint"], "debug-seed"),
		"team_a_user_ids": _to_int_array(source.get("team_a_user_ids", [])),
		"team_b_user_ids": _to_int_array(source.get("team_b_user_ids", [])),
		"team_directives": _first_dict(source, ["team_directives", "teamDirectives"], {}),
		"participants": participants,
		"build_warnings": _to_string_array(source.get("build_warnings", [])),
	}
	for key in ["anatomy_version", "zone_order", "combat_profile", "required_capabilities"]:
		if source.has(key):
			result[key] = source[key]
	return result


func _normalize_summary(raw_summary: Variant) -> Dictionary:
	var source: Dictionary = _as_dictionary(raw_summary)
	return {
		"schema_version": max(1, _first_int(source, ["schema_version", "schemaVersion"], 1)),
		"battle_uuid": _first_string(source, ["battle_uuid", "battleUuid"], ""),
		"status": _first_string(source, ["status"], "completed"),
		"winner_team": source.get("winner_team") if _first_int(source, ["schema_version"], 1) == 3 else _first_string(source, ["winner_team", "winnerTeam"], ""),
		"total_ticks": max(0, _first_int(source, ["total_ticks", "totalTicks"], 0)),
		"total_events": max(0, _first_int(source, ["total_events", "totalEvents"], 0)),
		"team_a_survivor_ids": _to_string_array(source.get("team_a_survivor_ids", [])),
		"team_b_survivor_ids": _to_string_array(source.get("team_b_survivor_ids", [])),
		"top_damage_combatant_id": _first_string(source, ["top_damage_combatant_id", "topDamageCombatantId"], ""),
		"notes": _to_string_array(source.get("notes", [])),
	}


func _normalize_events(
	raw_events: Variant,
	default_battle_uuid: String,
	tick_rate: int,
) -> Array[Dictionary]:
	var source_events: Array = []
	if raw_events is Array:
		source_events = raw_events
	elif raw_events is Dictionary:
		var raw_dict: Dictionary = raw_events
		if raw_dict.has("event_type") or raw_dict.has("type"):
			source_events = [raw_dict]
		else:
			source_events = _first_array(raw_dict, ["events", "items", "chunk", "event_chunk"], [])
			if source_events.is_empty():
				var raw_chunks: Array = _first_array(raw_dict, ["chunks", "event_chunks"], [])
				for raw_chunk in raw_chunks:
					if raw_chunk is Dictionary:
						var chunk_dict: Dictionary = raw_chunk
						source_events.append_array(_first_array(chunk_dict, ["events", "items"], []))
					elif raw_chunk is Array:
						source_events.append_array(raw_chunk)
	else:
		push_error("[CombatReplayLoader] Event chunk payload must decode into an Array or Dictionary.")

	var normalized: Array[Dictionary] = []
	var fallback_seq: int = 0
	for raw_event in source_events:
		if not (raw_event is Dictionary):
			continue
		var event_dict: Dictionary = raw_event
		# The canonical Raid HTTP projection serializes SQLAlchemy JSON columns
		# with their durable *_json names.  Accept those names here while keeping
		# the normalized Replay contract stable for every caller.
		var payload: Dictionary = _first_dict(event_dict, ["payload", "payload_json", "data"], {})
		var tick: int = max(0, _first_int(event_dict, ["tick"], 0))
		var event_time_ms: int = _first_int(event_dict, ["time_ms", "timeMs"], tick * 1000 / max(1, tick_rate))
		var target_ids: Array[String] = _extract_target_ids(event_dict, payload)
		var actor_id: String = _extract_actor_id(event_dict)
		var normalized_event: Dictionary = {
			"schema_version": max(1, _first_int(event_dict, ["schema_version", "event_schema_version", "schemaVersion"], 1)),
			"critical": bool(event_dict.get("critical", false)),
			"battle_uuid": _first_string(event_dict, ["battle_uuid", "battleUuid"], default_battle_uuid),
			"seq": max(0, _first_int(event_dict, ["seq"], fallback_seq)),
			"tick": tick,
			"time_ms": max(0, event_time_ms),
			"phase": _first_string(event_dict, ["phase"], "ENGAGEMENT"),
			"event_type": _normalize_event_type(event_dict),
			"actor_combatant_id": actor_id,
			"target_ids": target_ids,
			"position_x_cm": _extract_position_component(event_dict, payload, "x"),
			"position_z_cm": _extract_position_component(event_dict, payload, "z"),
			"facing_deg": _first_nullable_int(event_dict, ["facing_deg", "facingDeg"], _first_nullable_int(payload, ["facing_deg", "facingDeg"], null)),
			"importance": max(0, _first_int(event_dict, ["importance"], 0)),
			"cinematic_tags": _to_string_array(event_dict.get("cinematic_tags", event_dict.get("cinematic_tags_json", []))),
			"presentation_hints": _first_dict(event_dict, ["presentation_hints", "presentation_hints_json", "presentationHints"], {}),
			"payload": payload,
			"raw": event_dict.duplicate(true),
		}
		normalized.append(normalized_event)
		fallback_seq += 1

	normalized.sort_custom(Callable(self, "_sort_events"))
	return normalized


func _normalize_checkpoints(raw_checkpoints: Variant, default_battle_uuid: String) -> Array[Dictionary]:
	var source_checkpoints: Array = []
	if raw_checkpoints is Array:
		source_checkpoints = raw_checkpoints
	elif raw_checkpoints is Dictionary:
		var raw_dict: Dictionary = raw_checkpoints
		if raw_dict.has("tick") and raw_dict.has("seq_after"):
			source_checkpoints = [raw_dict]
		else:
			source_checkpoints = _first_array(raw_dict, ["checkpoints", "items"], [])

	var normalized: Array[Dictionary] = []
	for raw_checkpoint in source_checkpoints:
		if not (raw_checkpoint is Dictionary):
			continue
		var checkpoint: Dictionary = raw_checkpoint
		normalized.append(
			{
				"schema_version": max(1, _first_int(checkpoint, ["schema_version", "checkpoint_schema_version", "schemaVersion"], 1)),
				"checkpoint_schema_version": _first_int(checkpoint, ["checkpoint_schema_version", "checkpointSchemaVersion"], 1),
				"battle_uuid": _first_string(checkpoint, ["battle_uuid", "battleUuid"], default_battle_uuid),
				"tick": max(0, _first_int(checkpoint, ["tick"], 0)),
				"seq_after": max(0, _first_int(checkpoint, ["seq_after", "seqAfter"], 0)),
				"combatant_states": _extract_checkpoint_states(checkpoint),
				"arena_state": _first_dict(checkpoint, ["arena_state", "arena_state_json", "arenaState"], {}),
				"metadata": _first_dict(checkpoint, ["metadata", "metadata_json"], {}),
			}
		)

	normalized.sort_custom(Callable(self, "_sort_checkpoints"))
	return normalized


func _extract_checkpoint_states(checkpoint: Dictionary) -> Array[Dictionary]:
	var states: Array[Dictionary] = []
	var raw_states: Array = _first_array(checkpoint, ["combatant_states", "combatant_states_json", "combatantStates"], [])
	for raw_state in raw_states:
		if raw_state is Dictionary:
			states.append(raw_state)
	return states


func _checkpoint_ticks(checkpoints: Array[Dictionary]) -> Array[int]:
	var ticks: Array[int] = []
	for checkpoint: Dictionary in checkpoints:
		ticks.append(int(checkpoint.get("tick", 0)))
	return ticks


func _derive_total_ticks(events: Array[Dictionary], checkpoints: Array[Dictionary]) -> int:
	var total_ticks: int = 0
	for event: Dictionary in events:
		total_ticks = max(total_ticks, int(event.get("tick", 0)))
	for checkpoint: Dictionary in checkpoints:
		total_ticks = max(total_ticks, int(checkpoint.get("tick", 0)))
	return total_ticks


func _derive_world_bounds_cm(
	initial_state: Dictionary,
	events: Array[Dictionary],
	checkpoints: Array[Dictionary],
) -> Dictionary:
	var has_point: bool = false
	var min_x: int = 0
	var max_x: int = 0
	var min_z: int = 0
	var max_z: int = 0

	var participants: Array = initial_state.get("participants", [])
	for participant: Dictionary in participants:
		var point: Vector2 = Vector2(
			float(int(participant.get("spawn_x_cm", 0))),
			float(int(participant.get("spawn_z_cm", 0))),
		)
		if not has_point:
			min_x = int(point.x)
			max_x = int(point.x)
			min_z = int(point.y)
			max_z = int(point.y)
			has_point = true
		else:
			min_x = min(min_x, int(point.x))
			max_x = max(max_x, int(point.x))
			min_z = min(min_z, int(point.y))
			max_z = max(max_z, int(point.y))

	for event: Dictionary in events:
		var payload: Dictionary = event.get("payload", {})
		var points: Array[Vector2] = []
		if event.get("position_x_cm", null) != null and event.get("position_z_cm", null) != null:
			points.append(
				Vector2(
					float(int(event.get("position_x_cm", 0))),
					float(int(event.get("position_z_cm", 0))),
				)
			)
		points.append_array(_payload_positions(payload))
		for point: Vector2 in points:
			if not has_point:
				min_x = int(point.x)
				max_x = int(point.x)
				min_z = int(point.y)
				max_z = int(point.y)
				has_point = true
			else:
				min_x = min(min_x, int(point.x))
				max_x = max(max_x, int(point.x))
				min_z = min(min_z, int(point.y))
				max_z = max(max_z, int(point.y))

	for checkpoint: Dictionary in checkpoints:
		var combatant_states: Array = checkpoint.get("combatant_states", [])
		for combatant_state: Dictionary in combatant_states:
			var point: Vector2 = Vector2(
				float(int(combatant_state.get("position_x_cm", 0))),
				float(int(combatant_state.get("position_z_cm", 0))),
			)
			if not has_point:
				min_x = int(point.x)
				max_x = int(point.x)
				min_z = int(point.y)
				max_z = int(point.y)
				has_point = true
			else:
				min_x = min(min_x, int(point.x))
				max_x = max(max_x, int(point.x))
				min_z = min(min_z, int(point.y))
				max_z = max(max_z, int(point.y))

	if not has_point:
		min_x = 0
		max_x = 1000
		min_z = 0
		max_z = 600

	var width: int = max(200, max_x - min_x)
	var height: int = max(200, max_z - min_z)
	var pad_x: int = max(120, int(round(width * 0.10)))
	var pad_z: int = max(120, int(round(height * 0.10)))

	return {
		"min_x_cm": min_x - pad_x,
		"max_x_cm": max_x + pad_x,
		"min_z_cm": min_z - pad_z,
		"max_z_cm": max_z + pad_z,
	}


func _payload_positions(payload: Dictionary) -> Array[Vector2]:
	var positions: Array[Vector2] = []
	for key in ["from", "to", "spawn_position", "impact_position", "position"]:
		var point: Dictionary = _as_dictionary(payload.get(key, {}))
		if point.is_empty():
			continue
		if point.has("x") and point.has("z"):
			positions.append(Vector2(float(int(point.get("x", 0))), float(int(point.get("z", 0)))))
	return positions


func _extract_target_ids(event_dict: Dictionary, payload: Dictionary) -> Array[String]:
	var target_ids: Array[String] = []
	for raw_target in _first_array(event_dict, ["target_ids", "target_ids_json", "targets"], []):
		var target_id: String = ""
		if raw_target is Dictionary:
			var target_dict: Dictionary = raw_target
			target_id = _first_string(target_dict, ["combatant_id", "combatantId", "target_id", "targetId", "id"], "")
		else:
			target_id = str(raw_target).strip_edges()
		if target_id != "":
			target_ids.append(target_id)
	if target_ids.is_empty():
		var primary_target: String = _first_string(payload, ["target_id", "targetId", "victim_id", "victimId"], "")
		if primary_target != "":
			target_ids.append(primary_target)
	return target_ids


func _extract_actor_id(event_dict: Dictionary) -> String:
	if event_dict.get("actor", null) is Dictionary:
		var actor_dict: Dictionary = _as_dictionary(event_dict.get("actor", {}))
		return _first_string(actor_dict, ["combatant_id", "combatantId", "id"], "")
	return _first_string(event_dict, ["actor_combatant_id", "actorCombatantId", "actor_id", "actorId", "actor"], "")


func _extract_position_component(event_dict: Dictionary, payload: Dictionary, axis: String) -> Variant:
	var event_key: String = "position_%s_cm" % axis
	var value: Variant = event_dict.get(event_key, null)
	if value != null:
		return int(value)
	for key in ["to", "spawn_position", "impact_position", "position", "from"]:
		var point: Dictionary = _as_dictionary(payload.get(key, {}))
		if point.has(axis):
			return int(point.get(axis, 0))
	return null


func _normalize_event_type(event_dict: Dictionary) -> String:
	var raw_type: String = _first_string(event_dict, ["event_type", "eventType", "type"], "")
	return raw_type.to_upper()


func _sort_events(a: Dictionary, b: Dictionary) -> bool:
	var a_tick: int = int(a.get("tick", 0))
	var b_tick: int = int(b.get("tick", 0))
	if a_tick == b_tick:
		return int(a.get("seq", 0)) < int(b.get("seq", 0))
	return a_tick < b_tick


func _sort_checkpoints(a: Dictionary, b: Dictionary) -> bool:
	var a_tick: int = int(a.get("tick", 0))
	var b_tick: int = int(b.get("tick", 0))
	if a_tick == b_tick:
		return int(a.get("seq_after", 0)) < int(b.get("seq_after", 0))
	return a_tick < b_tick


func _first_string(source: Dictionary, keys: Array, default_value: String = "") -> String:
	for key in keys:
		if not source.has(key):
			continue
		var text: String = str(source.get(key, "")).strip_edges()
		if text != "":
			return text
	return default_value


func _first_int(source: Dictionary, keys: Array, default_value: int = 0) -> int:
	for key in keys:
		if not source.has(key):
			continue
		var value: int = _to_int(source.get(key, default_value), default_value)
		return value
	return default_value


func _first_nullable_int(source: Dictionary, keys: Array, default_value: Variant = null) -> Variant:
	for key in keys:
		if not source.has(key):
			continue
		var value: Variant = source.get(key, default_value)
		if value == null or str(value).strip_edges() == "":
			return null
		return _to_int(value, 0)
	return default_value


func _first_array(source: Dictionary, keys: Array, default_value: Array = []) -> Array:
	for key in keys:
		if source.get(key, null) is Array:
			return source.get(key, [])
	return default_value


func _first_dict(source: Dictionary, keys: Array, default_value: Dictionary = {}) -> Dictionary:
	for key in keys:
		if source.get(key, null) is Dictionary:
			return source.get(key, {})
	return default_value


func _to_int(value: Variant, default_value: int = 0) -> int:
	if value is bool:
		return default_value
	if value is int:
		return int(value)
	if value is float:
		return int(round(float(value)))
	var text: String = str(value).strip_edges()
	if text == "":
		return default_value
	return int(text) if text.is_valid_int() else default_value


func _to_string_array(raw_items: Variant) -> Array[String]:
	var items: Array[String] = []
	if not (raw_items is Array):
		return items
	for raw_item in raw_items:
		var text: String = str(raw_item).strip_edges()
		if text != "":
			items.append(text)
	return items


func _to_int_array(raw_items: Variant) -> Array[int]:
	var items: Array[int] = []
	if not (raw_items is Array):
		return items
	for raw_item in raw_items:
		items.append(_to_int(raw_item, 0))
	return items


func _as_dictionary(value: Variant) -> Dictionary:
	return value if value is Dictionary else {}
