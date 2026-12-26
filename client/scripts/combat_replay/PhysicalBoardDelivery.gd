extends Node
## Presentation-only, per-encounter board fetch. All eligibility is short-lived;
## cached texture bytes are never themselves an authorization to display.
const LocaleText := preload("res://scripts/arena/ArenaText.gd")
const PresentationHttpRequest := preload("res://scripts/ui/experience/PresentationHttpRequest.gd")
const MAX_BYTES := 262144
const SLOT_IDS := {
	"signal_ring_v1": ["signal_north_west", "signal_north_east"],
	"relay_station_v1": ["relay_north_west", "relay_north_east", "relay_south_west", "relay_south_east"],
	"vault_warden_lair_v1": ["vault_service_north", "vault_service_south"],
}

class DecodeJob extends RefCounted:
	var bytes: PackedByteArray
	var creative: Dictionary
	var image: Image
	func run() -> void:
		if bytes.size() < 33 or bytes.size() > 262144:
			return
		var hashing := HashingContext.new()
		hashing.start(HashingContext.HASH_SHA256)
		hashing.update(bytes)
		if hashing.finish().hex_encode() != str(creative.sha256):
			return
		if bytes.slice(0, 8) != PackedByteArray([137,80,78,71,13,10,26,10]) or bytes.slice(12,16).get_string_from_ascii() != "IHDR":
			return
		var w := (int(bytes[16]) << 24) | (int(bytes[17]) << 16) | (int(bytes[18]) << 8) | int(bytes[19])
		var h := (int(bytes[20]) << 24) | (int(bytes[21]) << 16) | (int(bytes[22]) << 8) | int(bytes[23])
		if w != int(creative.width) or h != int(creative.height):
			return
		var offset := 8
		var ended := false
		while offset + 12 <= bytes.size():
			var n := (int(bytes[offset]) << 24) | (int(bytes[offset+1]) << 16) | (int(bytes[offset+2]) << 8) | int(bytes[offset+3])
			if n < 0 or n > bytes.size() - offset - 12:
				return
			var kind := bytes.slice(offset+4, offset+8).get_string_from_ascii()
			if kind in ["acTL", "fcTL", "fdAT"]:
				return
			offset += n + 12
			if kind == "IEND":
				ended = true
				break
		if not ended or offset != bytes.size():
			return
		var decoded := Image.new()
		if decoded.load_png_from_buffer(bytes) == OK and decoded.get_width() == w and decoded.get_height() == h:
			image = decoded

class DecodeTask extends Node:
	## Root-owned work outlives a removed arena without retaining that arena.
	## ClientShutdown includes this group in its bounded request/work drain.
	var job: DecodeJob
	var task := -1
	var recipient: WeakRef
	var context: Dictionary
	func start(owner: Node, work: DecodeJob, values: Dictionary) -> void:
		job = work
		recipient = weakref(owner)
		context = values
		add_to_group("presentation_decode_jobs")
		task = WorkerThreadPool.add_task(job.run)
	func _process(_delta: float) -> void:
		if task < 0 or not WorkerThreadPool.is_task_completed(task):
			return
		WorkerThreadPool.wait_for_task_completion(task)
		task = -1
		remove_from_group("presentation_decode_jobs")
		var owner: Node = recipient.get_ref()
		if is_instance_valid(owner) and owner.is_inside_tree() and not owner.is_queued_for_deletion():
			owner.call("_creative_decoded", job, context)
		queue_free()
	func _exit_tree() -> void:
		# Normal navigation leaves this root-owned collector running. Normal
		# client shutdown drains the group first. Forced engine termination must
		# still release its WorkerThreadPool task before destroying the work.
		if task >= 0:
			WorkerThreadPool.wait_for_task_completion(task)
			task = -1

var _arena: Node
var _arena_id := ""
var _context := ""
var _room := ""
var _generation := 0
var _busy := false
var _retry := false
var _request_generation := -1
var _request_signature := ""
var _slots: Dictionary = {}
var _cache: Dictionary = {}
var _cache_order: Array[String] = []
var _metadata: Dictionary = {}
var _pending_creatives: Array[Dictionary] = []
var _battle_time_ms := 0.0
var _refresh_timer: Timer
var _expiry_timer: Timer
var diagnostics := {"metadata_requests": 0, "asset_requests": 0, "fallbacks": 0}

