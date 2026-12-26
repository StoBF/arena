extends Control
## Application entry point. Routes to Login or PlayerHub based on auth state.

const ChatDock := preload("res://scripts/ui/components/GlobalChatDock.gd")
const ReplayTrace := preload("res://scripts/debug/ReplayTemporalTrace.gd")
const CommandDeck := preload("res://scripts/ui/components/CommandNavigation.gd")
const COMMAND_HEIGHT := 112.0
var chat_manager: Node
var _chat_dock: Control
var _arena_viewing := false
var _page_context: Control
var _context_host: ScrollContainer
var _command_deck: Control
var _default_context: VBoxContainer
var _context_pilot: Label
var _context_hero: Label
var _context_guide: Label

var _session_banner: PanelContainer
var _session_label: Label
var _session_action: Button

@onready var _viewport: Control = $Viewport


func _ready() -> void:
	if ReplayTrace.requested():
		add_child(ReplayTrace.new())
	theme = ThemeController.grid_theme
	ClientSettings.load_settings()
	ClientSettings.apply_display_settings()
	UIManager.set_viewport(_viewport)
	UIManager.application_shell = self
	_build_application_dock()
	_build_command_deck()
	AppState.session_changed.connect(_update_application_space)
	get_tree().node_added.connect(_on_shell_node_added)
	resized.connect(_fit_page_popups)
	_build_session_banner()
	_build_result_notice()
	ChatManager.battle_result_received.connect(_show_result_notice)
	ChatManager.result_load_failed.connect(func(message: String) -> void: _session_label.text = message; _session_banner.show())
	NetworkManager.session_recovery_changed.connect(_on_session_recovery)

	EventBus.login_succeeded.connect(_on_login_success)
	EventBus.login_failed.connect(_on_login_failed)
	EventBus.register_succeeded.connect(_on_register_succeeded)
	EventBus.register_failed.connect(_on_register_failed)
	EventBus.logout_requested.connect(_on_logout)
	EventBus.scene_change_requested.connect(_on_scene_change_requested)
	EventBus.hero_selected.connect(_on_hero_selected)
	EventBus.active_hero_changed.connect(_on_active_hero_changed)

	if AppState.is_logged_in():
		print("[Main] Already logged in — loading PlayerHub")
		UIManager.navigate_to("PlayerHub")
	else:
		print("[Main] Not logged in — showing Login")
		UIManager.navigate_to("Login")


func _on_login_success(_user_data: Dictionary) -> void:
	print("[Main] Login succeeded — navigating to PlayerHub")
	UIManager.navigate_to("PlayerHub")


func _on_login_failed(error: String) -> void:
	print("[Main] Login failed: %s" % error)


func _on_register_succeeded(user_data: Dictionary) -> void:
	print("[Main] Register succeeded: id=%s" % str(user_data.get("id", "?")))


func _on_register_failed(error: String) -> void:
	print("[Main] Register failed: %s" % error)


func _on_scene_change_requested(scene_name: String) -> void:
	_arena_viewing = scene_name == "CombatReplay" and AppState.has_pending_arena_view()
	if scene_name in ["Arena", "CombatReplay", "Login"] and is_instance_valid(_result_notice):
		_result_notice.hide()
		_notice_metadata = {}
	_chat_dock.release_page_focus()
	_update_application_space(AppState.user_id())
	_conceal_legacy_navigation()
	_refresh_command_context()
	print("[Main] Scene change requested: %s" % scene_name)


func _build_command_deck() -> void:
	_command_deck = CommandDeck.new()
	add_child(_command_deck)
	_command_deck.set_anchors_and_offsets_preset(Control.PRESET_TOP_WIDE)
	_command_deck.offset_left = 12
	_command_deck.offset_right = -ChatDock.RESERVED_WIDTH - 12
	_command_deck.offset_top = 12
	_command_deck.offset_bottom = COMMAND_HEIGHT
	_update_application_space(AppState.user_id())
	HeroManager.heroes_loaded.connect(func(_heroes: Array) -> void: _refresh_command_context())
	_refresh_command_context()


