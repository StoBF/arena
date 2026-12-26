extends Node
## Controlled preview: r1 is unchanged, r2 copy appears only for the selected
## current incarnation. No server actions, battle, or reward mutation.
const Words := preload("res://scripts/arena/VaultWardenKitText.gd")
const Language := preload("res://scripts/arena/ArenaText.gd")
const Flow := preload("res://scripts/raid/RaidClientFlow.gd")
const INCARNATION := "22222222-2222-4333-8444-555555555555"
var failures: Array[String] = []
var checks := 0

class ArenaFixture extends "res://scenes/arena/ArenaScene.gd":
	func _ready() -> void:
		pass

func check(value: bool, label: String) -> void:
	checks += 1
	if not value:
		failures.append(label)

func _ready() -> void:
	call_deferred("run")

func run() -> void:
	var scene: Variant = load("res://scenes/arena/ArenaScene.tscn").instantiate()
	scene.set_script(ArenaFixture)
	add_child(scene)
	var flow := Flow.new()
	flow.storage_path = "user://warden-preview-fixture.cfg"
	scene._raid_flow = flow
	scene._raid_active = true
	var details := {"boss": {"canonical_code": "mvp_vault_warden", "current_incarnation_id": INCARNATION, "display_name": "Vault Warden", "policy_snapshot": {}}, "incarnations": [{"id": INCARNATION, "state": "ALIVE", "balance_policy_version": "mvp-vault-warden-r1"}], "loot_preview": []}
	for resolution: Vector2i in [Vector2i(1366, 768), Vector2i(1920, 1080)]:
		get_tree().root.size = resolution
		for locale: String in ["en", "uk", "pl"]:
			Language.set_locale(locale)
			details.incarnations[0].balance_policy_version = "mvp-vault-warden-r1"
			scene._render_raid_boss_details(details)
			check(scene._raid_surface.find_child("WardenKit_stone_fist", true, false) == null, "historical r1 is not described as r2")
			details.incarnations[0].balance_policy_version = Words.REVISION
			scene._render_raid_boss_details(details)
			for key: String in ["stone_fist", "vault_breaker", "stone_sweep", "fault_slam", "stone_plates", "exposed_core", "colossus_mass"]:
				var label: Label = scene._raid_surface.find_child("WardenKit_" + key, true, false)
				check(label != null and label.text == "• " + Words.text(key) and label.tooltip_text == Words.text(key + "_tip") and not label.tooltip_text.is_empty() and label.mouse_filter == Control.MOUSE_FILTER_STOP, "%s/%s/%s" % [resolution, locale, key])
			check(not Words.text("core_exposed_status").is_empty(), "localized exposure status")
			details.boss.canonical_code = "other_boss"
			scene._render_raid_boss_details(details)
			check(scene._raid_surface.find_child("WardenKit_stone_fist", true, false) == null, "other identities cannot display this kit")
			details.boss.canonical_code = "mvp_vault_warden"
			await get_tree().process_frame
	scene.queue_free()
	await get_tree().process_frame
	print("[WardenKitPreview] checks=%d failures=%s; controlled UI only" % [checks, failures])
	get_tree().quit(0 if failures.is_empty() else 1)