func configure(arena: Node, arena_id: String, reference: Dictionary) -> void:
	_generation += 1
	_neutral_all()
	_metadata.clear()
	_battle_time_ms = 0.0
	_arena = arena
	_arena_id = arena_id
	_context = str(reference.get("context", ""))
	_room = str(reference.get("room_id", "")) if _context == "match" else str(reference.get("raid_room_id", ""))
	_slots.clear()
	if not is_instance_valid(arena) or not SLOT_IDS.has(arena_id):
		return
	var root := arena.get_node_or_null("Visuals/SponsorBoards")
	if root == null:
		return
	for id: String in SLOT_IDS[arena_id]:
		var board := root.get_node_or_null(id) as MeshInstance3D
		if board == null or not board.material_override is StandardMaterial3D:
			_slots.clear()
			return
		# PackedScene subresources may be shared by separate arena instances.
		var material := board.material_override.duplicate() as StandardMaterial3D
		board.material_override = material
		_slots[id] = {"board": board, "material": material, "texture": material.albedo_texture, "color": material.albedo_color, "digest": "", "width": 0, "height": 0}
	refresh.call_deferred()

func _ready() -> void:
	_refresh_timer = Timer.new()
	_refresh_timer.one_shot = true
	_refresh_timer.timeout.connect(refresh)
	add_child(_refresh_timer)
	_expiry_timer = Timer.new()
	_expiry_timer.one_shot = true
	_expiry_timer.timeout.connect(_expired)
	add_child(_expiry_timer)
	AppState.session_changed.connect(_session_changed)
	ServerConfig.connection_changed.connect(_connection_changed)
	ClientSettings.settings_changed.connect(_settings_changed)

func clear() -> void:
	_generation += 1
	_metadata.clear()
	_refresh_timer.stop()
	_expiry_timer.stop()
	_neutral_all()

func _exit_tree() -> void:
	_generation += 1
	_busy = false
	_retry = false
	_pending_creatives.clear()

func _signature() -> String:
	return JSON.stringify([ServerConfig.base_url(), AppState.user_id(), _context, _room, _arena_id, LocaleText.current_locale()])

func _current(generation: int, signature: String) -> bool:
	return is_inside_tree() and generation == _generation and signature == _signature() and not ClientSettings.neutral_billboards_enabled()

func _session_changed(_id: int) -> void:
	_connection_changed()

func _connection_changed() -> void:
	_generation += 1
	_metadata.clear()
	_neutral_all()
	_cache.clear()
	_cache_order.clear()
	refresh.call_deferred()

func _settings_changed(_values: Dictionary) -> void:
	_generation += 1
	_metadata.clear()
	_neutral_all()
	if not ClientSettings.neutral_billboards_enabled():
		refresh.call_deferred()

func _expired() -> void:
	_generation += 1
	_metadata.clear()
	_neutral_all()
	refresh.call_deferred()

func _neutral_all() -> void:
	for id: String in _slots:
		_neutral_slot(id)

func _neutral_slot(id: String) -> void:
	if not _slots.has(id):
		return
	var entry: Dictionary = _slots[id]
	if not is_instance_valid(entry.board):
		return
	var material: StandardMaterial3D = entry.material
	material.albedo_texture = entry.texture
	material.albedo_color = entry.color
	entry.digest = ""
	entry.width = 0
	entry.height = 0
	entry.board.set_meta("advertising_disclosure", "")
	var label: Node = entry.board.get_node_or_null("SponsorDisclosure")
	if label != null:
		label.visible = false
	diagnostics.fallbacks += 1

func _creative_valid(c: Dictionary) -> bool:
	var digest := str(c.get("sha256", ""))
	if digest.length() != 64:
		return false
	for ch: String in digest:
		if ch not in "0123456789abcdef":
			return false
	var w := int(c.get("width", 0))
	var h := int(c.get("height", 0))
	return str(c.get("media_type", "")) == "image/png" and str(c.get("asset_url", "")) == "/sponsorship/assets/" + digest + ".png" and w > 0 and h > 0 and w <= 1024 and h <= 256 and w == h * 4

func _valid_response(data: Dictionary) -> bool:
	if data.get("schema_version") != 1 or data.get("catalog_version") != 1 or data.get("billable") != false or data.get("arena_id") != _arena_id or data.get("arena_revision") != 1 or data.get("context_key") != _context + ":" + _room:
		return false
	if not data.get("validity_seconds") is int and not data.get("validity_seconds") is float:
		return false
	if float(data.validity_seconds) <= 0.0 or float(data.validity_seconds) > 60.0 or not data.get("boards") is Array or data.boards.size() != _slots.size():
		return false
	var seen := {}
	for value: Variant in data.boards:
		if not value is Dictionary or not value.get("fallback") is bool:
			return false
		var id := str(value.get("slot_id", ""))
		if not _slots.has(id) or seen.has(id):
			return false
		seen[id] = true
		if not value.fallback:
			if str(value.get("disclosure", "")).is_empty():
				return false
			if value.has("rotation"):
				var rotation: Variant = value.rotation
				if not rotation is Dictionary or rotation.get("rule") != "battle_clock_v1" or rotation.get("interval_ms") != 15000 or not rotation.get("creatives") is Array or rotation.creatives.is_empty() or rotation.creatives.size() > 4:
					return false
				for creative: Variant in rotation.creatives:
					if creative != null and (not creative is Dictionary or not _creative_valid(creative)):
						return false
			elif not value.get("creative") is Dictionary or not _creative_valid(value.creative):
				return false
	return true