func _conceal_legacy_navigation() -> void:
	# Keep old named nodes/callbacks intact; the shell supplies one stable deck.
	var page: Node = UIManager._current_scene
	if not is_instance_valid(page):
		return
	for legacy in page.find_children("ExperienceHeader", "Control", true, false):
		(legacy as Control).hide()
	var old_nav := page.get_node_or_null("MainLayout/TopBar") as Control
	if old_nav != null:
		old_nav.hide()
	var archive_nav := page.get_node_or_null("MainVBox/TopBar") as Control
	if archive_nav != null:
		archive_nav.hide()
	var page_language := page.find_child("ArenaLanguage", true, false) as Control
	if page_language != null:
		page_language.hide()


func _on_hero_selected(hero: Dictionary) -> void:
	print("[Main] Hero selected: id=%s name=%s" % [
		str(hero.get("id", "?")),
		str(hero.get("name", "?")),
	])
	_refresh_command_context()


func _on_active_hero_changed(hero_id: int) -> void:
	print("[Main] Active hero changed: id=%d" % hero_id)
	_refresh_command_context()


func _on_logout() -> void:
	print("[Main] Logout — clearing state and returning to Login")
	AppState.clear_tokens()
	UIManager.navigate_to("Login")


## The page of the ended login may still be finishing a request: leave it afterwards.
func _open_login_after_loss() -> void:
	if AppState.is_logged_in() or UIManager._current_scene_name in ["Login", "Register"]:
		return
	UIManager.navigate_to("Login")
	if UIManager._current_scene_name == "Login":
		UIManager._current_scene.show_session_ended()


func _build_session_banner() -> void:
	var layer := CanvasLayer.new()
	layer.layer = 50
	add_child(layer)
	_session_banner = PanelContainer.new()
	_session_banner.set_anchors_and_offsets_preset(Control.PRESET_BOTTOM_WIDE)
	_session_banner.offset_top = -64
	layer.add_child(_session_banner)
	var row := HBoxContainer.new()
	_session_banner.add_child(row)
	_session_label = Label.new()
	_session_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_session_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	row.add_child(_session_label)
	_session_action = Button.new()
	row.add_child(_session_action)
	_session_action.pressed.connect(func() -> void:
		if AppState.access_token() == "":
			UIManager.navigate_to("Login")
		else:
			NetworkManager.refresh_auth_tokens()
	)
	_session_banner.hide()


func _on_session_recovery(state: String, message: String) -> void:
	_session_banner.visible = state == "recovering"
	if state == "sign_in_required":
		_open_login_after_loss.call_deferred()
		return
	var language: String = preload("res://scripts/arena/ArenaText.gd").current_locale()
	_session_label.text = message
	_session_action.text = "Retry"

	if language in ["uk", "ua"]:
		_session_label.text = "Відновлення сесії. Перевірте з’єднання та повторіть."
		_session_action.text = "Повторити"
	elif language == "pl":
		_session_label.text = "Odzyskiwanie sesji. Sprawdź połączenie i spróbuj ponownie."
		_session_action.text = "Ponów"



var _result_notice: PanelContainer
var _result_notice_label: Label
var _result_notice_open: Button
var _notice_metadata: Dictionary = {}

