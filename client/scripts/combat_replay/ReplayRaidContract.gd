extends RefCounted

const PROFILE := "raid_full_hero_v2"
const PRECISION_PROFILE := "raid_full_hero_v2_precision_v1"
const PRECISION_POLICY := "exact_sources_consensus_rounding_v1"
const RATIONAL_PROFILE := "raid_full_hero_v2_precision_v2"
const RATIONAL_POLICY := "exact_sources_rational_coefficients_v2"
const EXECUTION_CAPABILITY := "deterministic_ai_geometry_v1"
const TACTICAL_CAPABILITY := "deterministic_tactical_path_v1"
const CAUSAL_CAPABILITY := "producer_attested_causal_v1"
const SCALABLE_CAUSAL_CAPABILITY := "scalable_causal_v1"
const EFFICIENT_CAUSAL_CAPABILITY := "efficient_causal_verification_v1"
const EFFICIENT_PRODUCER_CAPABILITY := "efficient_combat_producer_v1"
const RATIONAL_REGISTRY_SHA := "255b5c971af5465bc0960f0da893ffec2987e18998af065163c5b8ee0882fd2d"
const CAPS := ["effective_primary_v1", "required_abilities_v1", "raid_outcome_v1", "unmitigated_hot_v1"]
const KEYS := ["schema_version", "replay_schema_version", "event_schema_version", "checkpoint_schema_version", "anatomy_version"]
const VERSIONS := [3, 3, 2, 2, 2]
const PRIMARY := ["health", "stamina", "defense", "vision", "speed", "agility", "luck", "willpower"]

static func version_is(value: Variant, expected: int) -> bool:
	return (value is int or value is float) and value == expected

static func public_tree_safe(value: Variant) -> bool:
	if value is Dictionary:
		for key in value:
			if not public_tree_safe(value[key]):
				return false
	elif value is Array:
		for item in value:
			if not public_tree_safe(item):
				return false
	elif value is int or value is float:
		return is_finite(float(value)) and abs(float(value)) <= 9007199254740991.0
	return true

static func recovery_transport(rows: Variant, checkpoint: bool) -> Variant:
	# Lossless ORM column aliases only. No coercion, sorting or invented values.
	if not rows is Array:
		return null
	var result: Array = []
	var aliases := {"event_schema_version": "schema_version", "payload_json": "payload", "target_ids_json": "target_ids", "presentation_hints_json": "presentation_hints", "cinematic_tags_json": "cinematic_tags"}
	if checkpoint:
		aliases = {"combatant_states_json": "combatant_states", "arena_state_json": "arena_state", "metadata_json": "metadata"}
	for value in rows:
		if not value is Dictionary:
			return null
		var row: Dictionary = value.duplicate(true)
		for alias in aliases:
			if row.has(alias):
				if row.has(aliases[alias]) and row[aliases[alias]] != row[alias]:
					return null
				row[aliases[alias]] = row[alias]
				row.erase(alias)
		if checkpoint and not row.has("schema_version") and row.has("checkpoint_schema_version"):
			row["schema_version"] = row.checkpoint_schema_version
		result.append(row)
	return result

