extends Control

const _AuthText = preload("res://scenes/auth/AuthText.gd")
## Login — POST /auth/login
##
## Runtime contract snapshot (`Server/docs/runtime_contract_snapshot.md`, section
## "FastAPI routes (runtime)" → Auth) lists only:
##   | `POST` | `/auth/login` | `login` |
## That artifact does **not** define JSON field names; the canonical contract is email or nickname.
## This client sends a **flat** body with keys `login` and `password` (OpenAPI body for this route).
## The first field is the canonical **login identifier** string (email or nickname).

@onready var _login_field: LineEdit = %LoginField
@onready var _password_field: LineEdit = %PasswordField
@onready var _error_label: Label = %ErrorLabel
@onready var _login_btn: Button = %LoginButton
@onready var _register_btn: Button = %RegisterButton
@onready var _exit_btn: Button = %ExitButton
@onready var _title: Label = %Title
@onready var _subtitle: Label = %Subtitle
@onready var _login_label: Label = %LoginLabel
@onready var _password_label: Label = %PasswordLabel


var _language_picker: OptionButton
var _last_error_message: String = ""
var _network_button: Button
var _network_dialog: Window

func _ready() -> void:
	_apply_theme()
	resized.connect(_align_form)
	_align_form()
	_language_picker = _AuthText.add_language_picker($CenterContainer/Panel/MarginContainer/VBox, _on_locale_selected)
	_network_dialog = load("res://scenes/auth/NetworkSettingsDialog.gd").new()
	add_child(_network_dialog)
	_network_button = Button.new()
	_network_button.text = _AuthText.text("network_settings")
	_network_button.custom_minimum_size.y = 34
	_network_button.pressed.connect(_network_dialog.open_settings)
	$CenterContainer/Panel/MarginContainer/VBox.add_child(_network_button)
	ServerConfig.connection_changed.connect(_on_server_connection_changed)
	_apply_language()
	_error_label.text = ""
	_password_field.text_submitted.connect(func(_t): _on_login_pressed())
	print("[LoginScene] Ready")
	_check_server_status_deferred()


func _apply_theme() -> void:
	theme = ThemeController.grid_theme

	_title.add_theme_font_size_override("font_size", 22)
	_title.add_theme_color_override("font_color", Palette.CYAN)

	_subtitle.add_theme_font_size_override("font_size", 12)
	_subtitle.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)

	_login_label.add_theme_font_size_override("font_size", 12)
	_login_label.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)

	_password_label.add_theme_font_size_override("font_size", 12)
	_password_label.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)

	_error_label.add_theme_font_size_override("font_size", 11)
	_error_label.add_theme_color_override("font_color", Palette.TEXT_DANGER)

	_login_btn.add_theme_stylebox_override("normal", ThemeController.cta_btn_sb())
	_login_btn.add_theme_color_override("font_color", Palette.GOLD)
	_login_btn.add_theme_font_size_override("font_size", 14)

	_register_btn.add_theme_font_size_override("font_size", 11)
	_register_btn.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)
	_exit_btn.add_theme_font_size_override("font_size", 11)
	_exit_btn.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)

	var panel: PanelContainer = $CenterContainer/Panel
	var sb := StyleBoxFlat.new()
	sb.bg_color = Palette.PANEL_BG
	sb.set_border_width_all(1)
	sb.border_width_left = 2
	sb.border_color = Palette.CYAN_DIM
	sb.corner_radius_top_left = 0
	sb.corner_radius_top_right = 6
	sb.corner_radius_bottom_left = 6
	sb.corner_radius_bottom_right = 0
	sb.shadow_color = Palette.GLOW_CYAN
	sb.shadow_size = 8
	panel.add_theme_stylebox_override("panel", sb)


func _align_form() -> void:
	_AuthText.align_form(self, $CenterContainer)


