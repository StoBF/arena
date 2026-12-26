extends Node
## Offline production controls at the supported narrow resolution; no API calls.
const Words := preload("res://scripts/ui/experience/ExperienceText.gd")
class HeroFixture extends "res://scenes/hero/HeroScene.gd":
	func _load_data() -> void: pass
class GenerationFixture extends "res://scenes/generation/HeroGenerationScene.gd":
	func _load_data() -> void: pass
var failures: Array[String] = []
var checks := 0

func _ready() -> void:
	_run.call_deferred()

func check(value: bool, label: String) -> void:
	checks += 1
	if not value:
		failures.append(label)
		push_error("[NarrowHeroGeneration] " + label)

func _run() -> void:
	AppState.clear_tokens()
	AppState.set_user({"id": 71, "nickname": "Offline layout fixture"})
	HeroManager._heroes = []
	get_window().size = Vector2i(1024, 768)
	for locale: String in ["uk", "pl"]:
		Words.Language.set_locale(locale)
		for data: Array in [["hero", "res://scenes/hero/HeroScene.tscn", HeroFixture], ["generation", "res://scenes/generation/HeroGenerationScene.tscn", GenerationFixture]]:
			var scene: Control = load(data[1]).instantiate()
			scene.set_script(data[2])
			add_child(scene)
			if data[0] == "hero": scene._apply_empty_hero_state()
			for i in range(5): await get_tree().process_frame
			var rows: Array = []
			for name: String in ["ExperienceHeader", "BackBtn", "ExitBtn", "DeleteHeroBtn"]:
				var control := scene.find_child(name, true, false) as Control
				if control == null or not control.is_visible_in_tree(): continue
				var rect := control.get_global_rect()
				rows.append({"control": name, "rect": [rect.position.x, rect.position.y, rect.size.x, rect.size.y]})
				check(Rect2(Vector2.ZERO, Vector2(1025,769)).encloses(rect), "%s %s %s fits 1024x768" % [data[0], locale, name])
			if data[0] == "hero":
				var preview: Control = scene.get_node("MainLayout/ContentArea/CenterPanel/CenterOverlay/PreviewContainer")
				rows.append({"control": "preview", "rect": [preview.global_position.x,preview.global_position.y,preview.size.x,preview.size.y]})
				for slot: String in scene._slot_buttons:
					var button: Button = scene._slot_buttons[slot]
					check(preview.get_global_rect().grow(1).encloses(button.get_global_rect()), "%s %s stays inside preview" % [locale,slot])
					rows.append({"control": slot, "rect": [button.global_position.x,button.global_position.y,button.size.x,button.size.y]})
			print("[NarrowHeroGeneration] ", JSON.stringify({"scene":data[0],"locale":locale,"controls":rows}))
			var output := OS.get_environment("ARENA_NARROW_CAPTURE_DIR")
			if not output.is_empty() and DisplayServer.get_name() != "headless":
				await RenderingServer.frame_post_draw
				check(get_viewport().get_texture().get_image().save_png(output.path_join(data[0]+"-"+locale+"-1024.png")) == OK, "actual rendered offline layout captured")
			remove_child(scene)
			scene.queue_free()
			await get_tree().process_frame
	AppState.clear_tokens()
	await get_tree().process_frame
	print("[NarrowHeroGeneration] checks=%d failures=%d" % [checks,failures.size()])
	get_tree().quit(0 if failures.is_empty() else 1)
