extends Node

const Lesson := preload("res://scripts/ui/components/HeroLesson.gd")
const Words := preload("res://scripts/ui/components/LessonWords.gd")
const Language := preload("res://scripts/arena/ArenaText.gd")
const LONG_NAME := "Олександра Переможниця з найдовшим іменем · Aleksandra Niezwyciężona · One Last Journey to the Sun"
const SESSION := "e0c65cf2-d013-46fd-be2d-9f4bca535ed1"

class HeroFixture extends "res://scenes/hero/HeroScene.gd":
	var controlled_hero := {}
	func _load_data() -> void: pass
	func _hero_detail_get(endpoint: String) -> Dictionary:
		if controlled_hero.is_empty():
			return await super(endpoint)
		if endpoint == ApiRoutes.HEROES_BY_ID % 17:
			return controlled_hero
		return {"ok":true,"items":[]}

class ArenaFixture extends "res://scenes/arena/ArenaScene.gd":
	func _ready() -> void: pass

class MarketFixture extends "res://scenes/auction/AuctionScene.gd":
	func _ready() -> void: pass
	func _update_transaction_controls() -> void: pass

class MockLesson extends "res://scripts/ui/components/HeroLesson.gd":
	signal release
	var data: Dictionary
	var delayed := false
	var posts := []
	var lose := ""
	var reads := []
	func _read(path: String) -> Dictionary:
		reads.append(path)
		var value: Dictionary = data.session if path.begins_with("/training/") else data
		var copy := value.duplicate(true)
		if delayed:
			await release
		return copy
	func _write(path: String, payload: Dictionary, key: String) -> Dictionary:
		posts.append([path,payload.duplicate(true),key])
		if lose == "before":
			lose = ""
			return {"ok": false,"_status_code":0}
		if path.ends_with("/accept"):
			data.quota = "HELD"
			data.eligible = false
			data.reason = "held"
			data.offer = null
			data.session = {"ok":true,"schema":"lesson_v1","id":SESSION+str(posts.size()),"hero_id":data.hero_id,
				"owner_epoch":data.owner_epoch,"state":"QUEUED","block":0,"blocks":8,"started_at":null,
				"wait_reason":"combat","completed_at":null,"report":null}
		elif path.ends_with("/cancel"):
			data.quota = "AVAILABLE"
			data.eligible = true
			data.reason = "available"
			data.session.state = "CANCELLED"
			data.offer = {"id":"next","expires_at":"2026-12-19T13:09:10+00:00","blocks":8}
		elif path.ends_with("/policy"):
			data.progress.policy_revision = payload.revision
			return {"ok":true,"_status_code":200}
		if lose == "after":
			lose = ""
			return {"ok":false,"_status_code":503}
		return data.session.duplicate(true)


var checks := 0
var failures := []
var captures := []
var observed := {}
var mode := OS.get_environment("ARENA_STAGE3_RUN")
var output := OS.get_environment("ARENA_STAGE3_OUTPUT")
var viewport: SubViewport
var offscreen := OS.get_environment("ARENA_STAGE3_RUN") == "render" or OS.get_environment("ARENA_QA_CAPTURE") == "1"


func _ready() -> void:
	if offscreen:
		get_tree().root.unfocusable = true
		get_tree().root.mode = Window.MODE_MINIMIZED
	ChatManager.set_process(false)
	AppState.session_changed.disconnect(ChatManager._on_session_changed)
	_run.call_deferred()


func _check(ok: bool, label: String) -> void:
	checks += 1
	if not ok:
		failures.append(label)
		push_error("[Stage3] " + label)


func _frames(count := 3) -> void:
	for i in count:
		await get_tree().process_frame


func _run() -> void:
	var port := OS.get_environment("ARENA_QA_PORT") if mode == "live" else "1"
	_check(not output.is_empty() and ServerConfig.snapshot().demo_override and ServerConfig.base_url() == "http://127.0.0.1:" + port, "isolated loopback and output required")
	if failures.is_empty():
		var pair := OS.get_environment("ARENA_STAGE3_SIZE").split("x")
		var size := Vector2i(int(pair[0]),int(pair[1]))
		if offscreen:
			_check(DisplayServer.get_name() != "headless", "real renderer required")
			viewport = SubViewport.new()
			viewport.size = size
			viewport.render_target_update_mode = SubViewport.UPDATE_ALWAYS
			add_child(viewport)
			observed = {"device":RenderingServer.get_video_adapter_name(), "driver":DisplayServer.get_name()}
		else:
			get_tree().root.size = size
		if mode == "live":
			await _live()
		else:
			AppState.store_tokens("lesson-only-controlled","")
			AppState.set_user({"id":71})
			AppState.set_active_hero_id(17)
			if mode in ["layout","render"]:
				for locale: String in ["uk","pl","en"]:
					await _layout(locale)
			else:
				await _contracts()
	AppState.clear_tokens()
	await _frames()
	var data := {"checks":checks,"failures":failures,"geometry":captures,"observed":observed}
	if not output.is_empty():
		var file := FileAccess.open(output.path_join("checks.json"),FileAccess.WRITE)
		file.store_string(JSON.stringify(data,"  "))
		file.close()
	print("[Stage3] checks=%d failures=%d" % [checks,failures.size()])
	get_tree().quit(0 if failures.is_empty() else 1)


