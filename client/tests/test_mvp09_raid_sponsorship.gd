extends SceneTree
## Scope B pre-Raid integration is production UI plus explicitly controlled
## advertising responses. This fixture creates no real Raid, combat or loot.
const ROOM := "11111111-2222-4333-8444-555555555555"
const OTHER_ROOM := "22222222-2222-4333-8444-555555555555"
const BATTLE := "33333333-2222-4333-8444-555555555555"
var checks := 0
var failures := 0


func _initialize() -> void:
	_run.call_deferred()


func _check(value: bool, message: String) -> void:
	checks += 1
	if not value:
		failures += 1
		push_error(message)


func _frames(count := 4) -> void:
	for index in range(count):
		await process_frame


func _response(code: String, battle: Variant = null, after_combat := false) -> Dictionary:
	return {"ok": true, "schema_version": 1, "billable": false, "context_key": "raid:" + ROOM,
		"presentation_nonce": "controlled-fixture-ticket", "measurement": "untrusted_nonbillable",
		"raid_battle_uuid": battle, "raid_assignment_after_combat": after_combat,
		"raid_reference": {"raid_room_id": ROOM, "battle_uuid": battle},
		"placements": [{"code": code, "fallback": false, "campaign_id": 91, "creative_id": 92,
			"sponsor_name": "Fictional Raid fixture", "creative": {"format": "text", "text": "Approved controlled copy"}}]}