func _build_result_notice() -> void:
	var layer := CanvasLayer.new()
	layer.layer = 40
	add_child(layer)
	_result_notice = PanelContainer.new()
	_result_notice.set_anchors_and_offsets_preset(Control.PRESET_TOP_RIGHT)
	_result_notice.offset_left = -ChatDock.DOCK_SIZE.x - ChatDock.DOCK_MARGIN
	_result_notice.offset_top = ChatDock.DOCK_MARGIN
	_result_notice.offset_right = -ChatDock.DOCK_MARGIN
	layer.add_child(_result_notice)
	var content := VBoxContainer.new()
	_result_notice.add_child(content)
	_result_notice_label = Label.new()
	_result_notice_label.custom_minimum_size.x = 300
	_result_notice_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_result_notice_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_result_notice_label.max_lines_visible = 4
	_result_notice_label.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	content.add_child(_result_notice_label)
	var row := HBoxContainer.new()
	content.add_child(row)
	_result_notice_open = Button.new()
	_result_notice_open.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_result_notice_open.text = preload("res://scripts/arena/ArenaText.gd").text("arena_replay")
	_result_notice_open.pressed.connect(func() -> void: ChatManager.open_result_replay(_notice_metadata))
	row.add_child(_result_notice_open)
	var close := Button.new()
	close.text = "×"
	close.pressed.connect(func() -> void: _result_notice.hide())
	row.add_child(close)
	_result_notice.hide()
	_result_notice.visibility_changed.connect(_fit_context_rail)
	_result_notice.resized.connect(_fit_context_rail)


func _show_result_notice(message: Dictionary) -> void:
	# While the player is still watching, even the border colour would give
	# away the outcome. The authenticated result remains in system history.
	if UIManager._current_scene_name in ["Arena", "CombatReplay"]:
		return
	_notice_metadata = message.get("system_metadata", {})
	var outcome: String = str(_notice_metadata.get("outcome", "draw"))
	var color := Palette.CYAN if outcome == "victory" else Palette.RED if outcome == "defeat" else Palette.GOLD if outcome in ["cancelled", "technical_cancelled"] else Palette.TEXT_PRIMARY
	var style := StyleBoxFlat.new()
	style.bg_color = Color("101c27")
	style.border_color = color
	style.set_border_width_all(2)
	style.set_content_margin_all(12)
	_result_notice.add_theme_stylebox_override("panel", style)
	_result_notice_label.add_theme_color_override("font_color", color)
	var result_text := str(message.get("text", ""))
	var parts := result_text.split(" · ")
	if parts.size() > 1 and parts[0].strip_edges().to_upper() in ["VICTORY", "DEFEAT", "DRAW", "CANCELLED", "TECHNICAL_CANCELLED"]:
		parts.remove_at(0)
		result_text = " · ".join(parts)
	_result_notice_label.text = preload("res://scripts/arena/ArenaText.gd").text("battle_result_" + outcome) + "\n" + result_text
	_result_notice_label.tooltip_text = _result_notice_label.text
	# Wrapped labels have no intrinsic minimum height in a VBox; reserve four real font lines.
	var result_font: Font = _result_notice_label.get_theme_font("font")
	var result_font_size: int = _result_notice_label.get_theme_font_size("font_size")
	_result_notice_label.custom_minimum_size.y = ceilf(result_font.get_height(result_font_size) * 4.0
		+ _result_notice_label.get_theme_constant("line_spacing") * 3.0)
	_result_notice_open.disabled = not bool(_notice_metadata.get("replay_available", false))
	_result_notice.show()
	_fit_context_rail.call_deferred()


func _build_application_dock() -> void:
	var background := preload("res://scripts/ui/components/NeonBackdrop.gd").new()
	background.name = "ApplicationBackground"
	background.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(background)
	move_child(background, 0)
	background.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_context_host = ScrollContainer.new()
	_context_host.name = "PageContextHost"
	_context_host.mouse_filter = Control.MOUSE_FILTER_PASS
	_context_host.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	add_child(_context_host)
	_context_host.set_anchors_and_offsets_preset(Control.PRESET_RIGHT_WIDE)
	_context_host.offset_left = -ChatDock.DOCK_SIZE.x - ChatDock.DOCK_MARGIN
	_context_host.offset_right = -ChatDock.DOCK_MARGIN
	_context_host.offset_top = ChatDock.DOCK_MARGIN
	_context_host.offset_bottom = -ChatDock.DOCK_SIZE.y - ChatDock.DOCK_MARGIN * 2.0
	_build_default_context()
	_chat_dock = ChatDock.new()
	_chat_dock.chat_manager = chat_manager
	add_child(_chat_dock)
	UIManager.global_chat_dock = _chat_dock
	_update_application_space(AppState.user_id())


