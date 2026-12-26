extends SceneTree

const Registry := preload("res://scripts/combat_replay/RaidBossVisualRegistry.gd")
const Loader := preload("res://scripts/combat_replay/CombatReplayLoader.gd")


func _initialize() -> void:
	call_deferred("_run")


func _run() -> void:
	var diagnostics := {"actor_type": "raid_boss", "canonical_boss_code": "mvp_vault_warden", "presentation_boss_key": "raid_boss.vault_warden_v2", "content_revision": "mvp-vault-warden-r2"}
	var raw := {"participants": [{"combatant_id": "boss", "snapshot_diagnostics": diagnostics}]}
	var normalized: Dictionary = Loader.new()._normalize_initial_state(raw)
	var snapshot: Dictionary = normalized.participants[0]
	assert(snapshot.snapshot_diagnostics == diagnostics)
	var resolved: Dictionary = Registry.resolve_snapshot(snapshot)
	assert(not resolved.fallback and resolved.visual_key == Registry.WARDEN_V2_VISUAL_KEY)
	var actor: Node = load("res://scripts/combat_replay/ReplayCombatant3D.gd").new()
	actor.set_initial_snapshot(snapshot)
	assert(actor.is_warden_v2())

	for revision: String in ["", "mvp-vault-warden-r1", "mvp-vault-warden-r3"]:
		var wrong: Dictionary = snapshot.duplicate(true)
		if revision == "":
			wrong.snapshot_diagnostics.erase("content_revision")
		else:
			wrong.snapshot_diagnostics.content_revision = revision
		resolved = Registry.resolve_snapshot(wrong)
		assert(resolved.fallback and resolved.diagnostic == "WARDEN_V2_REVISION_MISMATCH")
		assert(resolved.scene_path == Registry.RAID_BOSS_PLACEHOLDER_SCENE)
		actor.set_initial_snapshot(wrong)
		assert(not actor.is_warden_v2())

	var legacy: Dictionary = snapshot.duplicate(true)
	legacy.snapshot_diagnostics.erase("content_revision")
	legacy.snapshot_diagnostics.presentation_boss_key = "raid_boss.oscar_creature_v1"
	assert(Registry.resolve_snapshot(legacy).visual_key == Registry.WARDEN_VISUAL_KEY)
	legacy.snapshot_diagnostics.content_revision = "mvp-vault-warden-r1"
	assert(Registry.resolve_snapshot(legacy).visual_key == Registry.WARDEN_VISUAL_KEY)
	legacy.snapshot_diagnostics.presentation_boss_key = "raid_boss.vault_warden_v1"
	assert(Registry.resolve_snapshot(legacy).visual_key == Registry.WARDEN_VISUAL_KEY)

	var other: Dictionary = snapshot.duplicate(true)
	other.snapshot_diagnostics.canonical_boss_code = "other_boss"
	assert(Registry.resolve_snapshot(other).fallback)
	var unavailable := Registry.resolve_for_test(snapshot, true)
	assert(unavailable.fallback and unavailable.diagnostic == "RAID_BOSS_ASSET_UNAVAILABLE")
	actor.set("_raid_boss_visual_descriptor", unavailable)
	assert(not actor.is_warden_v2())
	actor.free()

	var probe_path := "res://../artifacts/vault-warden-kit/partial-r2-kernel-probe.json"
	if FileAccess.file_exists(probe_path):
		var probe: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(probe_path))
		var actual: Dictionary = Loader.new()._normalize_initial_state(probe.input).participants.back()
		assert(actual.snapshot_diagnostics.content_revision == Registry.WARDEN_V2_REVISION)
		assert(not Registry.resolve_snapshot(actual).fallback)
		print("[WardenV2Registry] PASS server-generated synthetic snapshot metadata")
	else:
		print("[WardenV2Registry] SKIP optional synthetic probe")
	print("[WardenV2Registry] PASS version gate, fallback and legacy mapping")
	quit(0)
