extends SceneTree
## Production callback transport against the runner's real loopback HTTP stub.
## No real account, campaign, battle, database, graphical window or input.
var checks := 0
var failures: Array[String] = []
var output := OS.get_environment("SPONSOR_HTTP_FIXTURE")
var fixture: Dictionary
var observations: Array[Dictionary] = []
func _initialize() -> void:
	_run.call_deferred()
func check(value: bool, label: String) -> void:
	checks += 1
	if not value:
		failures.append(label)
		push_error(label)
func mode(case_name: String, extra: Dictionary = {}) -> void:
	var values := extra.duplicate(true)
	values["case"] = case_name
	var file := FileAccess.open(output.path_join("mode.json"),FileAccess.WRITE)
	file.store_string(JSON.stringify(values))
	file.close()
func signal_exists(case_name: String, kind: String) -> bool:
	return FileAccess.file_exists(output.path_join(case_name + "-" + kind + ".signal"))
func received(case_name: String, kind: String) -> void:
	var deadline := Time.get_ticks_msec()+2500
	while not signal_exists(case_name,kind) and Time.get_ticks_msec()<deadline:
		await process_frame
	check(signal_exists(case_name,kind),"real HTTP received " + case_name + "/" + kind)
func release(case_name: String, kind: String) -> void:
	var file := FileAccess.open(output.path_join(case_name + "-release-" + kind + ".signal"),FileAccess.WRITE)
	file.store_string("release")
	file.close()
func settle(placement: Node, timeout_ms := 3000) -> void:
	var deadline := Time.get_ticks_msec()+timeout_ms
	while placement._busy and Time.get_ticks_msec()<deadline:
		await process_frame
	await process_frame
	check(not placement._busy,"production single flight completed")
func create_placement(reports := false) -> Node:
	var placement: Node = load("res://tests/support/VisibleSponsorPlacement.gd").new()
	placement.configure("match","arena_wall","1")
	placement.test_presented = reports
	root.add_child(placement)
	return placement
func function_states(node: Node) -> Array:
	var states: Array = []
	var candidates: Array[Node] = node.get_children()
	candidates.append_array(root.find_children("*","HTTPRequest",true,false))
	for child: Node in candidates:
		if child is HTTPRequest or child is Timer:
			for info: Dictionary in child.get_signal_list():
				for connection: Dictionary in child.get_signal_connection_list(info.name):
					var callback: Callable = connection.callable
					var target: Object = callback.get_object()
					if target != null and target.get_class()=="GDScriptFunctionState":
						states.append(str(target.get_instance_id()))
	return states