func _build_default_context() -> void:
	var style := preload("res://scripts/ui/experience/ExperienceStyle.gd")
	_default_context = VBoxContainer.new()
	_default_context.name = "CommandBriefing"
	_default_context.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_default_context.add_theme_constant_override("separation", 12)
	_context_host.add_child(_default_context)
	var identity := PanelContainer.new()
	identity.add_theme_stylebox_override("panel", style.panel(Color("287d94")))
	_default_context.add_child(identity)
	var identity_box := VBoxContainer.new()
	identity_box.add_theme_constant_override("separation", 8)
	identity.add_child(identity_box)
	identity_box.add_child(style.label("COMMAND // LINK", 12, Color("36e7ff")))
	_context_pilot = style.label("", 20, Color("e7f4ff"))
	identity_box.add_child(_context_pilot)
	_context_hero = style.label("", 14, Color("abc6d5"))
	identity_box.add_child(_context_hero)
	var briefing := PanelContainer.new()
	briefing.add_theme_stylebox_override("panel", style.panel(Color("273f5b")))
	_default_context.add_child(briefing)
	var briefing_box := VBoxContainer.new()
	briefing_box.add_theme_constant_override("separation", 10)
	briefing.add_child(briefing_box)
	briefing_box.add_child(style.label("MISSION // BRIEF", 12, Color("ffae60")))
	_context_guide = style.label("", 15, Color("c2d8e6"))
	briefing_box.add_child(_context_guide)


func _refresh_command_context() -> void:
	if not is_instance_valid(_default_context):
		return
	var language := preload("res://scripts/arena/ArenaText.gd").current_locale()
	var language_index := maxi(0, ["en", "uk", "pl"].find(language))
	_context_pilot.text = AppState.display_name()
	var hero := HeroManager.find_hero(AppState.active_hero_id())
	_context_hero.text = ["Active hero\n", "Активний боєць\n", "Aktywny bohater\n"][language_index] + str(hero.get("name", ["Choose a hero in Command", "Оберіть героя у штабі", "Wybierz bohatera w Centrum"][language_index]))
	var descriptions := {
		"PlayerHub": ["Choose your fighter, inspect their condition, then enter the arena. Your squad stays with you across every screen.", "Оберіть бійця, перевірте його стан і вирушайте на Арену. Ваш загін доступний з кожного екрана.", "Twoja drużyna jest dostępna na każdym ekranie. Wybierz bohatera, sprawdź jego stan i wejdź na arenę."],
		"Auction": ["Browse actual listings. Select a lot to see its price and the actions available to your account.", "Переглядайте актуальні лоти. Оберіть лот, щоб побачити ціну й доступні для вас дії.", "Przeglądaj aktualne oferty. Wybierz ofertę, aby sprawdzić cenę i dostępne działania."],
		"Hero": ["Inspect your squad and equipment. Injured fighters can recover in Medical before the next battle.", "Перевіряйте загін і спорядження. Поранених бійців можна відновити перед наступним боєм.", "Sprawdź drużynę i wyposażenie. Rannych bohaterów można wyleczyć przed następną bitwą."],
		"Arena": ["Choose a mode, join or create a room, assign a fighter and confirm readiness.", "Оберіть режим, створіть кімнату чи приєднайтеся до неї, призначте бійця й підтвердьте готовність.", "Wybierz tryb, utwórz pokój lub dołącz do niego, przydziel bohatera i potwierdź gotowość."],
		"Generate": ["Create a new fighter for your squad. Review the cost before confirming generation.", "Створіть нового бійця для загону. Перевірте вартість перед підтвердженням створення.", "Stwórz nowego bohatera dla drużyny. Sprawdź koszt przed potwierdzeniem."],
		"CombatReplay": ["Play, pause or seek through the saved battle. Replay controls never change the recorded result.", "Переглядайте запис бою, ставте на паузу й переходьте між подіями. Керування повтором не змінює результат.", "Oglądaj zapis bitwy, zatrzymuj i przechodź między zdarzeniami. Sterowanie nie zmienia wyniku."],
	}
	var copy: Array = descriptions.get(UIManager._current_scene_name, ["Manage your squad. The command deck and chat remain available across the game.", "Керуйте загоном. Командна панель і чат доступні на всіх екранах гри.", "Zarządzaj drużyną. Panel dowodzenia i czat są dostępne na wszystkich ekranach."])
	_context_guide.text = str(copy[language_index])
	_default_context.visible = not (is_instance_valid(_page_context) and _page_context.is_visible_in_tree())


