extends SceneTree
## Staged contract test only; production remains fail-closed until server ships.
const Contract := preload("res://scripts/combat_replay/ReplayRaidContract.gd")
var failures: Array[String] = []
var checks := 0
func check(value: bool, text: String) -> void:
 checks += 1
 if not value:
  failures.append(text)
  push_error(text)
func _initialize() -> void:
 call_deferred("_run")
func _run() -> void:
 var pvp_data: Dictionary = JSON.parse_string(FileAccess.get_file_as_string("res://../artifacts/navigation-room-replay/one_v_one-replay.json"))
 var raid_data: Dictionary = JSON.parse_string(FileAccess.get_file_as_string("res://../artifacts/closed-test/journey-03/client-a/raid-replay.json"))
 var pvp: Dictionary = pvp_data.manifest
 var raid: Dictionary = raid_data.manifest
 check(Contract.manifest_error(pvp) == "", "legacy PvP still accepted")
 check(Contract.manifest_error(raid) == "", "saved Raid profile still accepted")
 var candidate: Dictionary = pvp.duplicate(true)
 candidate.required_capabilities = ["arena_traversal_v1"]
 candidate.initial_state.required_capabilities = ["arena_traversal_v1"]
 check(Contract.manifest_error(candidate) == "", "production accepts negotiated signal ring capability")
 check(Contract.manifest_error(candidate,false) != "", "explicit disable rejects traversal capability")
 check(Contract.manifest_error(candidate,true) == "", "explicit fixture accepts exact PvP capability")
 var mismatch: Dictionary = candidate.duplicate(true)
 mismatch.initial_state.required_capabilities = []
 check(Contract.manifest_error(mismatch,true) != "", "initial and manifest capabilities must match")
 var unknown: Dictionary = candidate.duplicate(true)
 unknown.required_capabilities = ["future_unknown_v1"]
 unknown.initial_state.required_capabilities = ["future_unknown_v1"]
 check(Contract.manifest_error(unknown,true) != "", "unknown PvP capability fails closed")
 var duplicate: Dictionary = candidate.duplicate(true)
 duplicate.required_capabilities = ["arena_traversal_v1","arena_traversal_v1"]
 duplicate.initial_state.required_capabilities = duplicate.required_capabilities.duplicate()
 check(Contract.manifest_error(duplicate,true) != "", "duplicate capabilities fail closed")
 var wrong_mode: Dictionary = candidate.duplicate(true)
 wrong_mode.initial_state.mode = "five_v_five"
 check(Contract.manifest_error(wrong_mode,true) != "", "initial and manifest modes must match")
 var invalid_version: Dictionary = pvp.duplicate(true)
 invalid_version.replay_schema_version = 3
 check(Contract.manifest_error(invalid_version) != "", "unsupported PvP v3 still rejected")
 var changed_raid: Dictionary = raid.duplicate(true)
 changed_raid.required_capabilities.append("arena_traversal_v1")
 changed_raid.initial_state.required_capabilities.append("arena_traversal_v1")
 check(Contract.manifest_error(changed_raid) != "", "unknown Raid capability still rejected")
 var compatibility := preload("res://scripts/combat_replay/ReplayCompatibility.gd").new()
 var disguised_move := {"schema_version":1,"event_type":"MOVE","payload":{"from":{"x":0,"z":0},"to":{"x":1,"z":0},"traversal_id":"unknown"}}
 check(not compatibility.validate_event(disguised_move).ok, "production rejects traversal move without capability")
 disguised_move.payload.erase("traversal_id")
 disguised_move.payload.movement_reason = "traversal"
 check(not compatibility.validate_event(disguised_move).ok, "production rejects traversal reason without capability")
 var disguised_checkpoint := {"tick":1,"seq_after":1,"checkpoint_schema_version":1,"combatant_states":[{"active_traversal":{"traversal_id":"unknown"}}]}
 check(not compatibility.validate_checkpoints([disguised_checkpoint], {"checkpoint_schema_version":1}).ok, "production rejects traversal checkpoint without capability")
 print("[TraversalCapabilityFixture] checks=",checks," failures=",failures," scope=staged-only")
 quit(0 if failures.is_empty() else 1)
