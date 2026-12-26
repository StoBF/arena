extends SceneTree
## Saved-payload presentation fixtures. No HTTP, catalogue install or combat.

const Info := preload("res://scripts/ui/components/HeroInfoPanel.gd")
const Words := preload("res://scripts/ui/experience/ExperienceText.gd")
const CODES := ["mvp_short_pulse", "mvp_force_pulse", "mvp_concentrated_pulse"]
const NAMES := {
	"en": ["Short Pulse", "Force Pulse", "Concentrated Pulse"],
	"uk": ["Короткий імпульс", "Силовий імпульс", "Концентрований імпульс"],
	"pl": ["Krótki impuls", "Impuls siłowy", "Skoncentrowany impuls"],
}
const DESCRIPTIONS := {
	"en": "Direct attack against one enemy. It can miss and normal defenses apply.",
	"uk": "Пряма атака одного ворога. Може схибити; діє звичайний захист.",
	"pl": "Bezpośredni atak na jednego wroga. Może chybić; działa zwykła obrona.",
}
var checks := 0
var failures: Array[String] = []


func _initialize() -> void:
	call_deferred("_run")


func _check(value: bool, label: String) -> void:
	checks += 1
	if not value:
		failures.append(label)
		push_error("[InstalledAbilityProfile] " + label)


func _skill(code: String) -> Dictionary:
	# Distinct saved/base values expose an accidental catalogue fallback.
	return {"id": 701, "skill_code": code, "power_value": 777, "stamina_cost_value": 4,
		"cooldown_value": 1.25, "duration_value": 321, "radius_value": 654,
		"catalog": {"display_name": "Wrong locale base name", "description_short": "CATALOG CLAIM: guaranteed healing",
			"skill_family": "COMBAT", "target_team": "ENEMY", "target_type": "SINGLE", "cast_type": "INSTANT",
			"power_base": 8888, "stamina_cost_base": 9999, "cooldown_base": 6666},
		"effects": [{"effect_type": "damage", "effect_target": "health", "effect_value": 777}]}


func _run() -> void:
	for locale: String in ["en", "uk", "pl"]:
		Words.Language.set_locale(locale)
		for index in range(CODES.size()):
			var code: String = CODES[index]
			var hero := {"skills": [_skill(code)]}
			var before: Dictionary = hero.duplicate(true)
			var text: String = Info.skills_text(hero)
			var label := locale + ": " + code
			_check(text.contains(str(NAMES[locale][index])) and not text.contains("Wrong locale"), label + " correct localized saved-code name")
			_check(text.contains(DESCRIPTIONS[locale]) and not text.contains("CATALOG CLAIM"), label + " supported direct-attack description without a guaranteed hit")
			_check(text.contains(Words.text("skill_saved_power") % "777"), label + " generated power explicitly differs from guaranteed damage")
			_check(text.contains(Words.text("skill_saved_stamina") % "4"), label + " actual saved stamina cost")
			_check(text.contains(Words.text("skill_saved_cooldown") % "1.25"), label + " saved cooldown has seconds unit")
			_check(text.contains(Words.text("skill_target_one_enemy")), label + " actual supported single-enemy target")
			_check(not text.contains("8888") and not text.contains("9999") and not text.contains("6666"), label + " catalogue bases are never generated values")
			_check(not text.contains("321") and not text.contains("654"), label + " duration and radius are omitted for this direct instant attack")
			_check(hero == before, label + " rendering preserves saved payload")

		var empty_effect := _skill(CODES[0])
		empty_effect.effects = []
		var empty_text: String = Info.skills_text({"skills": [empty_effect]})
		_check(empty_text.contains(Words.text("skill_no_saved_effect")) and not empty_text.contains(DESCRIPTIONS[locale]), locale + " missing effects are not presented as working damage")
		var wrong_effect := _skill(CODES[1])
		wrong_effect.effects[0].effect_type = "heal"
		var wrong_text: String = Info.skills_text({"skills": [wrong_effect]})
		_check(wrong_text.contains(Words.text("skill_execution_unverified")) and not wrong_text.contains(DESCRIPTIONS[locale]), locale + " unsupported effects do not acquire pulse mechanics")
		var wrong_cast := _skill(CODES[2])
		wrong_cast.catalog.cast_type = "CHANNEL"
		_check(Info.skills_text({"skills": [wrong_cast]}).contains(Words.text("skill_execution_unverified")), locale + " unsupported cast is not described as verified pulse")

	Words.Language.set_locale("en")
	var missing := _skill(CODES[0])
	missing.erase("power_value")
	var text: String = Info.skills_text({"skills": [missing]})
	_check(text.contains("Generated power: —") and not text.contains("8888"), "missing generated power stays unknown instead of using catalogue power")
	var invalid := _skill(CODES[0])
	invalid.cooldown_value = INF
	_check(Info.skills_text({"skills": [invalid]}).contains("Saved cooldown: — s"), "nonfinite saved cooldown is not displayed as an active value")
	var unknown := _skill("legacy_unknown")
	unknown.catalog.display_name = "Saved legacy title"
	_check(Info.skills_text({"skills": [unknown]}).contains("Saved legacy title") and not Info.skills_text({"skills": [unknown]}).contains("guaranteed healing"), "unknown saved ability retains identity without unverified catalogue promises")
	_check(Info.skills_text({"skills": []}) == Words.text("no_recorded_skills"), "empty roster still explicitly states that no abilities are recorded")
	var panel := Info.new()
	root.add_child(panel)
	panel.render({"id": 801, "name": "Saved hero", "skills": [_skill(CODES[0])]})
	_check(panel._skills_label.text.contains("Short Pulse") and panel._skills_label.text.contains("#701"), "normal existing detail panel renders saved ability identity")
	panel.queue_free()
	await process_frame
	print("[InstalledAbilityProfile] checks=%d failures=%d; saved-payload fixtures, no HTTP/DB/combat" % [checks, failures.size()])
	quit(0 if failures.is_empty() else 1)
