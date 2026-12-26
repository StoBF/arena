extends Node
## Controlled response-loss tests; no HTTP, hero generation or database writes.

const Operation := preload("res://scripts/generation/GenerationOperation.gd")
const Words := preload("res://scripts/ui/experience/ExperienceText.gd")
const Info := preload("res://scripts/ui/components/HeroInfoPanel.gd")
const ORIGIN := "http://127.0.0.1:1"
const OWNER := 71
const STORE_PATH := "user://mvp01-generation-operation-test.cfg"

class GenerationFixture extends "res://scenes/generation/HeroGenerationScene.gd":
	var posts: Array[Dictionary] = []
	var lookups: Array[String] = []
	var post_response: Dictionary = {}
	var lookup_response: Dictionary = {"ok": false, "_status_code": 404}
	var refresh_calls := 0
	func _ready() -> void:
		pass
	func _generation_context() -> Dictionary:
		return {"user_id": get_tree().root.get_node("AppState").user_id(), "origin": "http://127.0.0.1:1"}
	func _same_generation_context(context: Dictionary) -> bool:
		return is_inside_tree() and context.user_id == get_tree().root.get_node("AppState").user_id() and context.origin == "http://127.0.0.1:1"
	func _generation_post(pending: Dictionary) -> Dictionary:
		posts.append(pending.duplicate(true))
		await get_tree().process_frame
		return post_response.duplicate(true)
	func _generation_lookup(operation_id: String) -> Dictionary:
		lookups.append(operation_id)
		await get_tree().process_frame
		return lookup_response.duplicate(true)
	func _refresh_generation_state() -> void:
		refresh_calls += 1

class StartupRosterFixture extends "res://autoload/HeroManager.gd":
	var server_heroes: Array = []
	func _request_page(_offset: int) -> Dictionary:
		var saved := server_heroes.duplicate(true)
		for frame in range(8):
			await get_tree().process_frame
		return {"ok": true, "items": saved, "total": saved.size()}

class StartupGenerationFixture extends "res://scenes/generation/HeroGenerationScene.gd":
	var posts: Array[Dictionary] = []
	func _ready() -> void:
		pass
	func _refresh_user_and_money() -> void:
		await get_tree().process_frame
	func _switch_chat_channel(_channel: String) -> void:
		pass
	func _generation_post(pending: Dictionary) -> Dictionary:
		posts.append(pending.duplicate(true))
		HeroManager.server_heroes.append({"id": 901, "name": "Normal first hero"})
		await get_tree().process_frame
		return {"ok": true, "id": 901, "name": "Normal first hero"}
	func _generation_lookup(_operation_id: String) -> Dictionary:
		await get_tree().process_frame
		return {"ok": false, "_status_code": 404}

@onready var root: Window = get_tree().root
var checks := 0
var failures: Array[String] = []


func _ready() -> void:
	call_deferred("_run")


func _check(value: bool, label: String) -> void:
	checks += 1
	if not value:
		failures.append(label)
		push_error(label)


func _fixture() -> GenerationFixture:
	var scene: Variant = load("res://scenes/generation/HeroGenerationScene.tscn").instantiate()
	scene.set_script(GenerationFixture)
	scene._generation_store = Operation.new(STORE_PATH)
	root.add_child(scene)
	scene._generation_initial_loading = false
	scene._set_generating(false)
	scene._boost_display.text = "100"
	return scene as GenerationFixture


func _idle(scene: GenerationFixture) -> void:
	for _frame in range(20):
		await get_tree().process_frame
		if not scene._generation_busy:
			return
	_check(false, "controlled generation settles within 20 frames")


func _receipt(pending: Dictionary, hero_id := 701) -> Dictionary:
	return {"ok": true, "operation_id": pending.operation_id, "status": "COMPLETED",
		"request": {"locale": pending.locale, "boost_amount": float(pending.boost_amount)},
		"hero": {"id": hero_id, "name": "Saved hero", "hero_generation_level": 1},
		"balance_after": "900.00", "slots_after": 1}