func set_battle_time(time_ms: float) -> void:
	# Playback time alone selects the frozen member. Pause freezes rotation;
	# seek, late join and reconnect select the same member at the same time.
	if is_finite(time_ms):
		_battle_time_ms = maxf(0.0, time_ms)
		_apply_rotation()

func _playlist(value: Dictionary) -> Array:
	if value.get("rotation") is Dictionary:
		return value.rotation.creatives
	return [value.get("creative")]

func _apply_rotation() -> void:
	for id: String in _metadata:
		var value: Dictionary = _metadata[id]
		var playlist := _playlist(value)
		var index := int(floor(_battle_time_ms / 15000.0)) % playlist.size()
		var creative: Variant = playlist[index]
		if value.fallback or creative == null:
			if not str(_slots[id].digest).is_empty():
				_neutral_slot(id)
			continue
		var digest := str(creative.sha256)
		if _slots[id].digest == digest:
			_set_disclosure(id, value)
			continue
		var cached: Dictionary = _cache.get(digest, {})
		if int(cached.get("width", 0)) != int(creative.width) or int(cached.get("height", 0)) != int(creative.height):
			_neutral_slot(id)
			continue
		var entry: Dictionary = _slots[id]
		if not is_instance_valid(entry.board):
			continue
		entry.material.albedo_texture = cached.texture
		entry.material.albedo_color = Color.WHITE
		entry.digest = digest
		entry.width = int(creative.width)
		entry.height = int(creative.height)
		_set_disclosure(id, value)

func refresh() -> void:
	if not is_inside_tree() or ClientSettings.neutral_billboards_enabled() or _slots.is_empty() or AppState.access_token().is_empty():
		return
	if _context == "match":
		if not _room.is_valid_int() or int(_room) <= 0:
			return
	elif _context == "raid":
		if not preload("res://scripts/ui/experience/SponsorPlacement.gd").canonical_raid_uuid(_room):
			return
	else:
		return
	if not NetworkManager.polling_allowed():
		# This read has its own transport: never send it with a doubtful login.
		_refresh_timer.start(5.0)
		return
	if _busy:
		_retry = true
		return
	_busy = true
	_retry = false
	var generation := _generation
	var signature := _signature()
	_request_generation = generation
	_request_signature = signature
	var param := "room_id" if _context == "match" else "raid_room_id"
	var url := "/sponsorship/boards?context=" + _context + "&" + param + "=" + _room + "&locale=" + LocaleText.current_locale().uri_encode()
	diagnostics.metadata_requests += 1
	var request_started := Time.get_ticks_msec()
	_request(url, true, 65536, "_metadata_received", {"generation": generation, "signature": signature, "request_started": request_started})

func _metadata_received(response: Dictionary, context: Dictionary) -> void:
	var generation: int = context.generation
	var signature: String = context.signature
	if not _current(generation, signature):
		_finish_refresh(generation, signature)
		return
	if str(response.get("content_type", "")) != "application/json":
		# A timeout or non-200 response is an expected optional-service failure,
		# not malformed JSON worth emitting an engine error every retry.
		_refresh_timer.start(5.0)
		_finish_refresh(generation, signature)
		return
	var data: Variant = JSON.parse_string((response.get("bytes", PackedByteArray()) as PackedByteArray).get_string_from_utf8())
	if not data is Dictionary or not _valid_response(data):
		# Keep a still-authorized texture until its independent expiration timer.
		_refresh_timer.start(5.0)
		_finish_refresh(generation, signature)
		return
	# Count network time against authorization freshness, never extend it.
	var validity := float(data.validity_seconds) - float(Time.get_ticks_msec() - int(context.request_started)) / 1000.0
	if validity <= 0.0:
		_neutral_all()
		_refresh_timer.start(5.0)
		_finish_refresh(generation, signature)
		return
	_expiry_timer.start(validity)
	_refresh_timer.start(maxf(0.5, validity - minf(5.0, validity / 2.0)))
	_metadata.clear()
	for value: Dictionary in data.boards:
		var id: String = value.slot_id
		_metadata[id] = value
		if value.fallback:
			_neutral_slot(id)
			continue
	_apply_rotation()
	_pending_creatives.clear()
	for value: Dictionary in data.boards:
		if value.fallback:
			continue
		for creative: Variant in _playlist(value):
			if creative != null:
				_pending_creatives.append(creative)
	_load_next_creative(generation, signature)

