extends Node
const Delivery = preload("res://scripts/combat_replay/PhysicalBoardDelivery.gd")
class FakeDelivery extends Delivery:
	var metadata: Dictionary
	var asset_bytes: PackedByteArray
	var asset_map: Dictionary = {}
	var fail_metadata := false
	func _request(_path: String, authenticated: bool, _limit: int, callback: String, context: Dictionary) -> void:
		var response := {}
		if authenticated:
			if not fail_metadata:
				response = {"bytes": JSON.stringify(metadata).to_utf8_buffer(), "content_type": "application/json"}
		else:
			response = {"bytes": asset_map.get(_path, asset_bytes), "content_type": "image/png"}
		call_deferred(callback, response, context)
var failures := 0
var checks := 0
func check(ok: bool, message: String) -> void:
	checks += 1
	if not ok:
		failures += 1
		push_error(message)
func _ready() -> void:
	call_deferred("run")
func refresh_complete(service: Node) -> void:
	service.refresh()
	for index in range(200):
		await get_tree().process_frame
		if not service.get("_busy"):
			return
	check(false, "callback refresh completes within bounded test frames")
func run() -> void:
	var arena: Node = load("res://scenes/combat/arenas/signal_ring_v1.tscn").instantiate()
	get_tree().root.add_child(arena)
	var service := Delivery.new()
	get_tree().root.add_child(service)
	for limit in [65536, 262144]:
		var transport := service._transport(limit)
		check(not transport.use_threads, "board timeout cannot join an HTTP worker on playback")
		check(transport.timeout == 4.0 and transport.body_size_limit == limit and transport.max_redirects == 0, "bounded no-redirect transport still enforced")
		transport.free()
	service.configure(arena, "signal_ring_v1", {"context": "match", "room_id": 12})
	var slots: Dictionary = service.get("_slots")
	check(slots.size() == 2, "scene supplies both named physical slots")
	var a: Dictionary = slots["signal_north_west"]
	var b: Dictionary = slots["signal_north_east"]
	check(a.material != b.material, "materials are per-slot")
	var neutral: Texture2D = a.texture
	var img := Image.create(8, 2, false, Image.FORMAT_RGBA8)
	img.fill(Color.CYAN)
	var bytes := img.save_png_to_buffer()
	var hash := HashingContext.new()
	hash.start(HashingContext.HASH_SHA256)
	hash.update(bytes)
	var digest := hash.finish().hex_encode()
	var creative := {"asset_url":"/sponsorship/assets/" + digest + ".png", "sha256":digest, "width":8, "height":2, "media_type":"image/png"}
	var body := {"schema_version":1, "catalog_version":1, "billable":false, "arena_id":"signal_ring_v1", "arena_revision":1, "context_key":"match:12", "validity_seconds":60, "boards":[{"slot_id":"signal_north_west", "fallback":false, "creative":creative, "disclosure":"Advertisement · Example"}, {"slot_id":"signal_north_east", "fallback":true}]}
	check(service._valid_response(body), "valid complete response accepted")
	var bad: Dictionary = body.duplicate(true)
	bad.boards[0].creative.asset_url = "https://invalid.example/asset.png"
	check(not service._valid_response(bad), "external URL rejected")
	bad = body.duplicate(true)
	bad.boards[1].slot_id = "signal_north_west"
	check(not service._valid_response(bad), "duplicate slot rejected")
	bad = body.duplicate(true)
	bad.arena_revision = 2
	check(not service._valid_response(bad), "arena revision rejected")
	bad = body.duplicate(true)
	bad.validity_seconds = 61
	check(not service._valid_response(bad), "overlong freshness rejected")
	var job = Delivery.DecodeJob.new()
	job.bytes = bytes
	job.creative = creative
	job.run()
	check(job.image != null and job.image.get_width() == 8, "checked PNG decodes")
	job = Delivery.DecodeJob.new()
	job.bytes = bytes.duplicate()
	job.bytes[30] = job.bytes[30] ^ 1
	job.creative = creative
	job.run()
	check(job.image == null, "corrupt digest rejected")
	a.material.albedo_texture = ImageTexture.create_from_image(img)
	a.digest = digest
	service._set_disclosure("signal_north_west", body.boards[0])
	check(a.board.get_node("SponsorDisclosure").visible, "active creative has visible disclosure")
	service._expired()
	check(a.material.albedo_texture == neutral and not a.board.get_node("SponsorDisclosure").visible, "expiry restores same-slot neutral")
	service.queue_free()
	arena.queue_free()
	await get_tree().process_frame
	AppState.store_tokens("synthetic-token", "", true)
	var second: Node = load("res://scenes/combat/arenas/signal_ring_v1.tscn").instantiate()
	get_tree().root.add_child(second)
	var fake := FakeDelivery.new()
	fake.metadata = body.duplicate(true)
	fake.metadata.boards[1] = {"slot_id":"signal_north_east", "fallback":false, "creative":creative, "disclosure":"Advertisement · Example"}
	fake.asset_bytes = bytes
	get_tree().root.add_child(fake)
	fake.configure(second, "signal_ring_v1", {"context":"match", "room_id":12})
	for i in range(100):
		await get_tree().create_timer(0.02).timeout
		if fake.diagnostics.metadata_requests > 0 and not fake._busy:
			break
	var loaded_slots: Dictionary = fake._slots
	check(loaded_slots.signal_north_west.digest == digest and loaded_slots.signal_north_east.digest == digest, "one response applies distinct slots")
	check(fake.diagnostics.metadata_requests == 1 and fake.diagnostics.asset_requests == 1, "one metadata request and deduplicated asset download")
	var first_texture: Texture2D = loaded_slots.signal_north_west.material.albedo_texture
	await refresh_complete(fake)
	check(loaded_slots.signal_north_west.material.albedo_texture == first_texture and fake.diagnostics.asset_requests == 1, "unchanged refresh retains texture")
	fake.fail_metadata = true
	await refresh_complete(fake)
	check(loaded_slots.signal_north_west.material.albedo_texture == first_texture, "temporary metadata failure retains only the still-authorized texture")
	fake.fail_metadata = false
	var red_image := Image.create(8, 2, false, Image.FORMAT_RGBA8)
	red_image.fill(Color.RED)
	var red_bytes := red_image.save_png_to_buffer()
	var red_hash := HashingContext.new()
	red_hash.start(HashingContext.HASH_SHA256)
	red_hash.update(red_bytes)
	var red_digest := red_hash.finish().hex_encode()
	var red_creative := creative.duplicate(true)
	red_creative.sha256 = red_digest
	red_creative.asset_url = "/sponsorship/assets/" + red_digest + ".png"
	fake.asset_map[red_creative.asset_url] = red_bytes
	fake.metadata.boards[0].rotation = {"rule":"battle_clock_v1", "interval_ms":15000, "creatives":[creative,red_creative]}
	await refresh_complete(fake)
	check(fake.diagnostics.asset_requests == 2, "rotation prefetches each digest once")
	fake.set_battle_time(14999.0)
	check(loaded_slots.signal_north_west.digest == digest, "first interval selects first frozen image")
	fake.set_battle_time(15000.0)
	check(loaded_slots.signal_north_west.digest == red_digest, "exact battle-time boundary selects second image")
	var requests := int(fake.diagnostics.metadata_requests)
	await get_tree().create_timer(0.1).timeout
	check(loaded_slots.signal_north_west.digest == red_digest, "wall clock during pause cannot rotate")
	fake.set_battle_time(30000.0)
	check(loaded_slots.signal_north_west.digest == digest, "rotation loops by battle time")
	fake.set_battle_time(15000.0)
	check(loaded_slots.signal_north_west.digest == red_digest and fake.diagnostics.asset_requests == 2 and fake.diagnostics.metadata_requests == requests, "seek reuses cache without HTTP or new authority")
	fake.metadata.boards[0].rotation.creatives[1] = null
	await refresh_complete(fake)
	check(loaded_slots.signal_north_west.digest.is_empty(), "failed rotation member gives neutral at its original index")
	fake.set_battle_time(0.0)
	check(loaded_slots.signal_north_west.digest == digest, "failed member does not shift first interval")
	fake.metadata.boards[0] = {"slot_id":"signal_north_west", "fallback":true}
	await refresh_complete(fake)
	check(loaded_slots.signal_north_west.material.albedo_texture == loaded_slots.signal_north_west.texture, "withdrawal falls back in the same slot")
	AppState.clear_tokens()
	check(loaded_slots.signal_north_east.material.albedo_texture == loaded_slots.signal_north_east.texture, "logout immediately restores neutral")
	fake.queue_free()
	second.queue_free()
	await get_tree().process_frame
	var replay: Node = load("res://scenes/debug/CombatReplayScene.tscn").instantiate()
	get_tree().root.add_child(replay)
	var definition: Dictionary = preload("res://scripts/combat_replay/CombatArenaRegistry.gd").new().load_local_arena_definition("signal_ring_v1").definition
	var manifest := {"arena_id":"signal_ring_v1", "arena_version":1, "arena_checksum":definition.checksum, "mode":"one_v_one"}
	check(replay._select_arena_for_manifest(manifest), "normal replay installs canonical arena")
	replay._configure_replay_sponsorship({"data_source":"backend.replay_endpoints", "room_id":12}, {"ok":true, "manifest":manifest})
	check(is_instance_valid(replay._physical_boards) and replay._physical_boards._slots.size() == 2, "normal replay installs physical delivery for both slots")
	check(replay._arena_sponsor_mesh == null, "canonical replay has no legacy shared perimeter plane")
	var old_slot: Dictionary = replay._physical_boards._slots.signal_north_west
	var baseline: Texture2D = old_slot.texture
	old_slot.material.albedo_texture = ImageTexture.create_from_image(img)
	old_slot.digest = digest
	replay._configure_replay_sponsorship({"data_source":"backend.replay_endpoints", "room_id":13}, {"ok":true, "manifest":manifest})
	check(replay._physical_boards._slots.signal_north_west.texture == baseline, "new encounter never adopts a prior creative as neutral")
	replay.queue_free()
	await get_tree().process_frame
	print("PHYSICAL_BOARDS_TEST failures=%d checks=%d" % [failures, checks])
	get_tree().quit(1 if failures else 0)