func _on_login_pressed() -> void:
	print("[LoginScene] Login button pressed")

	var login_val: String = _login_field.text.strip_edges()
	var password_val: String = _password_field.text.strip_edges()

	if login_val == "" or password_val == "":
		print("[LoginScene] BLOCKED (validation): login and password required")
		_show_error("Please enter email or nickname and password.")
		return

	var payload := {
		"login": login_val,
		"password": password_val,
	}
	var payload_for_print := payload.duplicate()
	payload_for_print["password"] = "<redacted>"
	print("LOGIN PAYLOAD:", payload_for_print)

	_set_loading(true)
	_error_label.text = ""

	var result: Dictionary = await NetworkManager.post_json(ApiRoutes.AUTH_LOGIN, payload)

	_set_loading(false)

	if result.get("ok", false):
		var access: String = str(result.get("access_token", ""))
		var refresh: String = str(result.get("refresh_token", ""))
		AppState.store_tokens(access, refresh)
		print("[LoginScene] Auth success — fetching user profile")
		await _fetch_me()
	else:
		var err_msg: String = str(result.get("error", "Login failed. Check credentials."))
		print("[LoginScene] Auth failure: %s" % err_msg)
		_show_error(err_msg)
		EventBus.login_failed.emit(err_msg)


func _fetch_me() -> void:
	var me: Dictionary = await NetworkManager.get_json(ApiRoutes.AUTH_ME)
	if me.get("ok", false):
		var user_data: Dictionary = AppState.consume_authenticated_me_response(me)
		print("[LoginScene] User profile loaded — login complete")
		EventBus.login_succeeded.emit(user_data)
	else:
		print("[LoginScene] Failed to fetch /auth/me after login")
		_show_error("Logged in but failed to load profile.")
		EventBus.login_failed.emit("Logged in but failed to load profile.")


func _check_server_status_deferred() -> void:
	call_deferred("_check_server_status")


func _check_server_status() -> void:
	var requested_url: String = ServerConfig.status_url()
	print("[LoginScene] Server status check url=%s dev_json_loaded=%s" % [
		ServerConfig.status_url(),
		str(ServerConfig.is_loaded_from_file()),
	])
	var result: Dictionary = await NetworkManager.check_server_status()
	if requested_url != ServerConfig.status_url():
		return
	if result.get("_skipped", false):
		print("[LoginScene] Server status check skipped: %s" % str(result.get("error", "already in flight")))
		return
	if result.get("ok", false):
		print("[LoginScene] Server status reachable url=%s" % str(result.get("_url", ServerConfig.status_url())))
	else:
		var err_msg: String = str(result.get("error", "Server unreachable."))
		print("[LoginScene] Server status unreachable url=%s error=%s" % [
			str(result.get("_url", ServerConfig.status_url())),
			err_msg,
		])
		if _error_label.text.strip_edges() == "":
			_show_error("Server unreachable: %s" % err_msg)


func _on_server_connection_changed() -> void:
	_last_error_message = ""
	_error_label.text = ""
	_check_server_status_deferred()


func _on_register_pressed() -> void:
	print("[LoginScene] Navigate to Register")
	UIManager.navigate_to("Register")


func _on_exit_pressed() -> void:
	print("[LoginScene] Exit game requested")
	UIManager.request_quit()


func show_session_ended() -> void:
	_show_error(_AuthText.SESSION_ENDED)


func _show_error(msg: String) -> void:
	_last_error_message = msg
	_error_label.text = _AuthText.message(msg)


func _set_loading(loading: bool) -> void:
	_network_button.disabled = loading
	_login_btn.disabled = loading
	_login_btn.text = _AuthText.text("authenticating" if loading else "login")
	_login_field.editable = not loading
	_password_field.editable = not loading


func _apply_language() -> void:
	_title.text = _AuthText.text("title")
	_subtitle.text = _AuthText.text("login_subtitle")
	_login_label.text = _AuthText.text("login_label")
	_password_label.text = _AuthText.text("password_label")
	_login_field.placeholder_text = _AuthText.text("login_placeholder")
	_password_field.placeholder_text = _AuthText.text("password_placeholder")
	_login_btn.text = _AuthText.text("authenticating" if _login_btn.disabled else "login")
	_register_btn.text = _AuthText.text("create")
	_exit_btn.text = _AuthText.text("exit")
	_network_button.text = _AuthText.text("network_settings")
	_language_picker.get_parent().get_node("LanguageLabel").text = _AuthText.text("language")
	if not _error_label.text.is_empty():
		_error_label.text = _AuthText.message(_last_error_message)


func _on_locale_selected(index: int) -> void:
	_AuthText.ArenaText.set_locale(_AuthText.LOCALES[index])
	_apply_language()