func _hero() -> Dictionary:
	return {"id":17,"owner_id":71,"owner_epoch":3,"name":LONG_NAME,"primary_role":"VANGUARD",
		"current_hp":140,"max_hp":140,"hero_generation_level":1,"condition":"healthy",
		"stats":{"health":100,"stamina":100,"defense":10,"agility":10,"speed":10,"vision":10,"luck":5,"willpower":5}}


func _available() -> Dictionary:
	return {"ok":true,"schema":"training_v1","hero_id":17,"owner_epoch":3,"mode":"one_v_one",
		"capability":"active_dodge","enabled":true,"eligible":true,"quota":"AVAILABLE","reason":"available",
		"sources":[],"session":null,"progress":{"mastery":0,"battle_xp":2,"policy_revision":0,"approved_revisions":[0]},
		"offer":{"id":"original","expires_at":"2026-12-19T19:58:10+00:00","blocks":8}}


func _terminal(lesson: MockLesson, promoted: bool) -> void:
	lesson.data.quota = "CONSUMED"
	lesson.data.eligible = false
	lesson.data.reason = "consumed"
	lesson.data.offer = null
	lesson.data.progress = {"mastery":4,"battle_xp":2,"policy_revision":1 if promoted else 0,
		"approved_revisions":[0,1] if promoted else [0]}
	lesson.data.session = {"ok":true,"schema":"lesson_v1","id":SESSION,"hero_id":17,"owner_epoch":3,
		"state":"COMPLETED","block":8,"blocks":8,"started_at":"2026-12-19T19:56:12Z","completed_at":"2026-12-19T19:56:47Z",
		"report":{"before":{"opportunities":12,"successes":0},"after":{"opportunities":12,"successes":3},
			"opportunities":12,"attempts":6,"successes":3,"late":1,"false_reactions":0,"insufficient_stamina":2,
			"mastery":4,"promoted":promoted,"reason":"accepted" if promoted else "no_benefit"}}


func _visible(node: Control) -> bool:
	return is_instance_valid(node) and node.is_visible_in_tree() and node.size.x>0 and node.size.y>0 and node.get_viewport().get_visible_rect().grow(1.0).encloses(node.get_global_rect())


func _click(button: Button) -> void:
	if not _visible(button) or button.disabled:
		_check(false,"visible enabled action expected")
		return
	if offscreen:
		button.pressed.emit()
		await _frames(3)
		return
	var position := button.get_global_rect().get_center()
	var motion := InputEventMouseMotion.new()
	motion.position = position
	motion.global_position = position
	Input.parse_input_event(motion)
	await _frames(1)
	for pressed: bool in [true,false]:
		var click := InputEventMouseButton.new()
		click.button_index = MOUSE_BUTTON_LEFT
		click.pressed = pressed
		click.position = position
		click.global_position = position
		Input.parse_input_event(click)
		await _frames(2)