func _load_next_creative(generation: int, signature: String) -> void:
	if not _current(generation, signature):
		_finish_refresh(generation, signature)
		return
	while not _pending_creatives.is_empty():
		var creative: Dictionary = _pending_creatives.pop_front()
		var digest := str(creative.sha256)
		var cached: Dictionary = _cache.get(digest, {})
		var texture: Texture2D = cached.get("texture") if int(cached.get("width", 0)) == int(creative.width) and int(cached.get("height", 0)) == int(creative.height) else null
		if texture == null:
			diagnostics.asset_requests += 1
			_request(str(creative.asset_url), false, MAX_BYTES, "_creative_asset_received", {"generation": generation, "signature": signature, "creative": creative})
			return
		_apply_rotation()
	_apply_rotation()
	_finish_refresh(generation, signature)

func _creative_asset_received(asset: Dictionary, context: Dictionary) -> void:
	var generation: int = context.generation
	var signature: String = context.signature
	if not _current(generation, signature):
		_finish_refresh(generation, signature)
		return
	if str(asset.get("content_type", "")) != "image/png":
		_load_next_creative(generation, signature)
		return
	var job := DecodeJob.new()
	job.bytes = asset.get("bytes", PackedByteArray())
	job.creative = context.creative
	var collector := DecodeTask.new()
	get_tree().root.add_child(collector)
	collector.start(self, job, context)

func _creative_decoded(job: DecodeJob, context: Dictionary) -> void:
	var generation: int = context.generation
	var signature: String = context.signature
	if not _current(generation, signature):
		_finish_refresh(generation, signature)
		return
	if job.image != null:
		var creative: Dictionary = context.creative
		var digest := str(creative.sha256)
		while _cache_order.size() >= 32:
			_cache.erase(_cache_order.pop_front())
		_cache[digest] = {"texture": ImageTexture.create_from_image(job.image), "width": int(creative.width), "height": int(creative.height)}
		_cache_order.append(digest)
		_apply_rotation()
	_load_next_creative(generation, signature)

func _finish_refresh(generation: int, signature: String) -> void:
	# A detached view may start a new flight after re-entry. A late response
	# from its old flight must not clear the new flight's busy/retry state.
	if generation != _request_generation or signature != _request_signature:
		return
	_busy = false
	if _retry and is_inside_tree():
		_retry = false
		refresh.call_deferred()

func _set_disclosure(id: String, value: Dictionary) -> void:
	var entry: Dictionary = _slots[id]
	if not is_instance_valid(entry.board):
		return
	var disclosure := str(value.get("disclosure", "")).left(200)
	entry.board.set_meta("advertising_disclosure", disclosure)
	var label := entry.board.get_node_or_null("SponsorDisclosure") as Label3D
	if label == null:
		label = Label3D.new()
		label.name = "SponsorDisclosure"
		label.font_size = 32
		label.pixel_size = 0.004
		label.no_depth_test = false
		label.billboard = BaseMaterial3D.BILLBOARD_ENABLED
		label.position = Vector3(0, -0.68, 0)
		entry.board.add_child(label)
	label.text = disclosure
	label.visible = true

func _transport(limit: int) -> HTTPRequest:
	var http := PresentationHttpRequest.new()
	http.timeout = 4.0
	# HTTPClient is polled asynchronously. On Windows cancelling a threaded
	# HTTPRequest on timeout can join a stalled worker on the playback thread.
	# Keep the independent expiry clock and the off-thread image decode.
	http.use_threads = false
	http.body_size_limit = limit
	http.max_redirects = 0
	return http

func _request(path: String, authenticated: bool, limit: int, callback: String, context: Dictionary) -> void:
	var http := _transport(limit) as PresentationHttpRequest
	# A dispatched optional read owns its bounded transport independently of
	# the view. Removing an arena must not join its network worker thread.
	get_tree().root.add_child(http)
	var headers := PackedStringArray(["Accept: application/json" if authenticated else "Accept: image/png"])
	if authenticated:
		headers.append("Authorization: Bearer " + AppState.access_token())
	context["callback"] = callback
	http.send(self, "_request_received", context, ServerConfig.http_endpoint(path), headers)

func _request_received(response: Dictionary, context: Dictionary) -> void:
	var result := {}
	var content_type := ""
	if int(response.get("result", -1)) == HTTPRequest.RESULT_SUCCESS and int(response.get("status", 0)) == 200:
		for header: String in response.get("headers", PackedStringArray()):
			if header.to_lower().begins_with("content-type:"):
				content_type = header.split(":", true, 1)[1].strip_edges().split(";")[0].to_lower()
		result = {"bytes": response.get("bytes", PackedByteArray()), "content_type": content_type}
	call(str(context.callback), result, context)
