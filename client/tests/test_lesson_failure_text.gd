extends Node
## A lesson that was not delivered: the window says why, that the free lesson was
## not used, and offers to start again. The server is replaced by a fixed answer.
const Text := preload("res://scripts/arena/ArenaText.gd")
var checks := 0
var failures := 0

class Probe extends "res://scripts/ui/components/HeroLesson.gd":
	var answer := {}
	func _read(_path_value: String) -> Dictionary:
		return answer.duplicate(true)

func check(value: bool, label: String) -> void:
	checks += 1
	if not value:
		failures += 1
		push_error("[LessonFailure] " + label)

func answer(state: String, reason: Variant, quota: String = "AVAILABLE") -> Dictionary:
	var free := quota == "AVAILABLE"
	return {"ok": true, "schema": "training_v1", "hero_id": 17, "owner_epoch": 3, "mode": "one_v_one", "capability": "active_dodge",
		"enabled": true, "eligible": free, "quota": quota, "reason": "available" if free else quota.to_lower(), "sources": [],
		"progress": {"mastery": 0, "battle_xp": 0, "policy_revision": 0, "approved_revisions": [0]},
		"offer": {"id": "again", "expires_at": "2026-12-29T19:58:10+00:00", "blocks": 40} if free else null,
		"session": {"ok": true, "schema": "lesson_v1", "id": "lesson-1", "hero_id": 17, "owner_epoch": 3, "state": state, "block": 40, "blocks": 40,
			"started_at": "2026-12-29T19:50:10Z", "completed_at": "2026-12-29T19:50:40Z", "wait_reason": reason, "report": null}}

func shown(lesson: Node, tag: String) -> String:
	var line: Label = lesson.find_child(tag, true, false)
	return line.text if line != null and line.is_visible_in_tree() else ""

func _ready() -> void:
	call_deferred("_run")

func _run() -> void:
	ChatManager.set_process(false)
	AppState.session_changed.disconnect(ChatManager._on_session_changed)
	AppState.set_user({"id": 7})
	AppState.set("_access_token", "test-only")
	AppState.set_active_hero_id(17)
	var lesson := Probe.new()
	add_child(lesson)
	for row: Array in [
			["en", "The hero had too few chances to dodge. The free lesson was not used. Start again, the exercises will be different, or choose another hero.",
				"The lesson could not be finished. The free lesson was not used. You can start again."],
			["uk", "Герой мав замало нагод ухилитися. Безкоштовний урок не витрачено. Почніть ще раз, вправи будуть іншими, або оберіть іншого героя.",
				"Урок не вдалося завершити. Безкоштовний урок не витрачено. Можна почати ще раз."],
			["pl", "Bohater miał za mało okazji do uniku. Bezpłatna lekcja nie została wykorzystana. Zacznij jeszcze raz, ćwiczenia będą inne, albo wybierz innego bohatera.",
				"Nie udało się ukończyć lekcji. Bezpłatna lekcja nie została wykorzystana. Możesz zacząć ponownie."]]:
		Text.locale = row[0]
		# State, server reason, free lesson, expected explanation.
		for case: Array in [["FAILED", "NO_VERIFIED_OPPORTUNITIES", "AVAILABLE", row[1]], ["FAILED", "SOURCE_INVALID", "AVAILABLE", row[2]],
				["FAILED", "NO_VERIFIED_OPPORTUNITIES", "HELD", ""], ["FAILED", "NO_VERIFIED_OPPORTUNITIES", "CONSUMED", ""],
				["CANCELLED", null, "AVAILABLE", ""]]:
			lesson.answer = answer(case[0], case[1], case[2])
			lesson.bind_hero({"id": 17, "owner_id": 7, "owner_epoch": 3, "name": "Pupil"})
			await get_tree().process_frame
			lesson.open_lesson()
			await get_tree().process_frame
			await get_tree().process_frame
			var label := "%s %s %s %s" % [row[0], case[0], case[1], case[2]]
			check(not shown(lesson, "LessonState").is_empty(), label + ": the lesson window is open")
			check(shown(lesson, "LessonFailure") == case[3], label + ": explanation is '%s'" % shown(lesson, "LessonFailure"))
			check((lesson.find_child("LessonAccept", true, false) != null) == (case[2] == "AVAILABLE"), label + ": a new start is offered only with a free lesson")
	check(NetworkManager._next_request_id == 1, "the test itself sent nothing over the network")
	AppState.set("_access_token", "")
	lesson.queue_free()
	await get_tree().process_frame
	print("[LessonFailure] assertions=%d failures=%d" % [checks, failures])
	get_tree().quit(1 if failures else 0)
