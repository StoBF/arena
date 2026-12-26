extends SceneTree
const Loader = preload("res://scripts/combat_replay/CombatReplayLoader.gd")
const Anatomy = preload("res://scripts/combat_replay/ReplayAnatomyContract.gd")
const OldGate = preload("res://tests/combat_replay/m1_frozen_v1_compatibility.gd")
const Actor = preload("res://scripts/combat_replay/ReplayCombatant.gd")

func _initialize() -> void:
	call_deferred("_run")

func _run() -> void:
	var path := ProjectSettings.globalize_path("res://../artifacts/m1-six-zone-foundation/replays/distribution-fast_vs_fast-p0-a0-s00.json")
	var data: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(path))
	var manifest: Dictionary = data.manifest
	assert(not OldGate.new().evaluate_manifest(manifest.duplicate(true)).ok, "Old client admitted v2")
	assert(Loader.new().load_replay_package(manifest, data.events, data.checkpoints).ok)
	# The existing canonical raid endpoint exposes the durable SQL column names.
	var raid_events: Array = data.events.duplicate(true)
	for event in raid_events:
		event["event_schema_version"] = event.schema_version
		event.erase("schema_version")
		for key in ["payload", "target_ids", "presentation_hints", "cinematic_tags"]:
			event[key + "_json"] = event[key]
			event.erase(key)
	var raid_checkpoints: Array = data.checkpoints.duplicate(true)
	for checkpoint in raid_checkpoints:
		checkpoint.erase("schema_version")
		for key in ["combatant_states", "arena_state", "metadata"]:
			checkpoint[key + "_json"] = checkpoint[key]
			checkpoint.erase(key)
	var raid_package: Dictionary = Loader.new().load_replay_package(manifest, raid_events, raid_checkpoints)
	assert(raid_package.ok and raid_package.events.size() == data.events.size())
	for i in range(data.events.size()):
		assert(raid_package.events[i].schema_version == 2 and raid_package.events[i].payload == data.events[i].payload)
	for i in range(data.checkpoints.size()):
		assert(raid_package.checkpoints[i].schema_version == 2 and raid_package.checkpoints[i].combatant_states == data.checkpoints[i].combatant_states)
	raid_events[0]["schema_version"] = 1
	assert(not Loader.new().load_replay_package(manifest, raid_events, raid_checkpoints).ok)
	var downgraded: Dictionary = manifest.duplicate(true)
	for key in Anatomy.VERSIONS:
		downgraded[key] = 1
		downgraded.initial_state[key] = 1
	assert(not Loader.new().load_replay_package(downgraded, data.events, data.checkpoints).ok)
	for key in Anatomy.VERSIONS:
		var bad: Dictionary = manifest.duplicate(true)
		bad.erase(key)
		assert(not Loader.new().load_replay_package(bad, data.events, data.checkpoints).ok, "Missing contract admitted")
		bad = manifest.duplicate(true)
		bad.initial_state.erase(key)
		assert(not Loader.new().load_replay_package(bad, data.events, data.checkpoints).ok)
	for key in ["zone_order", "zone_trauma", "injuries", "anatomy_version"]:
		var bad: Dictionary = manifest.duplicate(true)
		bad.initial_state.participants[0].erase(key)
		assert(not Loader.new().load_replay_package(bad, data.events, data.checkpoints).ok)
	for zone in ["ARMS", "LEGS", "TAIL"]:
		var bad: Dictionary = manifest.duplicate(true)
		bad.initial_state.participants[0].injuries[zone] = "MINOR"
		assert(not Loader.new().load_replay_package(bad, data.events, data.checkpoints).ok)
	var trauma_index := -1
	for i in range(data.events.size()):
		if data.events[i].event_type == "TRAUMA_CHANGED":
			trauma_index = i
			break
	assert(trauma_index >= 0)
	for change in [{"hit_zone": "ARMS"}, {"new_severity": "EXTREME"}, {"trauma_after": true}]:
		var malformed_events: Array = data.events.duplicate(true)
		malformed_events[trauma_index].payload.merge(change, true)
		assert(not Loader.new().load_replay_package(manifest, malformed_events, []).ok)
	var malformed_targets: Array = data.events.duplicate(true)
	malformed_targets[trauma_index].target_ids = 1
	assert(not Loader.new().load_replay_package(manifest, malformed_targets, []).ok)
	var bad_checkpoints: Array = data.checkpoints.duplicate(true)
	bad_checkpoints[0].combatant_states[0].zone_trauma.erase("RIGHT_ARM")
	assert(not Loader.new().load_replay_package(manifest, data.events, bad_checkpoints).ok)
	bad_checkpoints = data.checkpoints.duplicate(true)
	bad_checkpoints[0].combatant_states.pop_back()
	assert(not Loader.new().load_replay_package(manifest, data.events, bad_checkpoints).ok)
	bad_checkpoints = data.checkpoints.duplicate(true)
	bad_checkpoints[0].erase("seq_after")
	assert(not Loader.new().load_replay_package(manifest, data.events, bad_checkpoints).ok)
	var events: Array = data.events.duplicate(true)
	events.append(null)
	assert(not Loader.new().load_replay_package(manifest, events, []).ok)
	for signal_type in ["critical", "importance"]:
		events = data.events.duplicate(true)
		var unknown := {"schema_version": 2, "event_type": "FUTURE_REQUIRED", "payload": {"critical": false}}
		unknown[signal_type] = true if signal_type == "critical" else 50
		events.append(unknown)
		assert(not Loader.new().load_replay_package(manifest, events, []).ok)
	events = data.events.duplicate(true)
	events.append({"schema_version": 2, "event_type": "FUTURE_DEBUG", "importance": 0, "payload": {"critical": true}})
	assert(Loader.new().load_replay_package(manifest, events, []).ok, "Gameplay critical promoted to protocol critical")
	var actor = Actor.new()
	actor.configure_from_snapshot(manifest.initial_state.participants[0])
	actor.apply_trauma_state({"hit_zone": "LEFT_ARM", "trauma_after": 30, "new_severity": "MINOR"}, true)
	assert(actor.zone_trauma.RIGHT_ARM == 0 and not actor.injuries.has("RIGHT_ARM"))
	assert(actor.injury_label("LEFT_ARM") == "Left arm injury (Minor)")
	actor.apply_trauma_state({"hit_zone": "LEFT_ARM", "trauma_after": 55, "new_severity": "MODERATE"}, true)
	actor.apply_trauma_state({"hit_zone": "RIGHT_LEG", "trauma_after": 85, "new_severity": "SEVERE"}, true)
	assert(actor.injuries.LEFT_ARM == "MODERATE" and actor.injuries.RIGHT_LEG == "SEVERE")
	assert(actor.zone_trauma.LEFT_LEG == 0)
	actor.apply_trauma_state({"hit_zone": "RIGHT_ARM", "trauma_after": 85, "new_severity": "SEVERE"}, true)
	assert(actor.injuries.LEFT_ARM == "MODERATE" and actor.injuries.RIGHT_ARM == "SEVERE")
	assert(actor.injury_label("RIGHT_ARM") == "Right arm injury (Severe)")
	assert(actor.injury_label("RIGHT_LEG") == "Right leg injury (Severe)")
	actor.configure_from_snapshot(manifest.initial_state.participants[0])
	assert(actor.injuries.is_empty() and actor.zone_trauma.LEFT_ARM == 0)
	actor.configure_from_snapshot({"combatant_id": "legacy", "max_hp": 100, "starting_hp": 100})
	actor.apply_runtime_state({"zone_trauma": {"HEAD": 0, "TORSO": 0, "ARMS": 85, "LEGS": 0}, "injuries": {"ARMS": "SEVERE"}})
	assert(actor.injuries == {"ARMS": "SEVERE"} and actor.zone_order == Anatomy.LEGACY_ZONES)
	assert(actor.injury_label("ARMS") == "Arm injury (Severe)")
	actor.free()
	print("[M1Admission] PASS old-client rejection, strict v2, criticality, independent limbs, reset, legacy labels")
	quit(0)