func _run() -> void:
	DirAccess.remove_absolute(ProjectSettings.globalize_path(STORE_PATH))
	root.get_node("AppState").set_user({"id": OWNER, "balance": "1000.00"})
	root.get_node("HeroManager")._heroes = []
	var store := Operation.new(STORE_PATH)
	var first: Dictionary = store.begin(ORIGIN, OWNER, "uk", 100)
	_check(first.get("ok", false) and first.get("created", false), "save generation intent before any send")
	var pending: Dictionary = first.pending
	_check(Operation.valid_operation_id(pending.operation_id) and str(pending.operation_id)[14] == "4", "intent uses a random UUID v4, never a public generation seed")
	var duplicate: Dictionary = store.begin(ORIGIN, OWNER, "pl", 200)
	_check(not duplicate.created and duplicate.pending == pending, "second intent preserves original key, locale and boost")
	var restarted := Operation.new(STORE_PATH)
	_check(restarted.load_pending(ORIGIN, OWNER).pending == pending, "fresh helper reloads the exact persisted intent")
	_check(restarted.load_pending(ORIGIN, OWNER + 1).pending.is_empty(), "pending operation is private to the account")
	_check(restarted.load_pending("http://127.0.0.1:2", OWNER).pending.is_empty(), "pending operation is private to the server origin")
	_check(not restarted.acknowledge(ORIGIN, OWNER, Operation.new_operation_id()), "wrong operation cannot discard saved intent")
	_check(Operation.receipt_matches(_receipt(pending), pending), "receipt accepts JSON integer-valued float boost")
	var conflicting := _receipt(pending)
	conflicting.request.boost_amount = 101
	_check(not Operation.receipt_matches(conflicting, pending), "conflicting receipt cannot acknowledge another request")
	_check(store.acknowledge(ORIGIN, OWNER, pending.operation_id), "exact acknowledged intent can be cleared")
	_check(not store.begin(ORIGIN, OWNER, "uk", 2001).get("ok", false), "client uses canonical 2000 boost cap")

	# A response lost after commit is resolved by GET, never another POST.
	var scene := _fixture()
	scene.post_response = {"ok": false, "_status_code": 0, "error": "controlled lost response"}
	scene._on_generate_pressed()
	var committed: Dictionary = scene._pending_generation.duplicate(true)
	scene.lookup_response = _receipt(committed)
	scene._on_generate_pressed()
	_check(scene._generation_busy and scene.posts.size() == 1, "same-frame duplicate click sends only one operation")
	await _idle(scene)
	_check(scene.posts.size() == 1 and scene.lookups == [str(committed.operation_id)], "lost response performs owner receipt lookup without reissuing POST")
	_check(scene._last_generated_hero.get("id") == 701 and scene._pending_generation.is_empty(), "committed receipt recovers original hero and acknowledges intent")
	_check(scene.refresh_calls == 1 and root.get_node("AppState").active_hero_id() == 701, "completion refreshes server state and selects actual saved hero")
	scene.queue_free()
	await get_tree().process_frame

	# Unknown transport outcome stays frozen across scene destruction/reentry.
	scene = _fixture()
	scene.post_response = {"ok": false, "_status_code": 0}
	scene.lookup_response = {"ok": false, "_status_code": 503}
	scene._on_generate_pressed()
	await _idle(scene)
	var lost: Dictionary = scene._pending_generation.duplicate(true)
	_check(not lost.is_empty() and not scene._boost_display.editable and scene._generate_action_btn.text == Words.text("generation_retry"), "unconfirmed outcome locks boost and offers retry of same request")
	scene._boost_display.text = "1500"
	scene._on_display_changed("1500")
	_check(scene._boost_display.text == str(lost.boost_amount), "unconfirmed intent cannot change payload through input")
	scene.queue_free()
	await get_tree().process_frame
	scene = _fixture()
	scene.lookup_response = _receipt(lost, 702)
	await scene._recover_generation()
	_check(scene.posts.is_empty() and scene._last_generated_hero.get("id") == 702, "scene reentry recovers saved hero using GET only")
	_check(store.load_pending(ORIGIN, OWNER).pending.is_empty(), "recovered completion clears durable pending state")
	scene.queue_free()
	await get_tree().process_frame

	# A proven unknown operation may be retried, using its original key/body.
	pending = store.begin(ORIGIN, OWNER, "pl", 50).pending
	scene = _fixture()
	scene.post_response = {"ok": true, "id": 703, "name": "Retried hero"}
	await scene._recover_generation()
	_check(scene.posts.is_empty() and scene._pending_generation == pending, "startup unknown receipt never automatically creates a hero")
	scene._on_generate_pressed()
	await _idle(scene)
	_check(scene.lookups.size() == 2 and scene.posts == [pending], "explicit retry reconciles first and preserves original UUID/locale/boost")
	_check(scene._last_generated_hero.get("id") == 703, "same-key retry accepts authoritative response")
	scene.queue_free()
	await get_tree().process_frame

	# Only a definitive rejection plus unknown receipt permits a new intent.
	scene = _fixture()
	scene.post_response = {"ok": false, "_status_code": 422, "error": "controlled definitive rejection"}
	scene._on_generate_pressed()
	await _idle(scene)
	_check(scene._pending_generation.is_empty() and scene._boost_display.editable, "definitive rejection after 404 receipt unlocks a new intent")
	scene.queue_free()
	await get_tree().process_frame

	# Auth handoff must leave the first account's durable request untouched.
	scene = _fixture()
	scene.post_response = {"ok": true, "id": 704, "name": "Prior account hero"}
	scene._on_generate_pressed()
	var handoff: Dictionary = scene._pending_generation.duplicate(true)
	root.get_node("AppState").set_user({"id": OWNER + 1, "balance": "1000.00"})
	await get_tree().process_frame
	await get_tree().process_frame
	_check(store.load_pending(ORIGIN, OWNER).pending == handoff, "late response after account handoff cannot discard original account intent")
	_check(scene._last_generated_hero.is_empty() and store.load_pending(ORIGIN, OWNER + 1).pending.is_empty(), "late prior-account hero does not become another account's result")
	scene.queue_free()
	await get_tree().process_frame

	# The two known server rejections and local capacity hint share clear locales.
	scene = _fixture()
	root.get_node("HeroManager")._heroes = [{"id": 1}, {"id": 2}, {"id": 3}, {"id": 4}, {"id": 5}]
	for locale: String in ["en", "uk", "pl"]:
		Words.Language.set_locale(locale)
		_check(Words.text("generation_cost").contains("0") and Words.text("first_hero_note") != "first_hero_note", "free boost0 and normal starter route guidance is available in " + locale)
		_check(scene._generation_error_message({"error": "Maximum heroes limit reached"}) == Words.text("generation_capacity"), "server capacity rejection is localized in " + locale)
		_check(scene._generation_error_message({"error": "Insufficient available balance for generation"}) == Words.text("generation_insufficient"), "reserved-funds rejection is localized in " + locale)
		await scene._on_generate_pressed()
		_check(scene._status_label.text == Words.text("generation_capacity"), "early five-slot hint explains retained deleted heroes in " + locale)
	root.get_node("HeroManager")._heroes = []
	scene.queue_free()
	await get_tree().process_frame

	var info := Info.new()
	root.add_child(info)
	info.render({"id": 705, "name": "Saved identity", "hero_generation_level": 2, "skills": []})
	_check(info._name_label.text.contains("Saved identity") and not info._name_label.text.contains("<null>"), "normal profile displays the actual saved name without a null placeholder")
	_check(info._skills_label.text == Words.text("no_recorded_skills"), "empty server ability list is explicit, never invented")
	_check(info._generation_label.tooltip_text == Words.text("generation_quality_note"), "profile distinguishes innate quality from XP")
	info.queue_free()
	await get_tree().process_frame
	DirAccess.remove_absolute(ProjectSettings.globalize_path(STORE_PATH))
	await _test_startup_roster_race()
	print("[GenerationOperationTest] checks=%d failures=%d; controlled fixtures, no HTTP/DB" % [checks, failures.size()])
	get_tree().quit(0 if failures.is_empty() else 1)


func _test_startup_roster_race() -> void:
	HeroManager.set_script(StartupRosterFixture)
	AppState.set_user({"id": OWNER, "balance": "1000.00"})
	var scene: Variant = load("res://scenes/generation/HeroGenerationScene.tscn").instantiate()
	scene.set_script(StartupGenerationFixture)
	scene._generation_store = Operation.new("user://startup-generation.cfg")
	root.add_child(scene)
	scene._boost_display.text = "0"
	scene._load_data()
	await get_tree().process_frame
	await get_tree().process_frame
	scene._on_generate_pressed()
	_check(scene.posts.is_empty() and scene._generate_action_btn.disabled, "normal Generate is unavailable during initial user/roster read; early click cannot race stale roster")
	for frame in range(16):
		await get_tree().process_frame
	if scene.posts.is_empty():
		await scene._on_generate_pressed()
	for frame in range(16):
		await get_tree().process_frame
	_check(scene.posts.size() == 1 and HeroManager.get_heroes().size() == 1 and HeroManager.find_hero(901).get("name") == "Normal first hero", "first accepted generation refreshes actual owned roster before allowing another generation")
	scene.queue_free()
	await get_tree().process_frame
