extends SceneTree
func _initialize() -> void:
	var failures := 0
	for path: String in ["res://scripts/combat_replay/ReplayWords.gd", "res://scripts/combat_replay/ReplayPresentationText.gd", "res://scripts/combat_replay/CombatReplayDebugPanel.gd", "res://scripts/combat_replay/CombatLogFormatter.gd", "res://scripts/ui/experience/SponsorPlacement.gd", "res://autoload/ServerConfig.gd"]:
		var resource := load(path) as Script
		if resource == null or not resource.can_instantiate():
			push_error("Script cannot instantiate: " + path)
			failures += 1
	print("[PlayableScriptLoad] checks=6 failures=%d" % failures)
	quit(0 if failures == 0 else 1)