func _fit_context_rail() -> void:
	if not is_instance_valid(_context_host):
		return
	_context_host.offset_top = _result_notice.position.y + _result_notice.size.y + 10.0 if is_instance_valid(_result_notice) and _result_notice.visible else ChatDock.DOCK_MARGIN

func _update_application_space(user_id: int) -> void:
	var authenticated := user_id > 0 and AppState.is_logged_in()
	# Keep chat connected, but return the rail's pixels to the Arena camera.
	# Navigation and Exit stay available, and every other page restores the rail.
	var show_rail := authenticated and not _arena_viewing
	var rail := -ChatDock.RESERVED_WIDTH if show_rail else 0.0
	ReplayTrace.writer(_viewport, "offset_right", rail, "Main._update_application_space:reserved_chat_rail")
	_viewport.offset_right = rail
	_viewport.offset_top = COMMAND_HEIGHT + 8.0 if authenticated and is_instance_valid(_command_deck) else 0.0
	if is_instance_valid(_command_deck):
		_command_deck.visible = authenticated
		_command_deck.offset_right = rail - 12
	_context_host.visible = show_rail
	_chat_dock.visible = show_rail
	if is_instance_valid(_session_banner):
		_session_banner.offset_right = rail
	if not authenticated and is_instance_valid(_result_notice):
		_result_notice.hide()
		_notice_metadata.clear()

func attach_page_context(control: Control) -> void:
	if is_instance_valid(_page_context) and _page_context != control:
		_context_host.remove_child(_page_context)
		_page_context.queue_free()
	_page_context = control
	if control.get_parent() != null:
		control.reparent(_context_host)
	else:
		_context_host.add_child(control)
	control.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	control.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	if not control.visibility_changed.is_connected(_refresh_command_context):
		control.visibility_changed.connect(_refresh_command_context)
	_refresh_command_context()

func detach_page_context(control: Control) -> void:
	if _page_context == control:
		_page_context = null
		if control.get_parent() == _context_host:
			_context_host.remove_child(control)
		control.queue_free()
		_refresh_command_context()


func _on_shell_node_added(node: Node) -> void:
	if node is Window and node != get_tree().root:
		node.visibility_changed.connect(func() -> void: _fit_page_popup.call_deferred(node))
		_fit_page_popup.call_deferred(node)

func _fit_page_popups() -> void:
	for popup in find_children("*", "Window", true, false):
		_fit_page_popup(popup)

func _fit_page_popup(popup: Window) -> void:
	if not is_instance_valid(popup) or not popup.visible or not _viewport.is_ancestor_of(popup):
		return
	var available := Vector2i(maxi(1, int(_viewport.size.x) - 24), maxi(1, int(_viewport.size.y) - 24))
	popup.max_size = available
	var bounded := Vector2i(mini(popup.size.x, available.x), mini(popup.size.y, available.y))
	if popup.size != bounded:
		popup.size = bounded
	popup.position = Vector2i(
		clampi(popup.position.x, 12, maxi(12, int(_viewport.size.x) - popup.size.x - 12)),
		clampi(popup.position.y, 12, maxi(12, int(_viewport.size.y) - popup.size.y - 12))
	)