func _capture(lesson: Lesson, note: String) -> void:
	await _frames(5)
	var size := lesson.get_viewport().get_visible_rect().size
	_check("%dx%d" % [size.x,size.y]==OS.get_environment("ARENA_STAGE3_SIZE"),note+": viewport dimensions")
	_check(is_instance_valid(lesson._overlay),note+": lesson open")
	if not is_instance_valid(lesson._overlay):
		return
	var card: Control = lesson.find_child("LessonCard",true,false)
	var title: Label = lesson.find_child("LessonHero",true,false)
	_check(_visible(card),note+": visible panel")
	_check(title.tooltip_text==lesson._hero_name and not lesson._hero_name.is_empty(),note+": complete name")
	if mode == "render":
		_check(title.tooltip_text==LONG_NAME,note+": long name intact")
	var scroll := lesson._content.get_parent() as ScrollContainer
	_check(not scroll.get_h_scroll_bar().visible,note+": no horizontal overflow")
	var rects := []
	var buttons := []
	for node: Node in card.find_children("*","Button",true,false):
		var button := node as Button
		if not button.is_visible_in_tree():
			continue
		_check(_visible(button),note+": reachable "+str(button.name))
		var rect := button.get_global_rect()
		_check(rect.size.x >= button.get_combined_minimum_size().x,note+": readable caption")
		for prior: Rect2 in buttons:
			_check(not prior.intersects(rect),note+": no button overlap")
		buttons.append(rect)
		rects.append([str(button.name),rect.position.x,rect.position.y,rect.size.x,rect.size.y])
	for row: Label in lesson._content.get_children():
		_check(row.size.y >= row.get_combined_minimum_size().y,note+": line not vertically clipped")
	var capture := {"state":note,"controls":rects,"viewport":[size.x,size.y]}
	if offscreen:
		# Render only to the engine target, never to the foreground desktop.
		RenderingServer.force_draw(false)
		await _frames(2)
		RenderingServer.force_draw(false)
		var image := viewport.get_texture().get_image()
		_check(image != null and not image.is_empty() and image.get_size()==viewport.size,note+": real viewport pixels")
		if image != null and not image.is_empty() and (mode != "live" or failures.is_empty()):
			capture["png"] = note+".png"
			_check(image.save_png(output.path_join(capture.png))==OK,note+": save original framebuffer")
	captures.append(capture)


func _layout(locale: String) -> void:
	Language.set_locale(locale)
	var page: Control = load("res://scenes/hero/HeroScene.tscn").instantiate()
	page.set_script(HeroFixture)
	if mode == "render":
		viewport.add_child(page)
	else:
		add_child(page)
	page.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	var parent: Node = page._lesson.get_parent()
	var index: int = page._lesson.get_index()
	parent.remove_child(page._lesson)
	page._lesson.free()
	var lesson := MockLesson.new()
	page._lesson = lesson
	parent.add_child(lesson)
	parent.move_child(lesson,index)
	lesson.data = _available()
	if locale == "pl":
		lesson.data.sources = [{"slot":"helmet","item_instance_id":54321,"template_item_id":17}]
	page.controlled_hero = _hero()
	page.controlled_hero.ok = true
	page._build_hero_strip([_hero()])
	await page._set_current_hero(17)
	await _frames(7)
	_check(_visible(lesson) and lesson.text==Words.word("open"),locale+": localized lesson in Hero")
	for sibling: Node in parent.get_children():
		if sibling is Button and sibling!=lesson and sibling.visible:
			_check(_visible(sibling) and not sibling.get_global_rect().intersects(lesson.get_global_rect()),locale+": action row")
	await _click(lesson)
	await _capture(lesson,locale+"-offer")
	if is_instance_valid(lesson._overlay):
		await _click(lesson.find_child("LessonAccept",true,false))
		await _capture(lesson,locale+"-queue")
		_check(lesson.posts.size()==1,locale+": exactly one command")
		_terminal(lesson,true)
		await lesson._refresh()
		await _capture(lesson,locale+"-result")
		_check(lesson.find_child("LessonDecision",true,false).text==Words.word("accepted"),locale+": decision")
		if mode == "render":
			_terminal(lesson,false)
			await lesson._refresh()
			await _capture(lesson,locale+"-retained")
		await _click(lesson.find_child("LessonClose",true,false))
		_check(not is_instance_valid(lesson._overlay),locale+": exit")
	page.queue_free()
	await _frames(5)