func _run() -> void:
	fixture = JSON.parse_string(FileAccess.get_file_as_string(output.path_join("fixture.json")))
	var app: Node = root.get_node("AppState")
	# This test owns only Sponsor traffic, not the independent chat subsystem.
	var chat: Node = root.get_node("ChatManager")
	app.session_changed.disconnect(chat._on_session_changed)
	chat.set_process(false)
	app.store_tokens("isolated-stub-token","",true)
	app.set_user({"id":991001,"nickname":"Isolated sponsor fixture"})
	# Normal authenticated and anonymous eligible text remain supported.
	mode("valid-auth")
	var placement := create_placement()
	await received("valid-auth","metadata")
	await settle(placement)
	check(not placement._payload.is_empty() and placement._title.text=="valid-auth","real valid text response applied")
	check(placement._nonce=="nonce-valid-auth","server presentation identity preserved")
	check(function_states(placement).is_empty(),"callback HTTP owns no suspended scene function")
	placement.free()
	app.clear_tokens()
	mode("valid-anonymous")
	placement = create_placement()
	await received("valid-anonymous","metadata")
	await settle(placement)
	check(not placement._payload.is_empty(),"anonymous approved presentation still applied")
	placement.free()
	app.store_tokens("isolated-stub-token","",true)
	app.set_user({"id":991001})
	# Real response held until the scene owner is gone, without a logout.
	mode("metadata-free",{"hold_metadata":true})
	placement = create_placement()
	await received("metadata-free","metadata")
	check(function_states(placement).is_empty(),"pending metadata has no suspended function state")
	var removed: WeakRef = weakref(placement)
	var free_started := Time.get_ticks_usec()
	placement.free()
	var free_elapsed := Time.get_ticks_usec()-free_started
	observations.append({"case":"metadata-free","free_us":free_elapsed})
	check(removed.get_ref()==null and free_elapsed<100000,"normal navigation immediately removes pending metadata owner under100ms")
	release("metadata-free","metadata")
	await create_timer(0.10).timeout
	# Session/room changes still fence an old successful response.
	for case_name: String in ["session-fence","room-fence"]:
		mode(case_name,{"hold_metadata":true})
		placement = create_placement()
		await received(case_name,"metadata")
		placement.hide()
		if case_name=="session-fence": app.clear_tokens()
		else: placement.configure("match","arena_wall","2")
		release(case_name,"metadata")
		await settle(placement)
		check(placement._payload.is_empty() and placement._nonce.is_empty(),"late successful " + case_name + " cannot publish")
		placement.free()
		app.store_tokens("isolated-stub-token","",true)
		app.set_user({"id":991001})
	# A detached view can be reused. An old reply must not finish its new flight.
	mode("flight-old",{"hold_metadata":true})
	placement = create_placement()
	await received("flight-old","metadata")
	root.remove_child(placement)
	mode("flight-new",{"hold_metadata":true})
	root.add_child(placement)
	placement.configure("match","arena_wall","2")
	await received("flight-new","metadata")
	release("flight-old","metadata")
	await create_timer(0.10).timeout
	check(placement._busy and placement._payload.is_empty(),"late old reply cannot clear the reused view's current flight")
	release("flight-new","metadata")
	await settle(placement)
	check(placement._title.text=="flight-new" and not placement._payload.is_empty(),"reused view publishes only its fresh room response")
	placement.free()
	# Real approved first-party PNG, immutable cache, and wrong MIME rejection.
	mode("valid-image",{"image":true})
	placement = create_placement()
	await received("valid-image","image")
	await settle(placement)
	check(placement._image.visible and placement._image.texture!=null,"real PNG downloaded, verified, decoded and applied")
	check(placement._image.texture.get_width()==4 and placement._image.texture.get_height()==1,"declared PNG dimensions retained")
	placement.free()
	mode("cached-image",{"image":true})
	placement = create_placement()
	await received("cached-image","metadata")
	await settle(placement)
	check(placement._image.texture!=null and not signal_exists("cached-image","image"),"immutable bytes cache avoids second asset GET after fresh eligibility")
	placement.free()
	# Distinct bytes prevent a cache hit in lifetime and MIME cases.
	mode("image-free",{"image":true,"asset_index":1,"hold_image":true})
	placement = create_placement()
	await received("image-free","image")
	check(function_states(placement).is_empty(),"pending image has no suspended function state")
	removed = weakref(placement)
	free_started = Time.get_ticks_usec()
	placement.free()
	free_elapsed = Time.get_ticks_usec()-free_started
	observations.append({"case":"image-free","free_us":free_elapsed})
	check(removed.get_ref()==null and free_elapsed<100000,"normal navigation immediately removes pending image owner under100ms")
	release("image-free","image")
	await create_timer(0.10).timeout
	mode("mime-reject",{"image":true,"asset_index":2,"wrong_mime":true})
	placement = create_placement()
	await received("mime-reject","image")
	await settle(placement)
	check(placement._payload.is_empty() and placement._image.texture==null,"unexpected image MIME remains a neutral fallback")
	placement.free()
	mode("http-failure",{"status":503})
	placement = create_placement()
	await received("http-failure","metadata")
	await settle(placement)
	check(placement._payload.is_empty(),"failed optional metadata falls back")
	placement.free()
	mode("http-timeout",{"hold_metadata":true,"hold_seconds":5.0})
	placement = create_placement()
	await received("http-timeout","metadata")
	var timeout_started := Time.get_ticks_msec()
	await settle(placement,5000)
	var timeout_elapsed := Time.get_ticks_msec()-timeout_started
	check(placement._payload.is_empty() and timeout_elapsed>=3800 and timeout_elapsed<5000,"real unresponsive metadata keeps the existing bounded four-second deadline")
	observations.append({"case":"http-timeout","elapsed_ms":timeout_elapsed})
	placement.free()
	release("http-timeout","metadata")
	# A node-owned report delay is removed with a view, without a coroutine.
	mode("report-timer-free")
	placement = create_placement(true)
	await received("report-timer-free","metadata")
	await settle(placement)
	await process_frame
	check(not placement._report_timer.is_stopped(),"valid visible placement schedules one-second report")
	check(function_states(placement).is_empty(),"display delay owns no suspended function state")
	placement.free()
	await create_timer(1.10).timeout
	check(not signal_exists("report-timer-free","report"),"removed view sends no late display report")
	mode("valid-report",{"hold_report":true})
	placement = create_placement(true)
	await received("valid-report","report")
	check(placement._display_reported,"visible report is dispatched once after full delay")
	placement._report_visible(placement._generation)
	check(function_states(placement).is_empty(),"pending report HTTP owns no suspended function state")
	placement.free()
	release("valid-report","report")
	await create_timer(0.10).timeout
	# Single flight coalesces repeated refreshes while the request is held.
	mode("queued-refresh",{"hold_metadata":true})
	placement = create_placement()
	await received("queued-refresh","metadata")
	placement.refresh()
	placement.refresh()
	check(placement._busy and placement._queued_refresh,"repeat refresh is coalesced during existing request")
	release("queued-refresh","metadata")
	await settle(placement)
	await create_timer(0.10).timeout
	check(not placement._busy and not placement._queued_refresh,"coalesced refresh completes and resets flags")
	placement.free()
	await create_timer(0.15).timeout
	check(root.find_children("*","HTTPRequest",true,false).is_empty(),"all optional transports disposed after owners disappear")
	var result := {"checks":checks,"failures":failures,"observations":observations,"scope":"Headless production HTTP/image/cache/context/report lifetime; isolated loopback stub; simulated report visibility; no real user, database, GPU or input"}
	var file := FileAccess.open(output.path_join("result.json"),FileAccess.WRITE)
	file.store_string(JSON.stringify(result,"  "))
	file.close()
	print("[SponsorPlacementLifetime] ",JSON.stringify(result))
	quit(0 if failures.is_empty() else 1)
