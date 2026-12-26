extends SceneTree
## Focused fixtures execute the production placement/decoder and surface code.
## No server, campaign, match, reward or real account is created here.
var checks := 0
var failures := 0


func _initialize() -> void:
	_run.call_deferred()


func _check(value: bool, message: String) -> void:
	checks += 1
	if not value:
		failures += 1
		push_error(message)


func _creative(bytes: PackedByteArray, width: int = 512, height: int = 128) -> Dictionary:
	var hash := HashingContext.new()
	hash.start(HashingContext.HASH_SHA256)
	hash.update(bytes)
	var digest := hash.finish().hex_encode()
	return {"format": "image", "asset_url": "/sponsorship/assets/" + digest + ".png", "sha256": digest, "width": width, "height": height, "alt_text": "Fictional fixture"}


func _run() -> void:
	# Main-loop scripts are parsed before autoload registration. Load after startup.
	_check(load("res://scenes/arena/ArenaScene.gd") != null, "normal Arena controller compiles after real autoload startup")
	var script: Variant = load("res://scripts/ui/experience/SponsorPlacement.gd")
	var sponsor: Variant = script.new()
	sponsor.visible = false
	sponsor.configure("match", "arena_wall", "42")
	root.add_child(sponsor)
	var sibling: Variant = script.new()
	sibling.visible = false
	sibling.configure("match", "prematch_card", "42")
	root.add_child(sibling)
	await process_frame
	var image := Image.create(512, 128, false, Image.FORMAT_RGBA8)
	image.fill(Color("d3a94c"))
	var bytes := image.save_png_to_buffer()
	var creative := _creative(bytes)
	var texture: Texture2D = sponsor._decode_image(bytes, creative)
	_check(texture != null and texture.get_width() == 512 and texture.get_height() == 128, "actual Godot static PNG decode")
	for bad_url: String in ["https://external.example/x.png", "/sponsorship/assets/../x.png", str(creative.asset_url) + "?x=1", "/sponsorship/assets/" + "a".repeat(64) + ".png"]:
		var bad := creative.duplicate()
		bad.asset_url = bad_url
		_check(not sponsor._asset_identity_valid(bad), "exact first-party identity rejects " + bad_url)
	for dimensions: Vector2i in [Vector2i(1028, 257), Vector2i(1024, 1024), Vector2i(512, 256), Vector2i(0, 0)]:
		var bad := creative.duplicate()
		bad.width = dimensions.x
		bad.height = dimensions.y
		_check(not sponsor._asset_identity_valid(bad), "bounded 4:1 dimensions " + str(dimensions))
	var uppercase := creative.duplicate()
	uppercase.sha256 = str(uppercase.sha256).to_upper()
	uppercase.asset_url = "/sponsorship/assets/" + uppercase.sha256 + ".png"
	_check(not sponsor._asset_identity_valid(uppercase), "lowercase sha identity only")
	var mismatched := creative.duplicate()
	mismatched.width = 1024
	mismatched.height = 256
	_check(sponsor._decode_image(bytes, mismatched) == null, "actual IHDR dimensions must match metadata before decode")
	var changed := bytes.duplicate()
	changed[changed.size() - 1] ^= 1
	_check(sponsor._decode_image(changed, creative) == null, "stored byte hash is verified")
	var truncated := bytes.slice(0, bytes.size() - 2)
	_check(sponsor._decode_image(truncated, _creative(truncated)) == null, "truncated PNG rejected by bounded chunk framing")
	var animated := bytes.slice(0, 33)
	animated.append_array(PackedByteArray([0, 0, 0, 8, 97, 99, 84, 76, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0]))
	animated.append_array(bytes.slice(33))
	_check(sponsor._decode_image(animated, _creative(animated)) == null, "APNG animation rejected before decode")
	var oversized := PackedByteArray()
	oversized.resize(262145)
	_check(sponsor._decode_image(oversized, _creative(oversized)) == null, "accepted file bound before decode")
	var non_png := PackedByteArray("<svg>fixture</svg>".to_utf8_buffer())
	_check(sponsor._decode_image(non_png, _creative(non_png)) == null, "non-PNG rejected")
	var signature: String = sponsor._context_signature()
	var generation: int = sponsor._generation
	var presentation := {"ok": true, "schema_version": 1, "billable": false, "context_key": "match:42", "placements": [], "measurement": "untrusted_nonbillable", "presentation_nonce": "fixture"}
	_check(sponsor._presentation_valid(presentation), "existing nonbillable presentation contract accepted")
	for field: String in ["context_key", "placements", "measurement", "presentation_nonce", "schema_version", "billable"]:
		var invalid := presentation.duplicate(true)
		invalid.erase(field)
		_check(not sponsor._presentation_valid(invalid), "invalid presentation falls back without " + field)
	_check(sponsor._context_current(generation, signature), "current account/origin/room accepted")
	sponsor.configure("match", "arena_wall", "43")
	_check(not sponsor._context_current(generation, signature), "late room response rejected")
	sponsor.configure("match", "arena_wall", "42")
	signature = sponsor._context_signature()
	generation = sponsor._generation
	var server_config: Variant = root.get_node("ServerConfig")
	var app_state: Variant = root.get_node("AppState")
	var previous_port: int = server_config._http_port
	server_config._http_port += 1
	_check(not sponsor._context_current(generation, signature), "late origin response rejected even before notification")
	server_config._http_port = previous_port
	var previous_user: Dictionary = app_state.user_data().duplicate(true)
	app_state.set_user({"id": 80808, "nickname": "MVP08 fixture"})
	_check(not sponsor._context_current(generation, signature), "account change invalidates old response")
	app_state.set_user(previous_user)
	sponsor._payload = {"campaign_id": 91}
	sponsor._nonce = "fixture-nonce"
	sponsor._apply_image(texture, creative)
	generation = sponsor._generation
	sibling._propagate_known_fallback({"placements": [{"code": "arena_wall", "fallback": true}]})
	_check(sponsor._payload.is_empty() and sponsor._nonce.is_empty() and sponsor._image.texture == null, "known pause clears sibling image/identity/ticket")
	_check(sponsor._generation > generation, "known pause fences in-flight image response")
	var delayed: Variant = load("res://tests/fixtures/Mvp08DelayedSponsor.gd").new()
	delayed.configure("match", "prematch_card", "42")
	root.add_child(delayed)
	await process_frame
	_check(delayed.waiting_json and delayed._payload.is_empty(), "old active JSON is pending before any image identity exists")
	generation = delayed._generation
	sponsor._propagate_known_fallback({"placements": [{"code": "prematch_card", "fallback": true}]})
	_check(delayed._generation > generation, "known pause also fences empty-payload pending JSON")
	delayed.release_response.emit()
	await process_frame
	await process_frame
	_check(delayed._payload.is_empty() and delayed._nonce.is_empty() and not delayed._busy, "late active JSON cannot restore known rejected banner")
	_check(delayed.requests == 1, "sibling fallback does not create a revalidation retry loop")
	delayed.queue_free()
	for index: int in range(6):
		sponsor._cache_asset("fixture:" + str(index), texture, creative)
	_check(script._asset_cache.size() == 4 and script._cache_order.size() == 4, "immutable texture cache bounded to four entries")
	_check(not script._asset_cache.has("fixture:0") and script._asset_cache.has("fixture:5"), "bounded cache evicts oldest bytes")
	# An eligible metadata response is still required before cached bytes may render.
	_check(sponsor._image.texture == null and sponsor._payload.is_empty(), "byte cache never restores rejected eligibility")
	_check(sponsor._refresh_timer.wait_time == 60.0, "documented bounded 60 second revalidation")
	_check(not sponsor._is_presented(), "headless fixtures never report a displayed impression")
	var replay: Variant = load("res://scenes/debug/CombatReplayScene.gd").new()
	var arena := Node3D.new()
	root.add_child(arena)
	var visuals := Node3D.new()
	visuals.name = "Visuals"
	arena.add_child(visuals)
	var boundaries := Node3D.new()
	boundaries.name = "Boundaries"
	visuals.add_child(boundaries)
	var north := Node3D.new()
	north.name = "North"
	north.position = Vector3(0, 0, -18)
	boundaries.add_child(north)
	replay._arena_3d = arena
	replay._match_sponsorship_enabled = true
	replay._build_arena_sponsor_surface()
	var surface: MeshInstance3D = replay._arena_sponsor_mesh
	_check(surface != null and surface.get_parent() == arena, "production arena_wall is a real in-world MeshInstance3D")
	_check(surface.mesh is PlaneMesh and surface.mesh.size == Vector2(12, 3), "world surface preserves 4:1 ratio")
	_check(surface.get_child_count() == 0 and north.position == Vector3(0, 0, -18), "surface adds no collision or authoritative boundary changes")
	replay._update_arena_sponsor_surface(texture, "Fictional sponsor", "Advertising")
	_check(surface.visible and replay._arena_sponsor_material.albedo_texture == texture, "world material uses the same verified texture")
	_check(surface.get_meta("advertising_disclosure") == "Advertising", "world surface carries accessible disclosure metadata")
	replay._build_arena_sponsor_surface()
	_check(replay._arena_sponsor_mesh == surface and arena.get_child_count() == 2, "view rebuild does not multiply surface nodes")
	replay._update_arena_sponsor_surface(null, "ARENA", "Neutral fallback")
	_check(not surface.visible and replay._arena_sponsor_material.albedo_texture == null, "known pause removes the in-world ad material")
	replay._match_sponsorship_enabled = false
	replay._build_arena_sponsor_surface()
	_check(not surface.visible, "unsupported and Raid context cannot show the surface")
	replay.free()
	arena.queue_free()
	script._asset_cache.clear()
	script._cache_order.clear()
	sponsor.queue_free()
	sibling.queue_free()
	await process_frame
	print("[MVP08SponsorClient] checks=%d failures=%d" % [checks, failures])
	quit(1 if failures else 0)