func _run() -> void:
	var sponsor_script: Variant = load("res://scripts/ui/experience/SponsorPlacement.gd")
	var controlled: Variant = load("res://tests/fixtures/Mvp09DelayedRaidSponsor.gd")
	var flow_script: Variant = load("res://scripts/raid/RaidClientFlow.gd")
	var replay_script: Variant = load("res://scenes/debug/CombatReplayScene.gd")
	var sponsor: Variant = controlled.new()
	sponsor.visible = false
	sponsor.configure_raid(ROOM, "raid_room_card")
	root.add_child(sponsor)
	await _frames()
	var body: Dictionary = sponsor._presentation_body()
	_check(body.get("context") == "raid" and body.get("raid_room_id") == ROOM and not body.has("room_id"), "typed Raid request has only canonical UUID namespace")
	for invalid: Variant in [18, "18", "abcdef01-2222-4333-8444-555555555555".to_upper(), " " + ROOM, ROOM + " ", "not-a-uuid"]:
		_check(not sponsor_script.canonical_raid_uuid(invalid), "noncanonical or numeric Raid identifier rejected: " + str(invalid))
	sponsor.configure("raid", "raid_room_card", ROOM)
	_check(sponsor._presentation_body().is_empty(), "generic match room argument cannot silently configure Raid")
	sponsor.configure_raid(ROOM, "arena_wall")
	_check(sponsor._presentation_body().is_empty(), "PvP placement is never reinterpreted as Raid")
	sponsor.configure("match", "arena_wall", "18")
	_check(sponsor._presentation_body().get("room_id") == 18 and not sponsor._presentation_body().has("raid_room_id"), "old numeric match request remains unchanged")
	sponsor.configure_raid(ROOM, "raid_result_credit", BATTLE)
	var response := _response("raid_result_credit", BATTLE, true)
	_check(sponsor._presentation_valid(response), "saved canonical Raid response agrees with room and battle")
	for field: String in ["context_key", "raid_battle_uuid", "raid_reference", "raid_assignment_after_combat"]:
		var invalid := response.duplicate(true)
		invalid.erase(field)
		_check(not sponsor._presentation_valid(invalid), "missing explicit Raid identity field rejected: " + field)
	var wrong := response.duplicate(true)
	wrong.raid_battle_uuid = OTHER_ROOM
	wrong.raid_reference.battle_uuid = OTHER_ROOM
	_check(not sponsor._presentation_valid(wrong), "another committed battle cannot supply current replay advertising")
	wrong = response.duplicate(true)
	wrong.raid_reference.raid_room_id = OTHER_ROOM
	_check(not sponsor._presentation_valid(wrong), "another canonical room response rejected")
	var signature: String = sponsor._context_signature()
	var generation: int = sponsor._generation
	sponsor.configure_raid(OTHER_ROOM, "raid_result_credit", BATTLE)
	_check(not sponsor._context_current(generation, signature), "late different Raid room response is fenced")
	sponsor.configure_raid(ROOM, "raid_result_credit", OTHER_ROOM)
	_check(not sponsor._context_current(generation, signature), "late different battle presentation is fenced")
	var words: Variant = load("res://scripts/arena/ArenaText.gd")
	var old_locale: String = words.current_locale()
	sponsor.configure_raid(ROOM, "raid_result_credit", BATTLE)
	signature = sponsor._context_signature()
	generation = sponsor._generation
	words.set_locale("pl" if old_locale != "pl" else "en")
	_check(not sponsor._context_current(generation, signature), "late different locale Raid response is fenced")
	words.set_locale(old_locale)
	var package := {"ok": true, "manifest": {"mode": "raid", "battle_uuid": BATTLE, "initial_state": {"mode": "raid", "battle_uuid": BATTLE}}}
	var reference := {"context": "raid", "raid_room_id": ROOM, "battle_uuid": BATTLE}
	var before_package := JSON.stringify(package)
	_check(flow_script.sponsorship_reference_valid(reference, package), "presentation descriptor agrees with loaded canonical replay identity")
	var flow: Variant = flow_script.new()
	flow.room = {"id": ROOM}
	flow.result = {"room_id": ROOM, "battle_uuid": BATTLE}
	flow.replay_package = package
	_check(flow.replay_sponsorship_reference() == reference, "flow constructs separate descriptor after result and replay agree")
	_check(JSON.stringify(package) == before_package, "descriptor construction never edits authoritative replay data")
	flow.result.room_id = OTHER_ROOM
	_check(flow.replay_sponsorship_reference().is_empty(), "mismatched result room cannot create a presentation reference")
	var replay: Variant = replay_script.new()
	var launch := {"data_source": "raid-v2-canonical", "sponsorship_reference": reference}
	_check(replay._replay_sponsorship_reference(launch, package) == reference, "canonical replay explicitly dispatches Raid context")
	for conflicting: Variant in [18, ROOM, "18"]:
		var invalid := launch.duplicate(true)
		invalid.room_id = conflicting
		_check(replay._replay_sponsorship_reference(invalid, package).is_empty(), "ambiguous Raid launch never falls back to PvP: " + str(conflicting))
	var invalid := launch.duplicate(true)
	invalid.sponsorship_reference.battle_uuid = OTHER_ROOM
	_check(replay._replay_sponsorship_reference(invalid, package).is_empty(), "launch descriptor must match the loaded battle")
	_check(replay._replay_sponsorship_reference({"data_source": "backend.replay_endpoints", "room_id": 18}, package).is_empty(), "Raid manifest can never be used as numeric match context")
	var match_package := {"ok": true, "manifest": {"mode": "one_v_one", "initial_state": {"mode": "one_v_one"}}}
	_check(replay._replay_sponsorship_reference({"data_source": "backend.replay_endpoints", "room_id": 18}, match_package) == {"context": "match", "room_id": 18}, "supported existing match dispatch preserved")
	replay.free()
	# Actual normal pre-Raid UI with the existing accepted ready-less fixture.
	var prior: Variant = load("res://tests/test_raid_client_contract.gd")
	var scene: Variant = load("res://scenes/arena/ArenaScene.tscn").instantiate()
	scene.set_script(prior.ArenaFixture)
	root.add_child(scene)
	var app: Variant = root.get_node("AppState")
	var heroes: Variant = root.get_node("HeroManager")
	var old_user: Dictionary = app.user_data().duplicate(true)
	var old_heroes: Array = heroes._heroes.duplicate(true)
	app.set_user({"id": 71})
	heroes._heroes = [{"id": 701, "name": "Owned fixture hero", "available_for_gameplay": true}]
	scene._raid_active = true
	scene._raid_flow = flow_script.new()
	scene._mode_selection_panel.get_node("ModeButtons").hide()
	scene._mode_selection_panel.get_node("ModeTitle").hide()
	scene._ensure_raid_surface()
	var card: Variant = controlled.new()
	card.visible = false
	card.response = _response("raid_room_card")
	var pixels := Image.create(512, 128, false, Image.FORMAT_RGBA8)
	pixels.fill(Color("40b4bd"))
	var png := pixels.save_png_to_buffer()
	var hash := HashingContext.new()
	hash.start(HashingContext.HASH_SHA256)
	hash.update(png)
	var digest := hash.finish().hex_encode()
	var creative := {"format": "image", "asset_url": "/sponsorship/assets/" + digest + ".png", "sha256": digest, "width": 512, "height": 128, "alt_text": "Owned controlled Raid PNG"}
	var texture: Texture2D = card._decode_image(png, creative)
	card._cache_asset(root.get_node("ServerConfig").base_url() + ":" + digest, texture, creative)
	card.response.placements[0].creative = creative
	scene._raid_sponsor = card
	scene._raid_surface.add_child(card)
	var room := {"id": ROOM, "state": "LOCKED", "raid_leader_user_id": 71, "participants": [{"user_id": 71, "hero_id": 701, "participant_state": "ACTIVE", "is_ready": false}]}
	scene._render_raid_room_state("LOCKED", room)
	await _frames()
	_check(card.context_key == "raid" and card.raid_room_id == ROOM and not card._payload.is_empty() and card._image.texture != null, "production pre-Raid room renders verified controlled PNG sponsor")
	_check(scene._raid_surface.find_child("RaidReadyHero_701", true, false) != null and not scene._raid_surface.find_child("RaidReadyHero_701", true, false).disabled, "advertising is not a Ready prerequisite")
	var card_id: int = card.get_instance_id()
	generation = card._generation
	var requests: int = card.requests.size()
	scene._render_raid_room_state("LOCKED", room)
	scene._render_raid_room_state("LOCKED", room)
	await _frames()
	_check(scene._raid_sponsor.get_instance_id() == card_id and card._generation == generation and card.requests.size() == requests, "normal polling reuses one card/ticket and never requests per frame")
	card.response = {}
	card.refresh()
	await _frames()
	_check(card._payload.is_empty() and card._nonce.is_empty(), "controlled advertising failure leaves neutral pre-Raid UI")
	_check(not scene._raid_surface.find_child("RaidReadyHero_701", true, false).disabled, "failed advertising leaves normal Ready enabled")
	room.state = "READY_COUNTDOWN"
	room.participants[0].is_ready = true
	scene._render_raid_room_state("STARTING", room)
	_check(not scene._raid_surface.find_child("RaidStartRoom", true, false).disabled, "failed advertising leaves normal all-ready Start enabled")
	for locale: String in ["en", "uk", "pl"]:
		words.set_locale(locale)
		card.response = _response("raid_result_credit", BATTLE, true)
		card.configure_raid(ROOM, "raid_result_credit", BATTLE, true)
		card.refresh()
		await _frames()
		var expected := {"en": "Advertising during Raid replay", "uk": "Реклама під час повтору рейду", "pl": "Reklama podczas powtórki rajdu"}
		_check(card._disclosure.text.begins_with(expected[locale]), "post-combat assignment is truthfully disclosed in " + locale)
	words.set_locale(old_locale)
	# Empty-payload pending Raid JSON must be invalidated by known sibling pause.
	var delayed: Variant = controlled.new()
	delayed.configure_raid(ROOM, "raid_room_card")
	delayed.response = _response("raid_room_card")
	delayed.hold = true
	root.add_child(delayed)
	await _frames()
	generation = delayed._generation
	_check(delayed.waiting and delayed._payload.is_empty(), "controlled old Raid JSON waits before identity is rendered")
	card._propagate_known_fallback({"placements": [{"code": "raid_room_card", "fallback": true}]})
	delayed.release_response.emit()
	await _frames()
	_check(delayed._generation > generation and delayed._payload.is_empty() and not delayed._busy and delayed.requests.size() == 1, "known Raid pause fences delayed JSON without retry loop")
	delayed.queue_free()
	app.set_user(old_user)
	heroes._heroes = old_heroes
	sponsor_script._asset_cache.clear()
	sponsor_script._cache_order.clear()
	scene.queue_free()
	sponsor.queue_free()
	await _frames()
	print("[MVP09RaidSponsorshipTest] checks=%d failures=%d controlled_pre_raid_ui=true fresh_raid=false" % [checks, failures])
	quit(1 if failures else 0)
