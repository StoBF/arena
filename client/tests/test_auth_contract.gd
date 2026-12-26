extends SceneTree

## Headless client contract checks for canonical registration/login identity.

func _initialize() -> void:
	call_deferred("_run_tests")


func _run_tests() -> void:
	var failures: Array[String] = []
	var register_source := FileAccess.get_file_as_string("res://scenes/auth/RegisterScene.gd")
	var register_scene := FileAccess.get_file_as_string("res://scenes/auth/RegisterScene.tscn")
	var login_source := FileAccess.get_file_as_string("res://scenes/auth/LoginScene.gd")
	var login_scene := FileAccess.get_file_as_string("res://scenes/auth/LoginScene.tscn")
	if register_source.find("%NicknameField") < 0 or register_scene.find("NicknameField") < 0:
		failures.append("registration scene does not expose a nickname field")
	if register_source.find('"nickname": nickname') < 0:
		failures.append("registration payload does not send nickname")
	if register_source.find('"username"') >= 0 or register_scene.find("UsernameField") >= 0:
		failures.append("registration scene still exposes the retired username field")
	if login_source.find('"login": login_val') < 0 or login_scene.find("Email or nickname") < 0:
		failures.append("login scene is not labeled for canonical identifiers")

	var app_state: Node = get_root().get_node_or_null("AppState")
	if app_state == null:
		failures.append("AppState autoload is missing")
	else:
		app_state.call("clear_tokens")
		app_state.call("set_user", {"id": 7, "email": "player@example.com", "nickname": "ArenaHero"})
		if str(app_state.call("display_name")) != "ArenaHero":
			failures.append("AppState.display_name does not use nickname")
		if int(app_state.call("user_id")) != 7:
			failures.append("AppState user id was not retained")
		app_state.call("clear_tokens")
		if bool(app_state.call("is_logged_in")):
			failures.append("logout did not clear auth tokens")

	if failures.is_empty():
		print("[AuthContractTest] All canonical Godot auth checks passed.")
		quit(0)
	else:
		for failure in failures:
			push_error("[AuthContractTest] " + failure)
		quit(1)
