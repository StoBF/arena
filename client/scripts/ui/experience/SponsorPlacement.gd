extends VBoxContainer
## Contextual presentation only. Failure never participates in gameplay state.
## Only the server's approved first-party PNG/text creative can be rendered.

const LocaleText := preload("res://scripts/arena/ArenaText.gd")
const Identity := preload("res://scripts/generation/GenerationOperation.gd")
const PresentationHttp := preload("res://scripts/ui/experience/PresentationHttpRequest.gd")
const RAID_PLACEMENTS := ["raid_room_card", "raid_arena_wall", "raid_result_credit", "raid_replay_overlay"]
const MAX_ASSET_BYTES := 262144
const MAX_ASSET_EDGE := 1024
const MAX_ASSET_HEIGHT := 256
const MAX_CACHED_ASSETS := 4
## Immutable bytes may be shared; current campaign eligibility is never cached.
static var _asset_cache: Dictionary = {}
static var _cache_order: Array[String] = []

signal presentation_changed(texture: Texture2D, advertiser: String, disclosure: String)

var context_key := "hub"
var placement_code := "hub_banner"
var room_id := ""
var raid_room_id := ""
var raid_battle_uuid := ""
var raid_replay_view := false
var compact := false
var _generation := 0
var _busy := false
var _queued_refresh := false
var _active_generation := -1
var _active_signature := ""
var _payload: Dictionary = {}
var _nonce := ""
var _display_reported := false
var _title: Label
var _copy: Label
var _disclosure: Label
var _image: TextureRect
var _inspect: Button
var _panel: PanelContainer
var _refresh_timer: Timer
var _report_timer: Timer
var _pending_report: Dictionary = {}


func configure(new_context: String, code: String, match_room_id: String = "") -> void:
	if context_key == new_context and placement_code == code and room_id == match_room_id and raid_room_id.is_empty() and is_node_ready():
		return
	context_key = new_context
	placement_code = code
	room_id = match_room_id
	raid_room_id = ""
	raid_battle_uuid = ""
	raid_replay_view = false
	_generation += 1
	if is_node_ready():
		_show_fallback()
		refresh.call_deferred()


static func canonical_raid_uuid(value: Variant) -> bool:
	return value is String and value == value.to_lower() and Identity.valid_operation_id(value)


func configure_raid(canonical_room_id: String, code: String, expected_battle_uuid := "", replay_view := false) -> void:
	if context_key == "raid" and placement_code == code and room_id.is_empty() and raid_room_id == canonical_room_id and raid_battle_uuid == expected_battle_uuid and raid_replay_view == replay_view and is_node_ready():
		return
	context_key = "raid"
	placement_code = code
	room_id = ""
	raid_room_id = canonical_room_id
	raid_battle_uuid = expected_battle_uuid
	raid_replay_view = replay_view
	_generation += 1
	if is_node_ready():
		_show_fallback()
		refresh.call_deferred()


func _ready() -> void:
	name = "Sponsor_" + placement_code
	add_to_group("sponsor_placements")
	size_flags_horizontal = Control.SIZE_EXPAND_FILL
	add_theme_constant_override("separation", 3)
	_panel = PanelContainer.new()
	var style := StyleBoxFlat.new()
	style.bg_color = Color("111c24")
	style.border_color = Color("3c4b50")
	style.set_border_width_all(1)
	style.set_content_margin_all(6 if compact else 10)
	style.set_corner_radius_all(6)
	_panel.add_theme_stylebox_override("panel", style)
	add_child(_panel)
	var line := HBoxContainer.new()
	line.add_theme_constant_override("separation", 12)
	_panel.add_child(line)
	_image = TextureRect.new()
	_image.custom_minimum_size = Vector2(56, 28) if compact else Vector2(96, 52)
	_image.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	_image.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	_image.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_image.visible = false
	line.add_child(_image)
	var words := VBoxContainer.new()
	words.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	line.add_child(words)
	_title = Label.new()
	_title.add_theme_color_override("font_color", Color("d4bd83"))
	_title.add_theme_font_size_override("font_size", 12 if compact else 14)
	_title.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	words.add_child(_title)
	_copy = Label.new()
	_copy.add_theme_font_size_override("font_size", 11 if compact else 12)
	_copy.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	if compact:
		_copy.max_lines_visible = 1
		_copy.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	words.add_child(_copy)
	_disclosure = Label.new()
	_disclosure.add_theme_font_size_override("font_size", 10 if compact else 11)
	_disclosure.add_theme_color_override("font_color", Color("a8b7c0"))
	_disclosure.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	words.add_child(_disclosure)
	_inspect = Button.new()
	_inspect.name = "InspectSponsorBtn"
	_inspect.custom_minimum_size = Vector2(40, 36)
	_inspect.text = "ⓘ"
	_inspect.tooltip_text = _text("About this sponsor", "Про спонсора", "O sponsorze")
	_inspect.pressed.connect(_inspect_sponsor)
	line.add_child(_inspect)
	_refresh_timer = Timer.new()
	_refresh_timer.wait_time = 60.0
	_refresh_timer.timeout.connect(refresh)
	add_child(_refresh_timer)
	_refresh_timer.start()
	_report_timer = Timer.new()
	_report_timer.one_shot = true
	_report_timer.timeout.connect(_report_due)
	add_child(_report_timer)
	visibility_changed.connect(_visibility_changed)
	AppState.session_changed.connect(_session_changed)
	ServerConfig.connection_changed.connect(_connection_changed)
	_show_fallback()
	refresh.call_deferred()


