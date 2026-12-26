extends Control
## Login — POST /auth/login
##
## Runtime contract snapshot (`Server/docs/runtime_contract_snapshot.md`, section
## "FastAPI routes (runtime)" → Auth) lists only:
##   | `POST` | `/auth/login` | `login` |
## That artifact does **not** define JSON field names or whether `login` is email vs username.
## This client sends a **flat** body with keys `login` and `password` (OpenAPI body for this route).
## The first field is the raw **login identifier** string (user may enter email or username).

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


func _ready() -> void:
	_apply_theme()
	_error_label.text = ""
	_password_field.text_submitted.connect(func(_t): _on_login_pressed())
	print("[LoginScene] Ready")


func _apply_theme() -> void:
	theme = ThemeController.grid_theme

	_title.add_theme_font_size_override("font_size", 22)
	_title.add_theme_color_override("font_color", Palette.CYAN)

	_subtitle.add_theme_font_size_override("font_size", 11)
	_subtitle.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)

	_login_label.add_theme_font_size_override("font_size", 9)
	_login_label.add_theme_color_override("font_color", Palette.TEXT_MUTED)

	_password_label.add_theme_font_size_override("font_size", 9)
	_password_label.add_theme_color_override("font_color", Palette.TEXT_MUTED)

	_error_label.add_theme_font_size_override("font_size", 11)
	_error_label.add_theme_color_override("font_color", Palette.TEXT_DANGER)

	_login_btn.add_theme_stylebox_override("normal", ThemeController.cta_btn_sb())
	_login_btn.add_theme_color_override("font_color", Palette.GOLD)
	_login_btn.add_theme_font_size_override("font_size", 14)

	_register_btn.add_theme_font_size_override("font_size", 11)
	_register_btn.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)
	_exit_btn.add_theme_font_size_override("font_size", 11)
	_exit_btn.add_theme_color_override("font_color", Palette.TEXT_MUTED)

	var panel: PanelContainer = $CenterContainer/Panel
	var sb := StyleBoxFlat.new()
	sb.bg_color = Palette.PANEL_BG_LIGHT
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


func _on_login_pressed() -> void:
	print("[LoginScene] Login button pressed")

	var login_val: String = _login_field.text.strip_edges()
	var password_val: String = _password_field.text.strip_edges()

	if login_val == "" or password_val == "":
		print("[LoginScene] BLOCKED (validation): login and password required")
		_show_error("Please enter login and password.")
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


func _on_register_pressed() -> void:
	print("[LoginScene] Navigate to Register")
	UIManager.navigate_to("Register")


func _on_exit_pressed() -> void:
	print("[LoginScene] Exit game requested")
	get_tree().quit()


func _show_error(msg: String) -> void:
	_error_label.text = msg


func _set_loading(loading: bool) -> void:
	_login_btn.disabled = loading
	_login_btn.text = "AUTHENTICATING..." if loading else "LOGIN"
	_login_field.editable = not loading
	_password_field.editable = not loading
