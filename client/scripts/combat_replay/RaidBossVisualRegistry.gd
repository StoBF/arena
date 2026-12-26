extends RefCounted

## Canonical, client-only presentation mapping for Raid combatants.
##
## `snapshot_diagnostics` is persisted with the Combat V2 participant snapshot.
## The resolver reads that immutable presentation identity but never influences
## targeting, movement, damage, rewards, or Replay event interpretation.

const RAID_BOSS_ACTOR_TYPE := "raid_boss"
const OSCAR_CREATURE_VISUAL_KEY := "raid_boss.oscar_creature_v1"
const OSCAR_CREATURE_CANONICAL_CODE := "phase2f-oscar-creature-v1"
const OSCAR_CREATURE_SCENE := "res://scenes/presentation/RaidBossOscarCreature.tscn"
const OSCAR_CREATURE_MODEL := "res://3d_models/RAID_BOSS/oscar/source/Creature Monster 3d by Oscar Creativo.fbx"
const RAID_BOSS_PLACEHOLDER_SCENE := "res://scenes/presentation/RaidBossProceduralPlaceholder.tscn"
const WARDEN_SCENE := "res://scenes/presentation/RaidBossVaultWarden.tscn"
const WARDEN_VISUAL_KEY := "raid_boss.vault_warden_v1"
const WARDEN_V2_VISUAL_KEY := "raid_boss.vault_warden_v2"
const WARDEN_V2_SCENE := "res://scenes/presentation/RaidBossVaultWardenV2.tscn"
const WARDEN_V2_REVISION := "mvp-vault-warden-r2"


static func resolve_snapshot(snapshot: Dictionary) -> Dictionary:
	var diagnostics: Dictionary = _dictionary(snapshot.get("snapshot_diagnostics", {}))
	if str(diagnostics.get("actor_type", "")).strip_edges().to_lower() != RAID_BOSS_ACTOR_TYPE:
		return {}
	var canonical_code: String = str(diagnostics.get("canonical_boss_code", "")).strip_edges()
	var visual_key: String = str(diagnostics.get("presentation_boss_key", "")).strip_edges()
	if canonical_code == "mvp_vault_warden" and visual_key == WARDEN_V2_VISUAL_KEY:
		if str(diagnostics.get("content_revision", "")) != WARDEN_V2_REVISION:
			return _fallback_descriptor(canonical_code, visual_key, "WARDEN_V2_REVISION_MISMATCH")
		return _descriptor(WARDEN_V2_VISUAL_KEY, canonical_code, WARDEN_V2_SCENE, "res://scripts/presentation/RaidBossVaultWardenV2.gd", ResourceLoader.exists(WARDEN_V2_SCENE))
	# Explicit client presentation revision for this canonical identity only.
	# Frozen snapshots keep their original Oscar key and all server data intact.
	if canonical_code == "mvp_vault_warden" and visual_key in ["", OSCAR_CREATURE_VISUAL_KEY, WARDEN_VISUAL_KEY]:
		return _descriptor(WARDEN_VISUAL_KEY, canonical_code, WARDEN_SCENE, "res://scripts/presentation/RaidBossVaultWarden.gd", ResourceLoader.exists(WARDEN_SCENE))
	# The canonical code is a durable fallback for the Boss #1 catalog identity.
	# Future bosses must be added here explicitly rather than by display name.
	if visual_key == "" and canonical_code == OSCAR_CREATURE_CANONICAL_CODE:
		visual_key = OSCAR_CREATURE_VISUAL_KEY
	if visual_key == OSCAR_CREATURE_VISUAL_KEY:
		return _descriptor(
			visual_key,
			canonical_code,
			OSCAR_CREATURE_SCENE,
			OSCAR_CREATURE_MODEL,
			ResourceLoader.exists(OSCAR_CREATURE_SCENE) and ResourceLoader.exists(OSCAR_CREATURE_MODEL),
		)
	return _fallback_descriptor(
		canonical_code,
		visual_key,
		"UNKNOWN_RAID_BOSS_VISUAL_KEY" if visual_key != "" else "RAID_BOSS_VISUAL_KEY_MISSING",
	)


static func resolve_for_test(snapshot: Dictionary, force_asset_unavailable: bool = false) -> Dictionary:
	var resolved: Dictionary = resolve_snapshot(snapshot)
	if force_asset_unavailable and not bool(resolved.get("fallback", false)):
		return _fallback_descriptor(
			str(resolved.get("canonical_boss_code", "")),
			str(resolved.get("visual_key", "")),
			"RAID_BOSS_ASSET_UNAVAILABLE",
		)
	return resolved


static func _descriptor(
	visual_key: String,
	canonical_code: String,
	scene_path: String,
	model_path: String,
	asset_available: bool,
) -> Dictionary:
	if not asset_available:
		return _fallback_descriptor(canonical_code, visual_key, "RAID_BOSS_ASSET_UNAVAILABLE")
	return {
		"actor_type": RAID_BOSS_ACTOR_TYPE,
		"canonical_boss_code": canonical_code,
		"visual_key": visual_key,
		"scene_path": scene_path,
		"model_path": model_path,
		"fallback": false,
		"diagnostic": "MODEL_AVAILABLE",
	}


static func _fallback_descriptor(canonical_code: String, visual_key: String, diagnostic: String) -> Dictionary:
	return {
		"actor_type": RAID_BOSS_ACTOR_TYPE,
		"canonical_boss_code": canonical_code,
		"visual_key": visual_key,
		"scene_path": RAID_BOSS_PLACEHOLDER_SCENE,
		"model_path": "procedural_raid_boss_placeholder",
		"fallback": true,
		"diagnostic": diagnostic,
	}


static func _dictionary(value: Variant) -> Dictionary:
	return value if value is Dictionary else {}