func _text(en: String, uk: String, pl: String) -> String:
	match LocaleText.current_locale():
		"uk": return uk
		"pl": return pl
	return en


func _show_fallback() -> void:
	_pending_report.clear()
	if _report_timer != null:
		_report_timer.stop()
	_payload = {}
	_nonce = ""
	_display_reported = false
	if _title == null:
		return
	# An optional empty placement is not a player-facing error or an advert.
	_panel.hide()
	_title.text = "GRID // ARENA"
	_copy.text = _text("Strategy. Resolve. Legacy.", "Стратегія. Витримка. Спадщина.", "Strategia. Determinacja. Dziedzictwo.")
	_disclosure.text = ""
	_image.texture = null
	_image.visible = false
	_inspect.visible = false
	presentation_changed.emit(null, _title.text, _disclosure.text)


func _session_changed(_user_id: int) -> void:
	_connection_changed()


func _connection_changed() -> void:
	_generation += 1
	_show_fallback()
	refresh.call_deferred()


func _context_signature() -> String:
	return JSON.stringify([ServerConfig.base_url(), AppState.user_id(), context_key, placement_code, room_id, raid_room_id, raid_battle_uuid, raid_replay_view, LocaleText.current_locale()])


func _shared_context_signature() -> String:
	return JSON.stringify([ServerConfig.base_url(), AppState.user_id(), context_key, room_id, raid_room_id, LocaleText.current_locale()])


func _propagate_known_fallback(result: Dictionary) -> void:
	# One current server response also revalidates sibling surfaces in the same
	# account/origin/room. A late in-flight image cannot undo this known rejection.
	for sibling: Variant in get_tree().get_nodes_in_group("sponsor_placements"):
		if sibling == self or sibling._shared_context_signature() != _shared_context_signature():
			continue
		for candidate: Variant in result.get("placements", []):
			if candidate is Dictionary and str(candidate.get("code", "")) == sibling.placement_code and bool(candidate.get("fallback", true)):
				sibling._generation += 1
				sibling._show_fallback()


func _context_current(generation: int, signature: String) -> bool:
	return is_inside_tree() and generation == _generation and signature == _context_signature()


func _presentation_valid(result: Dictionary) -> bool:
	if not bool(result.get("ok", false)) or result.get("schema_version") != 1 or result.get("billable", true) != false:
		return false
	if not result.get("placements") is Array or result.placements.size() > 16 or str(result.get("measurement", "")) != "untrusted_nonbillable":
		return false
	if context_key == "match" and str(result.get("context_key", "")) != "match:" + room_id:
		return false
	if context_key == "raid":
		var reference: Variant = result.get("raid_reference")
		if not result.get("raid_assignment_after_combat") is bool:
			return false
		if not canonical_raid_uuid(raid_room_id) or str(result.get("context_key", "")) != "raid:" + raid_room_id or not reference is Dictionary or reference.get("raid_room_id") != raid_room_id:
			return false
		if reference.get("battle_uuid") != result.get("raid_battle_uuid"):
			return false
		if not raid_battle_uuid.is_empty() and (not canonical_raid_uuid(raid_battle_uuid) or result.get("raid_battle_uuid") != raid_battle_uuid):
			return false
	var nonce := str(result.get("presentation_nonce", ""))
	return not nonce.is_empty() and nonce.length() <= 128


func _presentation_body() -> Dictionary:
	var body := {"context": context_key, "locale": LocaleText.current_locale()}
	if context_key == "raid":
		if not room_id.is_empty() or not canonical_raid_uuid(raid_room_id) or placement_code not in RAID_PLACEMENTS or (not raid_battle_uuid.is_empty() and not canonical_raid_uuid(raid_battle_uuid)):
			return {}
		body["raid_room_id"] = raid_room_id
	elif context_key == "match":
		if not raid_room_id.is_empty() or not room_id.is_valid_int() or int(room_id) <= 0:
			return {}
		body["room_id"] = int(room_id)
	return body


