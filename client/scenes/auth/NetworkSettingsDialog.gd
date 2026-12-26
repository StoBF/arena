extends Window
## Per-user connection settings, also usable in an exported client.

var _address: LineEdit
var _status: Label
var _details: Label
var _save: Button
var _check: Button
var _request: HTTPRequest
var _busy: bool = false


func _init() -> void:
	visible = false


func _ready() -> void:
	title = "Налаштування мережі ARENA"
	size = Vector2i(650, 390)
	min_size = Vector2i(540, 360)
	exclusive = true
	transient = true
	close_requested.connect(hide)
	theme = ThemeController.grid_theme
	var margin := MarginContainer.new()
	margin.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	for side: String in ["left", "right", "top", "bottom"]:
		margin.add_theme_constant_override("margin_" + side, 22)
	add_child(margin)
	var column := VBoxContainer.new()
	column.add_theme_constant_override("separation", 12)
	margin.add_child(column)
	var heading := Label.new()
	heading.text = "Адреса сервера"
	heading.add_theme_font_size_override("font_size", 20)
	column.add_child(heading)
	var help := Label.new()
	help.text = "Вставте HTTP-адресу з Server Control Center.\nНа іншому ноутбуці використовуйте LAN IP сервера."
	help.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	column.add_child(help)
	_address = LineEdit.new()
	_address.placeholder_text = "http://192.168.1.100:8081"
	_address.custom_minimum_size.y = 40
	column.add_child(_address)
	_details = Label.new()
	_details.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_details.add_theme_font_size_override("font_size", 12)
	column.add_child(_details)
	var row := HBoxContainer.new()
	column.add_child(row)
	_check = Button.new()
	_check.text = "Перевірити адресу"
	_check.pressed.connect(_check_entered_address)
	row.add_child(_check)
	_save = Button.new()
	_save.text = "Зберегти та підключитися"
	_save.pressed.connect(_save_address)
	row.add_child(_save)
	_status = Label.new()
	_status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_status.size_flags_vertical = Control.SIZE_EXPAND_FILL
	column.add_child(_status)
	var close_button := Button.new()
	close_button.text = "Закрити"
	close_button.pressed.connect(hide)
	column.add_child(close_button)
	_refresh()


func open_settings() -> void:
	_refresh()
	popup_centered()
	_address.grab_focus()


func _refresh() -> void:
	var config: Dictionary = ServerConfig.snapshot()
	_address.text = ServerConfig.base_url()
	_details.text = "HTTP: %s\nWebSocket: %s\nФайл: %s" % [ServerConfig.base_url(), ServerConfig.ws_base_url(), str(config.get("config_path", ""))]
	_status.text = str(config.get("override_error", ""))
	if config.get("demo_override", false):
		_status.text = "Демо використовує окремий профіль. Зміна адреси недоступна до звичайного запуску."
	_address.editable = not config.get("demo_override", false) and not _busy
	_save.disabled = config.get("demo_override", false) or _busy
	_check.disabled = _busy


func _save_address() -> void:
	var result: Dictionary = ServerConfig.save_connection_url(_address.text)
	if not result.get("ok", false):
		_status.text = str(result.get("error", "Помилка збереження."))
		return
	_refresh()
	_status.text = "Збережено: %s\n%s" % [str(result.get("config_path", "")), "Резервна копія: " + str(result.get("backup_path")) if result.get("backup_path", "") != "" else "Створено особистий профіль з’єднання."]
	_check_entered_address()


func _check_entered_address() -> void:
	if _busy:
		return
	var parsed: Dictionary = ServerConfig.parse_server_url(_address.text)
	if not parsed.get("ok", false):
		_status.text = str(parsed.get("error", "Некоректна адреса."))
		return
	var origin: String = "%s://%s:%d" % ["https" if parsed.use_https else "http", parsed.ip, parsed.http_port]
	_status.text = "Перевіряємо %s/server/status …" % origin
	_busy = true
	_save.disabled = true
	_check.disabled = true
	_address.editable = false
	# An idle dialog owns no operation for application shutdown to drain.
	# Hiding the dialog keeps an already dispatched probe alive until completion.
	_request = HTTPRequest.new()
	_request.timeout = 6.0
	_request.request_completed.connect(_health_completed)
	add_child(_request)
	# Public status check deliberately carries no account tokens to a new host.
	var error: Error = _request.request(origin + "/server/status", PackedStringArray(["Accept: application/json"]))
	if error != OK:
		_release_probe_request()
		_finish_check("Не вдалося розпочати перевірку: " + error_string(error))


func _health_completed(result: int, response_code: int, _headers: PackedStringArray, body: PackedByteArray) -> void:
	_release_probe_request()
	var payload: Variant = JSON.parse_string(body.get_string_from_utf8())
	if result == HTTPRequest.RESULT_SUCCESS and response_code == 200 and payload is Dictionary and payload.get("status") == "online" and payload.has("combat_v2"):
		_finish_check("API ARENA доступне з цього комп’ютера. Адреса збереження: %s\nДоступність з іншого ноутбука перевіряється на ньому." % ServerConfig.snapshot().user_config_path)
	else:
		_finish_check("З’єднання не підтверджено (HTTP %d, результат %d). Перевірте запуск сервера, LAN IP, порт і брандмауер. Налаштування можна зберегти навіть поки сервер вимкнений." % [response_code, result])


func _release_probe_request() -> void:
	var completed: HTTPRequest = _request
	_request = null
	if is_instance_valid(completed):
		completed.queue_free()


func _finish_check(message: String) -> void:
	_busy = false
	_refresh()
	_status.text = message