func _contracts() -> void:
	var lesson := MockLesson.new()
	add_child(lesson)
	lesson.data = {"ok":true,"enabled":false}
	lesson.bind_hero(_hero())
	_check(not lesson.visible,"switch off")
	lesson.data = _available()
	var wrong := _hero()
	wrong.owner_id = 72
	lesson.bind_hero(wrong)
	_check(not lesson.visible,"explicit foreign owner")
	var compact := _hero()
	compact.erase("owner_id")
	lesson.bind_hero(compact)
	_check(lesson.visible,"owner-only compact HeroRead")
	lesson.bind_hero(_hero())
	_check(lesson.visible,"available")
	lesson.open_lesson()
	_check(lesson.find_child("LessonAccept",true,false)!=null,"accept visible")
	var stale := lesson.find_child("LessonAccept",true,false) as Button
	lesson._refresh()
	stale.pressed.emit()
	_check(lesson.posts.is_empty(),"old control cannot submit after offer reload")
	lesson.lose = "before"
	lesson.find_child("LessonAccept",true,false).pressed.emit()
	_check(not lesson._pending.is_empty() and lesson.posts.size()==1,"lost response retains command")
	lesson.data.offer.id = "new-offer"
	lesson._refresh()
	_check(lesson.posts.size()==1,"refresh never posts")
	lesson.find_child("LessonRetry",true,false).pressed.emit()
	_check(lesson.posts.size()==2 and lesson.posts[0]==lesson.posts[1],"retry same intent and original offer")
	_check(lesson._session().state=="QUEUED","queued")
	lesson.find_child("LessonCancel",true,false).pressed.emit()
	_check(lesson._session().state=="CANCELLED" and lesson._data.quota=="AVAILABLE","cancel returns entitlement")
	lesson.lose = "after"
	lesson.find_child("LessonAccept",true,false).pressed.emit()
	_check(lesson.posts.size()==4 and lesson._pending.is_empty(),"lost committed response resolved by status")
	lesson.data.session.state = "LEASED"
	lesson._refresh()
	_check(lesson.find_child("LessonCancel",true,false)!=null,"leased but not started can cancel")
	lesson.data.session.state = "RUNNING"
	lesson.data.session.started_at = "2026-12-19T19:56:12Z"
	lesson._refresh()
	_check(lesson.find_child("LessonCancel",true,false)==null,"no cancel after start")
	lesson.data.session.state = "QUEUED"
	lesson._refresh()
	_check(lesson.find_child("LessonCancel",true,false)==null,"no cancel between blocks")
	_terminal(lesson,false)
	lesson._refresh()
	_check(lesson.find_child("LessonDecision",true,false).text==Words.word("no_benefit"),"kept prior tactic")
	_check(lesson.find_child("LessonAccept",true,false)==null,"quota consumed after rejection")
	_terminal(lesson,true)
	lesson._refresh()
	_check("0 / 12" in lesson.find_child("LessonComparison",true,false).text,"before denominator")
	_check("3 / 12" in lesson.find_child("LessonComparison",true,false).text,"after denominator")
	_check("+4" in lesson.find_child("LessonMastery",true,false).text,"lesson gain separate from total")
	lesson.data.enabled = false
	lesson.data.reason = "disabled"
	lesson._refresh()
	_check(lesson.visible and lesson.find_child("LessonAccept",true,false)==null and lesson.find_child("LessonRestore",true,false)!=null,"progress and rollback independent from lesson switch")
	lesson.find_child("LessonRestore",true,false).pressed.emit()
	_check(lesson.posts[-1][1]=={"revision":0,"owner_epoch":3},"restore exact approved revision")
	_check(lesson._data.progress.battle_xp==2 and lesson._data.quota=="CONSUMED","practice and restore cannot award combat XP")
	var before := lesson.posts.size()
	AppState.store_tokens("lesson-only-controlled","",true)
	await _frames()
	_check(lesson.posts.size()==before and lesson._session().state=="COMPLETED","reconnected with GET only")
	lesson.data.owner_epoch = 4
	lesson._refresh()
	_check(not lesson.visible and lesson._data.is_empty(),"sale epoch invalidates")
	lesson.data = _available()
	lesson.delayed = true
	lesson.bind_hero(_hero())
	AppState.set_active_hero_id(19)
	lesson.release.emit()
	_check(not lesson.visible and lesson._data.is_empty(),"stale response cannot follow new hero")
	AppState.set_active_hero_id(17)
	lesson.delayed = false
	lesson.bind_hero(_hero())
	ServerConfig.connection_changed.emit()
	_check(not lesson.visible and lesson._data.is_empty(),"server change clears")
	lesson.bind_hero(_hero())
	AppState.set_user({"id":72})
	_check(not lesson.visible and lesson._data.is_empty(),"account change clears")
	var summary := {"mastery":4,"samples":12,"battle_xp":11,"secret":"must not display"}
	_check("must not display" not in Words.auction_text(summary) and "12" in Words.auction_text(summary),"public summary only")
	_check(Words.combat_receipt(null).is_empty(),"no XP guessed from old result")
	_check(Words.combat_receipt({"hero_id":17,"earned":5,"total":4}).is_empty(),"inconsistent XP rejected")
	_check("+2" in Words.combat_receipt({"hero_id":17,"earned":2,"total":5}),"earned XP distinct from total")
	var arena: Control = load("res://scenes/arena/ArenaScene.tscn").instantiate()
	arena.set_script(ArenaFixture)
	add_child(arena)
	var sale: Control = load("res://scenes/auction/AuctionScene.tscn").instantiate()
	sale.set_script(MarketFixture)
	add_child(sale)
	for locale: String in ["uk","pl","en"]:
		Language.set_locale(locale)
		var xp := {"hero_id":17,"earned":2,"total":5}
		arena._render_result_details({"viewer_outcome":"victory","combat_xp":xp},[])
		_check(Words.combat_receipt(xp) in arena._result_details.text,locale+": player XP belongs to confirmed result")
		arena._render_result_details({"viewer_outcome":"defeat"},[])
		_check(Words.combat_receipt(xp) not in arena._result_details.text,locale+": no repeated XP on old result")
		sale._selected_row = {"kind":"hero","display_name":LONG_NAME,"price":"11.00","gen":1,"end_time":"2030-01-01",
			"raw":{"training_summary":summary,"status":"active"}}
		sale._render_selected_detail()
		_check(Words.auction_text(summary) in sale._selected_detail.text and "must not display" not in sale._selected_detail.text,locale+": lot only shows public summary")
	sale.queue_free()
	arena.queue_free()
	lesson.queue_free()
	await _frames()