func refresh() -> void:
	if not is_inside_tree() or not is_visible_in_tree():
		return
	if _busy:
		_queued_refresh = true
		return
	_busy = true
	_queued_refresh = false
	var generation := _generation
	var signature := _context_signature()
	var body := _presentation_body()
	if body.is_empty():
		_busy = false
		_show_fallback()
		return
	_active_generation = generation
	_active_signature = signature
	_json_request("/sponsorship/presentations",body,"_presentation_received",{"generation":generation,"signature":signature})


func _presentation_received(result: Dictionary, context: Dictionary) -> void:
	var generation := int(context.generation)
	var signature := str(context.signature)
	if not _owns_refresh(generation,signature):
		return
	if not _context_current(generation, signature):
		_busy = false
		# A known fallback may fence a sibling's pending JSON. Do not turn
		# fallback responses into an endless sibling invalidation/retry loop.
		if _queued_refresh or signature != _context_signature():
			refresh.call_deferred()
		return
	_show_fallback()
	if _presentation_valid(result):
		_propagate_known_fallback(result)
		for candidate: Variant in result.get("placements", []):
			if candidate is Dictionary and str(candidate.get("code", "")) == placement_code and not bool(candidate.get("fallback", true)) and candidate.get("creative") is Dictionary:
				_payload = candidate.duplicate(true)
				_panel.show()
				_nonce = str(result.get("presentation_nonce", ""))
				_display_reported = false
				_title.text = str(candidate.get("sponsor_name", "ARENA")).left(120)
				var creative: Dictionary = candidate.get("creative", {})
				if not str(creative.get("format", "")) in ["image", "text"]:
					_show_fallback()
					break
				var copy_value: Variant = creative.get("text")
				_copy.text = str(copy_value if copy_value != null else creative.get("alt_text", "")).left(300)
				var label := _text("Sponsored", "Реклама", "Reklama")
				if context_key == "raid" and raid_replay_view and result.get("raid_assignment_after_combat", false):
					label = _text("Advertising during Raid replay", "Реклама під час повтору рейду", "Reklama podczas powtórki rajdu")
				elif context_key == "raid" and placement_code == "raid_result_credit" and result.get("raid_assignment_after_combat", false):
					label = _text("Advertising with saved Raid result", "Реклама зі збереженим результатом рейду", "Reklama przy zapisanym wyniku rajdu")
				if bool(candidate.get("demo", false)):
					label += " · " + _text("Fictional demo campaign", "Вигадана демонстраційна кампанія", "Fikcyjna kampania demonstracyjna")
				_disclosure.text = label
				_inspect.visible = true
				if str(creative.get("format", "")) == "image":
					_load_image(creative,generation,signature)
					return
				break
	_finish_refresh(generation,signature)


func _owns_refresh(generation: int, signature: String) -> bool:
	return _busy and generation == _active_generation and signature == _active_signature


func _finish_refresh(generation: int, signature: String) -> void:
	if not _owns_refresh(generation,signature):
		return
	_busy = false
	if _queued_refresh:
		refresh.call_deferred()
	else:
		_report_visible.call_deferred(generation)


func _visibility_changed() -> void:
	if is_visible_in_tree():
		# Re-entering a view revalidates; cached bytes are not an eligibility grant.
		_generation += 1
		_show_fallback()
		refresh.call_deferred()


func _json_request(path: String, body: Dictionary, receiver_method: String, context: Dictionary = {}) -> void:
	var http := PresentationHttp.new()
	http.timeout = 4.0
	http.use_threads = false
	http.body_size_limit = MAX_ASSET_BYTES
	http.max_redirects = 0
	get_tree().root.add_child(http)
	var headers := PackedStringArray(["Accept: application/json", "Content-Type: application/json"])
	if AppState.access_token() != "":
		headers.append("Authorization: Bearer " + AppState.access_token())
	http.send(self,receiver_method,context,ServerConfig.http_endpoint(path),headers,
		HTTPClient.METHOD_POST,JSON.stringify(body),true)


