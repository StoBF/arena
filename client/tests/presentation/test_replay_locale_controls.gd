extends SceneTree
const Language := preload("res://scripts/arena/ArenaText.gd")
const Words := preload("res://scripts/combat_replay/ReplayWords.gd")
var checks := 0
var failures: Array[String] = []

func check(value: bool, message: String) -> void:
	checks += 1
	if not value:
		failures.append(message)
		push_error(message)

func _initialize() -> void:
	call_deferred("_run")

func _run() -> void:
	var tokens := RegEx.new()
	tokens.compile("%(?:[0-9]+\\$)?[-+ #0]*[0-9]*(?:\\.[0-9]+)?[sdf]")
	for key: String in Words.CATALOG:
		var original: Array[String] = []
		for token: RegExMatch in tokens.search_all(key):
			original.append(token.get_string())
		for translated: String in Words.CATALOG[key]:
			var found: Array[String] = []
			for token: RegExMatch in tokens.search_all(translated):
				found.append(token.get_string())
			check(not translated.is_empty() and found == original, "translation/placeholder parity: " + key)
	var scene := load("res://scenes/debug/CombatReplayScene.tscn") as PackedScene
	for locale in ["en", "uk", "pl"]:
		Language.set_locale(locale)
		var host := Control.new()
		host.size = Vector2(1024, 640) # replay area after the full app's chat/sidebar
		root.add_child(host)
		var replay := scene.instantiate()
		# This test checks control wiring without requesting the deliberately old
		# debug fixture. The separate graphical test injects a canonical package.
		replay.manifest_fixture_path = ""
		replay.event_fixture_path = ""
		host.add_child(replay)
		for frame in range(3):
			await process_frame
		check((replay.find_child("SpeedText", true, false) as Label).text == Words.text("Replay speed"), locale + " speed label")
		check((replay.find_child("CameraFollowSelectedBtn", true, false) as Button).text == Words.text("Follow fighter"), locale + " initial follow label")
		check((replay.find_child("CameraResetBtn", true, false) as Button).tooltip_text == Words.text("Zoom out to see the whole arena"), locale + " overview tooltip")
		check((replay.find_child("ExitReplayBtn", true, false) as Button).tooltip_text == Words.text("Return to the player cabinet."), locale + " exit tooltip")
		check(Words.text("unknown-test-key") == "unknown-test-key", locale + " unknown fallback")
		var sidebar := replay.find_child("ReplaySidebarScroll", true, false) as Control
		var clip := sidebar.get_global_rect()
		for name in ["SpeedText", "SpeedOption", "CameraZoomInBtn", "CameraZoomOutBtn", "CameraResetBtn", "CameraFollowSelectedBtn"]:
			var control := replay.find_child(name, true, false) as Control
			var rect := control.get_global_rect()
			check(rect.position.x >= clip.position.x - 1 and rect.end.x <= clip.end.x + 1, locale + " sidebar contains " + name)
		host.free()
		await process_frame
	print("[ReplayLocaleControls] checks=%d failures=%s" % [checks, failures])
	quit(0 if failures.is_empty() else 1)