static func recovery_error(manifest: Dictionary, events: Variant, checkpoints: Variant) -> String:
	var envelope: Variant = manifest.get("terminal_recovery")
	var tactical: bool = TACTICAL_CAPABILITY in manifest.get("required_capabilities", [])
	if envelope == null:
		return "Missing terminal recovery record." if tactical and manifest.get("summary", {}).get("status") == "cancelled" else ""
	if not tactical or not envelope is Dictionary or envelope.size() != 3 or envelope.get("version") != "terminal_recovery_v1":
		return "Unsupported terminal recovery envelope."
	events = recovery_transport(events, false)
	checkpoints = recovery_transport(checkpoints, true)
	if not envelope.get("record_json") is String or not envelope.get("sha256") is String or envelope.record_json.sha256_text() != envelope.sha256:
		return "Invalid terminal recovery checksum."
	var record: Variant = JSON.parse_string(envelope.record_json)
	if not record is Dictionary or record.size() != 15 or not record.has_all(["battle_uuid", "initial_json", "initial_sha256", "source_sha256", "policy", "registry_sha256", "error", "failure_tick", "safe_tick", "safe_seq_after", "final_state_status", "final_state_available", "verified_prefix_only", "events", "checkpoint"]):
		return "Malformed terminal recovery record."
	if not public_tree_safe(record) or not record.final_state_available is bool or not record.verified_prefix_only is bool or record.final_state_available != false or record.verified_prefix_only != true:
		return "Invalid recovery availability."
	if not record.initial_json is String or record.initial_json.sha256_text() != record.initial_sha256 or JSON.parse_string(record.initial_json) != manifest.initial_state or record.battle_uuid != manifest.battle_uuid:
		return "Recovery initial identity mismatch."
	if record.policy != RATIONAL_POLICY or record.registry_sha256 != RATIONAL_REGISTRY_SHA or not record.source_sha256 is String or record.source_sha256.length() != 64:
		return "Recovery source/policy mismatch."
	for character in record.source_sha256:
		if character not in "0123456789abcdef":
			return "Invalid recovery source digest."
	for key in ["failure_tick", "safe_tick", "safe_seq_after"]:
		if not (record[key] is int or record[key] is float) or record[key] < 0 or record[key] != floor(record[key]):
			return "Invalid recovery boundary."
	if record.safe_tick > record.failure_tick or not record.error is Dictionary or record.error.size() != 2 or not record.error.get("code") is String or record.error.code.is_empty() or not record.error.get("detail") is String or record.error.detail.is_empty():
		return "Missing original failure."
	if not events is Array or not checkpoints is Array or not record.events is Array or events.size() != record.safe_seq_after + 1 or events.slice(0, -1) != record.events:
		return "Recovery prefix mismatch."
	var last_tick := 0
	for i in range(record.events.size()):
		var event: Variant = record.events[i]
		if not event is Dictionary or event.get("seq") != i or event.get("battle_uuid") != record.battle_uuid or event.get("event_type") == "BATTLE_ENDED" or event.get("tick", -1) < last_tick or event.get("tick", -1) > record.safe_tick:
			return "Invalid recovery prefix order."
		last_tick = int(event.tick)
	var ticks: Array = []
	if record.checkpoint == null:
		if record.final_state_status != "UNAVAILABLE" or not record.events.is_empty() or record.safe_tick != 0 or not checkpoints.is_empty():
			return "Unavailable recovery must not invent state."
	else:
		var cp: Variant = record.checkpoint
		if not cp is Dictionary or checkpoints != [cp] or record.final_state_status != "LAST_VALID_CHECKPOINT_ONLY" or cp.get("battle_uuid") != record.battle_uuid or cp.get("tick") != record.safe_tick or cp.get("seq_after") != record.safe_seq_after or cp.get("metadata") != {"checkpoint_kind": "last_valid_recovery", "final_state_available": false}:
			return "Recovery checkpoint mismatch."
		ticks = [record.safe_tick]
	var summary: Dictionary = manifest.get("summary", {})
	if summary.get("status") != "cancelled" or summary.get("winner_team") != null or summary.get("total_ticks") != record.failure_tick or summary.get("total_events") != events.size() or manifest.get("event_count") != events.size() or manifest.get("checkpoint_ticks") != ticks or summary.get("team_a_survivor_ids", []) != [] or summary.get("team_b_survivor_ids", []) != [] or summary.get("top_damage_combatant_id") != null:
		return "Recovery summary must be cancellation with no winner."
	var terminal: Variant = events.back()
	var expected_payload := {"winner_team": null, "end_reason": "technical_failure", "recovery_sha256": envelope.sha256, "final_state_status": record.final_state_status, "final_state_available": false, "verified_prefix_only": true, "error_code": record.error.code}
	if not terminal is Dictionary or terminal.get("event_type") != "BATTLE_ENDED" or terminal.get("battle_uuid") != record.battle_uuid or terminal.get("tick") != record.failure_tick or terminal.get("seq") != record.safe_seq_after or terminal.get("actor_combatant_id") != null or terminal.get("target_ids") != [] or terminal.get("position_x_cm") != null or terminal.get("position_z_cm") != null or terminal.get("payload") != expected_payload:
		return "Invalid minimal recovery terminal."
	return ""