func _wait_idle(lesson: Lesson) -> void:
	var until := Time.get_ticks_msec()+36000
	while lesson._busy and Time.get_ticks_msec()<until:
		await _frames(1)
	_check(not lesson._busy,"server response completed")
	await _frames(5)


func _live() -> void:
	var uid := int(OS.get_environment("ARENA_QA_USER"))
	var hid := int(OS.get_environment("ARENA_QA_HERO"))
	var token := OS.get_environment("ARENA_QA_TOKEN")
	var action := OS.get_environment("ARENA_QA_LESSON_ACTION")
	_check(not offscreen or action == "report", "live capture only permits read-only report")
	_check(uid>0 and hid>0 and not token.is_empty(),"explicit isolated account")
	if not failures.is_empty():
		return
	AppState.store_tokens(token,"")
	AppState.set_user({"id":uid})
	AppState.set_active_hero_id(hid)
	var health := await NetworkManager.get_json("/health/ready")
	_check(health.get("_status_code")==200 and health.get("ready")==true,"API ready")
	if not failures.is_empty():
		return
	var page: Control = load("res://scenes/hero/HeroScene.tscn").instantiate()
	page.set_script(HeroFixture)
	if offscreen:
		viewport.add_child(page)
	else:
		add_child(page)
	page.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	var lesson: Lesson = page._lesson
	# Only roster discovery is omitted. The ordinary owner detail, lesson
	# binding, gear request and press handlers run on the real HeroScene.
	await page._set_current_hero(hid)
	var hero: Dictionary = page._current_hero
	_check(hero.get("ok")==true and hero.get("id")==hid,"hero owned")
	_check(page._equipment_loaded, "authenticated equipment read")
	await _wait_idle(lesson)
	_check(_visible(lesson),"live button")
	if _visible(lesson):
		await _click(lesson)
		await _wait_idle(lesson)
		_check(is_instance_valid(lesson._overlay),"live button opened lesson")
		if action in ["accept","cancel"]:
			var button: Button = lesson.find_child("LessonAccept" if action=="accept" else "LessonCancel",true,false)
			_check(_visible(button),"authorized live action available")
			if _visible(button):
				await _click(button)
				await _wait_idle(lesson)
		var session := lesson._session()
		observed = {"hero_id":hid,"epoch":hero.owner_epoch,"quota":lesson._data.get("quota"),
			"id":session.get("id"),"state":session.get("state"),"progress":lesson._data.get("progress"),
			"gear_count":page._equipment_by_slot.size()}
		if session.get("report") is Dictionary:
			observed["comparison"] = session.report.get("after")
			observed["before"] = session.report.get("before")
			observed["promoted"] = session.report.get("promoted")
			observed["reason"] = session.report.get("reason")
		if action in ["accept","active"]:
			_check(session.get("state") in Lesson.ACTIVE or session.get("state")=="COMPLETED","owned lesson accepted")
		if action=="cancel":
			_check(session.get("state")=="CANCELLED" and lesson._data.get("quota")=="AVAILABLE","cancellation delivered")
		if action=="report":
			_check(session.get("state")=="COMPLETED" and lesson._data.get("quota")=="CONSUMED","terminal quota")
			_check(lesson.find_child("LessonDecision",true,false)!=null,"visible private decision after reconnect")
			if offscreen and failures.is_empty():
				observed["device"] = RenderingServer.get_video_adapter_name()
				observed["driver"] = DisplayServer.get_name()
				await _capture(lesson,"live-report")
	page.queue_free()
	await _frames()