func _asset_identity_valid(creative: Dictionary) -> bool:
	var url := str(creative.get("asset_url", ""))
	var digest := str(creative.get("sha256", ""))
	if digest.length() != 64:
		return false
	for character: String in digest:
		if not character in "0123456789abcdef":
			return false
	# Exact content-addressed route; no remote URLs, redirects or path parameters.
	if url != "/sponsorship/assets/" + digest + ".png":
		return false
	var width := int(creative.get("width", 0))
	var height := int(creative.get("height", 0))
	return width > 0 and height > 0 and width <= MAX_ASSET_EDGE and height <= MAX_ASSET_HEIGHT and width == height * 4


func _load_image(creative: Dictionary, generation: int, signature: String = "") -> void:
	if signature.is_empty():
		signature = _context_signature()
	if not _asset_identity_valid(creative) or not _context_current(generation, signature):
		_image_finished(false,generation,signature)
		return
	var cache_key := ServerConfig.base_url() + ":" + str(creative.sha256)
	if _asset_cache.has(cache_key):
		var entry: Dictionary = _asset_cache[cache_key]
		if int(entry.width) != int(creative.width) or int(entry.height) != int(creative.height):
			_image_finished(false,generation,signature)
			return
		_apply_image(entry.texture, creative)
		_image_finished(true,generation,signature)
		return
	var http := PresentationHttp.new()
	http.timeout = 4.0
	http.use_threads = false
	http.body_size_limit = MAX_ASSET_BYTES
	http.max_redirects = 0
	get_tree().root.add_child(http)
	http.send(self,"_image_received",{"creative":creative,"generation":generation,"signature":signature,"cache_key":cache_key},
		ServerConfig.http_endpoint(str(creative.asset_url)),PackedStringArray(["Accept: image/png"]))


func _image_received(response: Dictionary, context: Dictionary) -> void:
	var generation := int(context.generation)
	var signature := str(context.signature)
	var creative: Dictionary = context.creative
	if not _context_current(generation, signature) or int(response.get("result",-1)) != HTTPRequest.RESULT_SUCCESS or int(response.get("status",0)) != 200:
		_image_finished(false,generation,signature)
		return
	var png_content_type := false
	for header: String in response.headers:
		if header.to_lower().begins_with("content-type:"):
			png_content_type = header.split(":", true, 1)[1].strip_edges().split(";")[0].to_lower() == "image/png"
	if not png_content_type:
		_image_finished(false,generation,signature)
		return
	var bytes: PackedByteArray = response.bytes
	var texture := _decode_image(bytes, creative)
	if texture == null or not _context_current(generation, signature):
		_image_finished(false,generation,signature)
		return
	_cache_asset(str(context.cache_key), texture, creative)
	_apply_image(texture, creative)
	_image_finished(true,generation,signature)


func _image_finished(ok: bool, generation: int, signature: String) -> void:
	if not _owns_refresh(generation,signature):
		return
	if not ok and _context_current(generation,signature):
		_show_fallback()
	_finish_refresh(generation,signature)


func _cache_asset(cache_key: String, texture: Texture2D, creative: Dictionary) -> void:
	if _asset_cache.has(cache_key):
		return
	while _cache_order.size() >= MAX_CACHED_ASSETS:
		_asset_cache.erase(_cache_order.pop_front())
	_cache_order.append(cache_key)
	_asset_cache[cache_key] = {"texture": texture, "width": int(creative.width), "height": int(creative.height)}


func _decode_image(bytes: PackedByteArray, creative: Dictionary) -> Texture2D:
	if not _asset_identity_valid(creative) or bytes.size() < 33 or bytes.size() > MAX_ASSET_BYTES:
		return null
	var hash := HashingContext.new()
	hash.start(HashingContext.HASH_SHA256)
	hash.update(bytes)
	if hash.finish().hex_encode() != str(creative.get("sha256", "")):
		return null
	# Check big-endian PNG IHDR before decoding to bound image allocation.
	if bytes.size() < 33 or bytes.slice(0, 8) != PackedByteArray([137, 80, 78, 71, 13, 10, 26, 10]) or bytes.slice(12, 16).get_string_from_utf8() != "IHDR":
		return null
	var png_width := (int(bytes[16]) << 24) | (int(bytes[17]) << 16) | (int(bytes[18]) << 8) | int(bytes[19])
	var png_height := (int(bytes[20]) << 24) | (int(bytes[21]) << 16) | (int(bytes[22]) << 8) | int(bytes[23])
	if png_width != int(creative.width) or png_height != int(creative.height):
		return null
	# Godot does the actual PNG decoding. Reject APNG and malformed chunk bounds
	# first; an asset endpoint must not turn an animated file into a static frame.
	var offset := 8
	while offset + 12 <= bytes.size():
		var length := (int(bytes[offset]) << 24) | (int(bytes[offset + 1]) << 16) | (int(bytes[offset + 2]) << 8) | int(bytes[offset + 3])
		if length < 0 or length > bytes.size() - offset - 12:
			return null
		var chunk := bytes.slice(offset + 4, offset + 8).get_string_from_ascii()
		if chunk in ["acTL", "fcTL", "fdAT"]:
			return null
		offset += length + 12
		if chunk == "IEND":
			break
	if offset != bytes.size():
		return null
	var image := Image.new()
	if image.load_png_from_buffer(bytes) != OK or image.get_width() != png_width or image.get_height() != png_height:
		return null
	return ImageTexture.create_from_image(image)