static func manifest_error(manifest: Dictionary, allow_experimental_pvp_traversal: bool = true) -> String:
	var initial: Variant = manifest.get("initial_state", {})
	# PvP normally has no Raid profile. Treat its negotiated capability list
	# separately instead of misclassifying any nonempty list as a Raid. The
	# traversal candidate remains disabled in production until server support,
	# versioning, interruption semantics and persisted replay are verified.
	if initial is Dictionary and str(manifest.get("mode", "")) in ["one_v_one", "five_v_five"] and manifest.get("combat_profile") == null and initial.get("combat_profile") == null:
		if version_is(manifest.get("replay_schema_version"), 3) or version_is(initial.get("replay_schema_version"), 3):
			return "Unsupported PvP profile contract."
		var manifest_caps: Variant = manifest.get("required_capabilities", [])
		var initial_caps: Variant = initial.get("required_capabilities", [])
		if not manifest_caps is Array or not initial_caps is Array or manifest_caps != initial_caps:
			return "PvP capability contract mismatch."
		if manifest_caps.is_empty():
			return ""
		if allow_experimental_pvp_traversal and manifest_caps == ["arena_traversal_v1"] and manifest.get("mode") == "one_v_one" and initial.get("mode") == "one_v_one" and manifest.get("arena_id") == "signal_ring_v1" and initial.get("arena_id") == "signal_ring_v1" and version_is(manifest.get("replay_schema_version"), 2) and version_is(initial.get("replay_schema_version"), 2):
			return ""
		return "Unknown or unsupported mandatory PvP capability."
	var is_new: bool = version_is(manifest.get("replay_schema_version"), 3)
	for source in [manifest, initial]:
		if source is Dictionary and (source.get("combat_profile") != null or source.get("required_capabilities", []) != [] or version_is(source.get("replay_schema_version"), 3)):
			is_new = true
	if not is_new:
		return ""
	for source in [manifest, initial]:
		if not source is Dictionary:
			return "Missing Raid profile contract."
		for i in range(KEYS.size()):
			var v: Variant = source.get(KEYS[i])
			if not (v is int or v is float) or v != VERSIONS[i]:
				return "Unsupported Raid version tuple."
		if not source.get("combat_profile") is String or not source.get("required_capabilities") is Array or not source.get("mode") is String:
			return "Malformed Raid capability contract."
		var precision: bool = source.get("combat_profile") == PRECISION_PROFILE
		var rational: bool = source.get("combat_profile") == RATIONAL_PROFILE
		var expected_caps := CAPS + ["precision_numeric_v2"] if rational else (CAPS + ["precision_numeric_v1"] if precision else CAPS)
		if rational and source.get("required_capabilities") == expected_caps + [EXECUTION_CAPABILITY]:
			expected_caps = expected_caps + [EXECUTION_CAPABILITY]
		if rational and source.get("required_capabilities") == CAPS + ["precision_numeric_v2", EXECUTION_CAPABILITY, TACTICAL_CAPABILITY]:
			expected_caps = CAPS + ["precision_numeric_v2", EXECUTION_CAPABILITY, TACTICAL_CAPABILITY]
		if rational and source.get("required_capabilities") == CAPS + ["precision_numeric_v2", EXECUTION_CAPABILITY, TACTICAL_CAPABILITY, CAUSAL_CAPABILITY]:
			expected_caps = CAPS + ["precision_numeric_v2", EXECUTION_CAPABILITY, TACTICAL_CAPABILITY, CAUSAL_CAPABILITY]
		if rational and source.get("required_capabilities") == CAPS + ["precision_numeric_v2", EXECUTION_CAPABILITY, TACTICAL_CAPABILITY, CAUSAL_CAPABILITY, SCALABLE_CAUSAL_CAPABILITY]:
			expected_caps = CAPS + ["precision_numeric_v2", EXECUTION_CAPABILITY, TACTICAL_CAPABILITY, CAUSAL_CAPABILITY, SCALABLE_CAUSAL_CAPABILITY]
		if rational and source.get("required_capabilities") == CAPS + ["precision_numeric_v2", EXECUTION_CAPABILITY, TACTICAL_CAPABILITY, CAUSAL_CAPABILITY, SCALABLE_CAUSAL_CAPABILITY, EFFICIENT_CAUSAL_CAPABILITY]:
			expected_caps = CAPS + ["precision_numeric_v2", EXECUTION_CAPABILITY, TACTICAL_CAPABILITY, CAUSAL_CAPABILITY, SCALABLE_CAUSAL_CAPABILITY, EFFICIENT_CAUSAL_CAPABILITY]
		if rational and source.get("required_capabilities") == CAPS + ["precision_numeric_v2", EXECUTION_CAPABILITY, TACTICAL_CAPABILITY, CAUSAL_CAPABILITY, SCALABLE_CAUSAL_CAPABILITY, EFFICIENT_CAUSAL_CAPABILITY, EFFICIENT_PRODUCER_CAPABILITY]:
			expected_caps = CAPS + ["precision_numeric_v2", EXECUTION_CAPABILITY, TACTICAL_CAPABILITY, CAUSAL_CAPABILITY, SCALABLE_CAUSAL_CAPABILITY, EFFICIENT_CAUSAL_CAPABILITY, EFFICIENT_PRODUCER_CAPABILITY]
		if source.get("combat_profile") not in [PROFILE, PRECISION_PROFILE, RATIONAL_PROFILE] or source.get("required_capabilities") != expected_caps or source.get("mode") != "raid":
			return "Unknown or missing mandatory Raid capability."
	if manifest.get("combat_profile") != initial.get("combat_profile"):
		return "Raid profile mismatch."
	if manifest.get("required_capabilities") != initial.get("required_capabilities"):
		return "Raid execution capability mismatch."
	if initial.get("combat_profile") in [PRECISION_PROFILE, RATIONAL_PROFILE] and not public_tree_safe(manifest):
		return "Unsafe precision profile public number."
	if not initial.get("participants") is Array or initial.participants.is_empty():
		return "Missing canonical Raid participants."
	for actor in initial.participants:
		if not actor is Dictionary:
			return "Malformed Raid participant."
		var contract: Variant = actor.get("hero_stat_contract")
		if not contract is Dictionary or not contract.get("profile") is String or contract.get("profile") != initial.get("combat_profile") or not version_is(contract.get("version"), 1):
			return "Missing effective primary contract."
		var rational: bool = contract.get("profile") == RATIONAL_PROFILE
		var precision: bool = contract.get("profile") in [PRECISION_PROFILE, RATIONAL_PROFILE]
		if contract.size() != (9 if precision else 8) or not contract.has_all(["profile", "version", "innate", "equipment", "perks", "effective", "derived", "generation_level"]):
			return "Unknown effective primary contract fields."
		if precision:
			var policy: Variant = contract.get("numeric_policy")
			if not policy is Dictionary or policy.get("id") != (RATIONAL_POLICY if rational else PRECISION_POLICY) or not version_is(policy.get("version"), 2 if rational else 1):
				return "Unknown numeric policy."
			if policy.size() != (8 if rational else 4) or not policy.get("source_modifiers") is Array or not policy.get("source_checksum") is String or policy.source_checksum.length() != 64:
				return "Malformed numeric provenance."
			if rational:
				if not policy.get("registry_json") is String or policy.get("registry_checksum") != RATIONAL_REGISTRY_SHA or policy.registry_json.sha256_text() != RATIONAL_REGISTRY_SHA:
					return "Unknown coefficient registry."
				if not policy.get("runtime_sources") is Array or not policy.get("runtime_checksum") is String or policy.runtime_checksum.length() != 64:
					return "Malformed runtime provenance."
		for layer in ["innate", "equipment", "effective"]:
			var values: Variant = contract.get(layer)
			if not values is Dictionary or values.size() != 8:
				return "Invalid primary layer."
			for key in PRIMARY:
				var v: Variant = values.get(key)
				if not (v is int or v is float) or not is_finite(float(v)) or abs(float(v)) > 9007199254740991.0 or float(v) != floor(float(v)) or (layer != "equipment" and v < 0):
					return "Unsafe primary integer."
				if layer == "effective":
					var base: Variant = actor.get(key + "_base")
					if not (base is int or base is float) or base != v:
						return "Effective primary mismatch."
		if not contract.get("perks") is Dictionary or not contract.get("derived") is Dictionary or actor.get("equipment_bonus", {}) != {}:
			return "Invalid source layers or duplicate gear."
		for key in actor.get("perk_bonus", {}):
			if key in PRIMARY or str(key).trim_suffix("_pct") in PRIMARY:
				return "Duplicate primary perk."
	return ""
