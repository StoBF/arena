extends SceneTree

const Loader = preload("res://scripts/combat_replay/CombatReplayLoader.gd")
const Contract = preload("res://scripts/combat_replay/ReplayRaidContract.gd")

func _initialize() -> void:
	var data: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(OS.get_environment("ARENA_REPLAY_JSON")))
	assert(Contract.manifest_error(data.manifest) == "")
	for field in ["schema_version", "replay_schema_version", "event_schema_version", "checkpoint_schema_version", "anatomy_version"]:
		for value in [99, true, "3", 2.5]:
			var bad: Dictionary = data.manifest.duplicate(true)
			bad[field] = value
			assert(Contract.manifest_error(bad) != "", "Unsafe version accepted")
	for value in [["future_capability"], [], null, "invalid"]:
		var bad: Dictionary = data.manifest.duplicate(true)
		bad.required_capabilities = value
		assert(Contract.manifest_error(bad) != "", "Unknown mandatory capability accepted")
	for value in [null, {}, {"version": 99}]:
		var bad: Dictionary = data.manifest.duplicate(true)
		bad.initial_state.participants[0].hero_stat_contract = value
		assert(Contract.manifest_error(bad) != "", "Missing E semantics accepted")
	var malformed: Dictionary = data.manifest.duplicate(true)
	malformed.initial_state.participants[0].hero_stat_contract.effective.defense = 9007199254740992.0
	assert(Contract.manifest_error(malformed) != "", "Unsafe integer accepted")
	var result: Dictionary = Loader.new().load_replay_package(data.manifest, data.events, data.checkpoints)
	assert(result.get("ok", false), "New package failed real loader")
	assert(result.manifest.summary.winner_team == data.manifest.summary.winner_team)
	print("[Gate2A] PASS strict versions, required capabilities, E envelope, real Loader, winner")
	quit(0)