func _apply_image(texture: Texture2D, creative: Dictionary) -> void:
	_image.texture = texture
	_image.visible = true
	_image.tooltip_text = str(creative.get("alt_text", "")).left(300)
	presentation_changed.emit(texture, _title.text, _disclosure.text)


func _report_visible(generation: int) -> void:
	if _display_reported or _nonce.is_empty() or not _is_presented():
		return
	# Reports are untrusted/non-billable. Rendering/seek never creates rewards.
	_pending_report = {"generation":generation,"signature":_context_signature(),"nonce":_nonce}
	_report_timer.start(1.0)


func _report_due() -> void:
	var pending := _pending_report.duplicate()
	_pending_report.clear()
	if pending.is_empty():
		return
	var generation := int(pending.generation)
	var signature := str(pending.signature)
	var nonce := str(pending.nonce)
	if not _context_current(generation, signature) or _display_reported or not _is_presented() or nonce != _nonce or _nonce.is_empty():
		return
	_display_reported = true
	_json_request("/sponsorship/displays",{"presentation_nonce":_nonce,"placement_code":placement_code},"_display_received")


func _display_received(_response: Dictionary, _context: Dictionary) -> void:
	pass


func _exit_tree() -> void:
	_generation += 1
	_busy = false
	_queued_refresh = false
	_active_generation = -1
	_active_signature = ""
	_pending_report.clear()
	if _report_timer != null:
		_report_timer.stop()


func _is_presented() -> bool:
	if not is_visible_in_tree() or DisplayServer.get_name() == "headless" or not get_window().visible:
		return false
	if DisplayServer.window_get_mode() == DisplayServer.WINDOW_MODE_MINIMIZED:
		return false
	var bounds := get_global_rect()
	if bounds.get_area() <= 0:
		return false
	var shown := bounds.intersection(get_viewport_rect())
	var ancestor := get_parent()
	while ancestor != null:
		if ancestor is Control and ancestor.clip_contents:
			shown = shown.intersection(ancestor.get_global_rect())
		ancestor = ancestor.get_parent()
	return shown.get_area() >= bounds.get_area() * 0.5


func _inspect_sponsor() -> void:
	if _payload.is_empty():
		return
	var dialog := AcceptDialog.new()
	dialog.title = _text("About this sponsor", "Про спонсора", "O sponsorze")
	dialog.dialog_text = "%s\n%s\n%s\n\n%s\n%s" % [_title.text, str(_payload.get("advertiser_identity", _title.text)), _disclosure.text, _copy.text,
		_text("Context only. No personal profile is shared. Display statistics are untrusted and non-billable.", "Лише контекст. Особистий профіль не передається. Статистика показів неперевірена та не тарифікується.", "Wyłącznie kontekst. Profil osobisty nie jest udostępniany. Statystyki wyświetleń są nieweryfikowane i bez opłat.")]
	add_child(dialog)
	dialog.confirmed.connect(dialog.queue_free)
	dialog.canceled.connect(dialog.queue_free)
	var destination := str(_payload.get("destination_url", ""))
	if destination.begins_with("https://") and destination.length() <= 512:
		var visit := dialog.add_button(_text("Visit sponsor…", "Відвідати спонсора…", "Odwiedź sponsora…"), false, "visit")
		visit.pressed.connect(func() -> void: _confirm_external(destination))
	dialog.popup_centered(Vector2i(520, 280))


func _confirm_external(destination: String) -> void:
	var dialog := ConfirmationDialog.new()
	dialog.title = _text("Open external website?", "Відкрити зовнішній сайт?", "Otworzyć zewnętrzną stronę?")
	dialog.dialog_text = destination + "\n\n" + _text("Your browser will open this website.", "Цей сайт відкриється у вашому браузері.", "Ta strona otworzy się w przeglądarce.")
	add_child(dialog)
	dialog.confirmed.connect(func() -> void:
		OS.shell_open(destination)
		dialog.queue_free()
	)
	dialog.canceled.connect(dialog.queue_free)
	dialog.popup_centered(Vector2i(520, 180))
