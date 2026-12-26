extends Control
## Player Hub — main command room after login.
## Loads heroes, shows 3D preview, stats, chat, and navigation.
## Contract: GET /heroes/ → HeroesPaginatedResponse, GET /chat/history → ChatMessageOut[],
##           WS /ws/general, /ws/trade, /ws/private

# === Top Bar ===
@onready var _settings_btn: Button = %SettingsBtn
@onready var _auction_btn: Button = %AuctionBtn
@onready var _generate_btn: Button = %GenerateBtn
@onready var _arena_btn: Button = %ArenaBtn
@onready var _hero_btn: Button = %HeroBtn
@onready var _warehouse_btn: Button = %WarehouseBtn
@onready var _money_label: Label = %MoneyLabel
@onready var _logout_btn: Button = %LogoutBtn

# === Left Panel (Hero Info) ===
@onready var _hero_info_title: Label = %HeroInfoTitle
@onready var _hero_name_label: Label = %HeroNameLabel
@onready var _hero_role_label: Label = %HeroRoleLabel
@onready var _hero_condition_label: Label = %HeroConditionLabel
@onready var _hero_hp_label: Label = %HeroHPLabel
@onready var _hero_gen_label: Label = %HeroGenLabel
@onready var _hero_coherence_label: Label = %HeroCoherenceLabel
@onready var _hero_stability_label: Label = %HeroStabilityLabel
@onready var _empty_hero_label: Label = %EmptyHeroLabel

# === Center (3D Preview) ===
@onready var _preview_camera: Camera3D = %PreviewCamera
@onready var _model_root: Node3D = %ModelRoot

# === Right Panel (Stats) ===
@onready var _stats_title: Label = %StatsTitle
@onready var _detail_name_label: Label = %DetailNameLabel
@onready var _wins_losses_label: Label = %WinsLossesLabel
@onready var _gen_level_detail: Label = %GenLevelDetailLabel
@onready var _health_label: Label = %HealthLabel
@onready var _stamina_label: Label = %StaminaLabel
@onready var _defense_label: Label = %DefenseLabel
@onready var _speed_label: Label = %SpeedLabel
@onready var _agility_label: Label = %AgilityLabel
@onready var _vision_label: Label = %VisionLabel
@onready var _luck_label: Label = %LuckLabel
@onready var _willpower_label: Label = %WillpowerLabel
@onready var _empty_stats_label: Label = %EmptyStatsLabel

# === Chat ===

# === Bottom Strip ===
@onready var _hero_strip_row: HBoxContainer = %HeroStripRow
@onready var _empty_strip_label: Label = %EmptyStripLabel

var _hero_model_instance: Node3D = null
var _preview_anchor: Node3D = null
var _hero_info_panel: HeroInfoPanel = null
var _roster: Array = []
var _hero_search: LineEdit
var _hero_sort: OptionButton
var _available_only: CheckBox
var _roster_count: Label
var _roster_filter_timer: Timer
const HeroRosterQueryScript := preload("res://scripts/ui/components/HeroRosterQuery.gd")

const Hero3DScene := preload("res://scenes/presentation/Hero3D.tscn")
const HeroDockScript := preload("res://scripts/ui/components/HeroDock.gd")
const HeroInfoPanelScript := preload("res://scripts/ui/components/HeroInfoPanel.gd")
const Experience := preload("res://scripts/ui/experience/ExperienceStyle.gd")
const ExperienceWords := preload("res://scripts/ui/experience/ExperienceText.gd")
var _operations_label: Label
var _connection_label: Label
var _recent_label: Label
var _first_hero_card: PanelContainer
var _primary_action: Button
var _preview_caption: Label
var _preview_stage: SubViewportContainer
var _command_note: Label
const _HERO_SLOT_MIN := 5
const _PREVIEW_CAMERA_POSITION := Vector3(0.0, 1.4, 4.0)
const _PREVIEW_CAMERA_TARGET := Vector3(0.0, 1.1, 0.0)


func _ready() -> void:
	_apply_theme()
	_setup_command_center()
	_setup_canonical_hero_info_panel()
	_setup_preview()
	_setup_roster_controls()
	_connect_data_signals()
	_connect_top_bar_pressed_handlers()
	_load_data()
	print("[PlayerHub] canonical hero layout applied")
	print("[PlayerHub] Ready")


# ─── Theme ───────────────────────────────────────────────────────────────

func _apply_theme() -> void:
	theme = ThemeController.grid_theme

	_hero_info_title.add_theme_color_override("font_color", Palette.CYAN)
	_hero_info_title.add_theme_font_size_override("font_size", 11)

	_stats_title.add_theme_color_override("font_color", Palette.CYAN)
	_stats_title.add_theme_font_size_override("font_size", 11)

	var strip_title: Label = $MainLayout/BottomStrip/BottomMargin/BottomContent/StripTitle
	strip_title.add_theme_color_override("font_color", Palette.CYAN)
	strip_title.add_theme_font_size_override("font_size", 11)

	_money_label.add_theme_color_override("font_color", Palette.GOLD)
	_money_label.add_theme_font_size_override("font_size", 14)

	_hero_name_label.add_theme_color_override("font_color", Palette.TEXT_BRIGHT)
	_hero_name_label.add_theme_font_size_override("font_size", 16)

	_detail_name_label.add_theme_color_override("font_color", Palette.TEXT_BRIGHT)
	_detail_name_label.add_theme_font_size_override("font_size", 14)

	_empty_hero_label.add_theme_color_override("font_color", Palette.TEXT_MUTED)
	_empty_strip_label.add_theme_color_override("font_color", Palette.TEXT_MUTED)
	_empty_stats_label.add_theme_color_override("font_color", Palette.TEXT_MUTED)

	for label: Label in [
		_hero_role_label, _hero_condition_label, _hero_hp_label,
		_hero_gen_label, _hero_coherence_label, _hero_stability_label,
	]:
		label.add_theme_font_size_override("font_size", 12)

	for label: Label in [
		_wins_losses_label, _gen_level_detail,
		_health_label, _stamina_label, _defense_label,
		_speed_label, _agility_label, _vision_label,
		_luck_label, _willpower_label,
	]:
		label.add_theme_font_size_override("font_size", 12)
		label.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)

	_style_panel($MainLayout/TopBar)
	_style_panel($MainLayout/ContentArea/LeftPanel)
	_style_panel($MainLayout/ContentArea/CenterPanel)
	_style_panel($MainLayout/ContentArea/RightArea/StatsPanel)
	_style_panel($MainLayout/BottomStrip)




func _style_panel(panel: PanelContainer) -> void:
	var sb := StyleBoxFlat.new()
	sb.bg_color = Palette.PANEL_BG
	sb.set_border_width_all(1)
	sb.border_color = Palette.BORDER_DIM
	sb.corner_radius_top_left = 0
	sb.corner_radius_top_right = 4
	sb.corner_radius_bottom_left = 4
	sb.corner_radius_bottom_right = 0
	sb.set_content_margin_all(4)
	panel.add_theme_stylebox_override("panel", sb)


# ─── 3D Preview ──────────────────────────────────────────────────────────

func _setup_preview() -> void:
	_model_root.transform = Transform3D.IDENTITY
	_preview_anchor = _ensure_preview_anchor()
	_apply_playerhub_preview_camera()


func _setup_canonical_hero_info_panel() -> void:
	var left_content: VBoxContainer = $MainLayout/ContentArea/LeftPanel/LeftMargin/LeftContent as VBoxContainer
	if left_content == null:
		return
	for child in left_content.get_children():
		child.visible = false
	_hero_info_panel = HeroInfoPanelScript.new() as HeroInfoPanel
	_hero_info_panel.name = "CanonicalHeroInfoPanel"
	_hero_info_panel.source_scene = "PlayerHub"
	_hero_info_panel.size_flags_vertical = Control.SIZE_EXPAND_FILL
	left_content.add_child(_hero_info_panel)

	var stats_panel: PanelContainer = $MainLayout/ContentArea/RightArea/StatsPanel as PanelContainer
	if stats_panel != null:
		stats_panel.visible = false
	$MainLayout/ContentArea/RightArea.hide()


func _load_hero_model(hero: Dictionary = {}) -> void:
	if not is_instance_valid(_hero_model_instance):
		_hero_model_instance = Hero3DScene.instantiate() as Node3D
		_hero_model_instance.set("install_action_animation_library", false)
		_model_root.add_child(_hero_model_instance)
	_hero_model_instance.visible = true
	if _hero_model_instance.has_method("configure_from_hero"):
		_hero_model_instance.call("configure_from_hero", hero)
	if _hero_model_instance.has_method("set_preview_pose"):
		_hero_model_instance.call("set_preview_pose")
	_apply_playerhub_preview_camera()
	_log_playerhub_preview_instance(hero)
	print("[PlayerHub] 3D preview updated")


func _ensure_preview_anchor() -> Node3D:
	var anchor: Node3D = _model_root.get_node_or_null("PreviewAnchor") as Node3D
	if anchor == null:
		anchor = Node3D.new()
		anchor.name = "PreviewAnchor"
		_model_root.add_child(anchor)
	anchor.position = _PREVIEW_CAMERA_TARGET
	anchor.rotation_degrees = Vector3.ZERO
	anchor.scale = Vector3.ONE
	return anchor


func _apply_playerhub_preview_camera() -> void:
	if _preview_camera == null or not is_instance_valid(_preview_camera):
		push_warning("[PlayerHubPreview] preview camera missing; cannot apply transform.")
		return
	_set_preview_camera_current(true)
	_preview_camera.fov = 30.0
	_preview_camera.position = _PREVIEW_CAMERA_POSITION
	_preview_camera.look_at(_PREVIEW_CAMERA_TARGET, Vector3.UP)
	var current_text: String = str(_preview_camera.current).to_lower()
	print("[PlayerHubPreview] camera_transform_applied camera=%s pos=%s target=%s current=%s" % [
		_preview_node_path(_preview_camera),
		str(_PREVIEW_CAMERA_POSITION),
		str(_PREVIEW_CAMERA_TARGET),
		current_text,
	])


func _log_playerhub_preview_instance(hero: Dictionary) -> void:
	var script_resource: Resource = null
	if _hero_model_instance != null:
		script_resource = _hero_model_instance.get_script() as Resource
	var viewport: Viewport = null
	if _preview_camera != null:
		viewport = _preview_camera.get_viewport()
	var script_path: String = "none"
	if script_resource != null:
		script_path = script_resource.resource_path
	print("[PlayerHubPreview] hero3d_path=%s" % [_preview_node_path(_hero_model_instance)])
	print("[PlayerHubPreview] hero3d_script=%s" % [script_path])
	print("[PlayerHubPreview] viewport_path=%s" % [_preview_node_path(viewport)])
	print("[PlayerHubPreview] camera_path=%s" % [_preview_node_path(_preview_camera)])
	print("[PlayerHubPreview] selected_hero_id=%s" % [str(hero.get("id", hero.get("hero_id", "")))])
	print("[PlayerHubPreview] selected_hero_name=%s" % [str(hero.get("name", hero.get("display_name", "")))])


func _preview_node_path(node: Variant) -> String:
	if node == null or not (node is Node):
		return "none"
	var node_ref: Node = node as Node
	if node_ref.is_inside_tree():
		return str(node_ref.get_path())
	return "%s (not-in-tree)" % node_ref.name


# ─── Data Loading ────────────────────────────────────────────────────────

func _connect_data_signals() -> void:
	HeroManager.heroes_loaded.connect(_on_heroes_loaded)
	HeroManager.hero_load_failed.connect(_on_hero_load_failed)


func _connect_top_bar_pressed_handlers() -> void:
	if not _settings_btn.pressed.is_connected(_on_settings_pressed):
		_settings_btn.pressed.connect(_on_settings_pressed)
	if not _auction_btn.pressed.is_connected(_on_auction_pressed):
		_auction_btn.pressed.connect(_on_auction_pressed)
	if not _generate_btn.pressed.is_connected(_on_generate_pressed):
		_generate_btn.pressed.connect(_on_generate_pressed)
	if not _arena_btn.pressed.is_connected(_on_arena_pressed):
		_arena_btn.pressed.connect(_on_arena_pressed)
	if not _hero_btn.pressed.is_connected(_on_hero_pressed):
		_hero_btn.pressed.connect(_on_hero_pressed)
	if not _warehouse_btn.pressed.is_connected(_on_warehouse_pressed):
		_warehouse_btn.pressed.connect(_on_warehouse_pressed)
	if not _logout_btn.pressed.is_connected(_on_logout_pressed):
		_logout_btn.pressed.connect(_on_logout_pressed)



func _load_data() -> void:
	_update_money_display()
	HeroManager.load_heroes()
	_refresh_operations()


func _setup_command_center() -> void:
	Experience.install(self, "hub")
	var center: PanelContainer = $MainLayout/ContentArea/CenterPanel
	var workspace := HBoxContainer.new()
	workspace.name = "CommandWorkspace"
	workspace.add_theme_constant_override("separation", 16)
	center.add_child(workspace)
	var model_column := VBoxContainer.new()
	model_column.name = "HologramColumn"
	model_column.custom_minimum_size.x = 250
	model_column.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	model_column.size_flags_stretch_ratio = 0.95
	model_column.alignment = BoxContainer.ALIGNMENT_CENTER
	model_column.add_theme_constant_override("separation", 10)
	workspace.add_child(model_column)
	var model_kicker := Experience.label(_hub_copy("active_unit"), 12, Palette.CYAN)
	model_kicker.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	model_column.add_child(model_kicker)
	_preview_stage = center.get_node("PreviewContainer") as SubViewportContainer
	_preview_stage.reparent(model_column)
	_preview_stage.custom_minimum_size = Vector2(0, 280)
	_preview_stage.size_flags_vertical = Control.SIZE_FILL
	_preview_stage.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_preview_stage.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_preview_caption = Experience.label(ExperienceWords.text("no_heroes"), 18, Palette.TEXT_PRIMARY)
	_preview_caption.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_preview_caption.max_lines_visible = 2
	_preview_caption.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_preview_caption.custom_minimum_size.y = ceilf(_preview_caption.get_theme_font("font").get_height(18) * 2.0)
	model_column.add_child(_preview_caption)
	var model_note := Experience.label(ExperienceWords.text("unarmed"), 12)
	model_note.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	model_column.add_child(model_note)

	var overlay := VBoxContainer.new()
	overlay.name = "CommandCenterActions"
	overlay.custom_minimum_size.x = 240
	overlay.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	overlay.alignment = BoxContainer.ALIGNMENT_CENTER
	overlay.add_theme_constant_override("separation", 10)
	workspace.add_child(overlay)
	overlay.add_child(Experience.label(_hub_copy("command_link"), 12, Palette.CYAN))
	var identity := Experience.label(AppState.display_name(), 22, Palette.TEXT_PRIMARY)
	identity.max_lines_visible = 1
	identity.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	identity.custom_minimum_size.y = ceilf(identity.get_theme_font("font").get_height(22))
	overlay.add_child(identity)
	_command_note = Experience.label(_hub_copy("command_note"), 14)
	overlay.add_child(_command_note)
	_first_hero_card = PanelContainer.new()
	_first_hero_card.name = "FirstHeroCard"
	_first_hero_card.add_theme_stylebox_override("panel", Experience.panel(Experience.CYAN))
	var welcome := VBoxContainer.new()
	welcome.add_child(Experience.label(ExperienceWords.text("first_hero_title"), 16, Palette.CYAN))
	welcome.add_child(Experience.label(ExperienceWords.text("first_hero_note"), 13))
	_first_hero_card.add_child(welcome)
	overlay.add_child(_first_hero_card)
	var arena := Experience.button(ExperienceWords.text("generation") + "  →", _on_primary_action_pressed, true)
	arena.name = "CommandArenaButton"
	_primary_action = arena
	arena.custom_minimum_size.y = 52
	arena.add_theme_font_size_override("font_size", 18)
	overlay.add_child(arena)
	var quick_actions := HBoxContainer.new()
	quick_actions.add_theme_constant_override("separation", 8)
	overlay.add_child(quick_actions)
	for entry: Array in [["loadout", "Hero"], ["recovery", "Medical"]]:
		var route: String = entry[1]
		var action := Experience.button(_hub_copy(entry[0]), func() -> void: UIManager.navigate_to(route))
		action.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		action.add_theme_font_size_override("font_size", 14)
		quick_actions.add_child(action)
	var strip_title: Label = $MainLayout/BottomStrip/BottomMargin/BottomContent/StripTitle
	strip_title.text = ExperienceWords.text("roster")
	var panel := PanelContainer.new()
	panel.name = "OperationsPanel"
	panel.add_theme_stylebox_override("panel", Experience.panel(Palette.CYAN_DIM))
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 4)
	panel.add_child(box)
	_operations_label = Experience.label(ExperienceWords.text("loading"), 13)
	box.add_child(_operations_label)
	_connection_label = Experience.label(ExperienceWords.text("loading"), 11)
	_connection_label.hide()
	box.add_child(_connection_label)
	_recent_label = Experience.label(ExperienceWords.text("no_replays"), 12)
	box.add_child(_recent_label)
	overlay.add_child(panel)
	$MainLayout/ContentArea/LeftPanel.custom_minimum_size.x = 350
	$MainLayout/ContentArea.add_theme_constant_override("separation", 12)
	$MainLayout/BottomStrip.custom_minimum_size.y = 144
	$MainLayout/BottomStrip/BottomMargin/BottomContent.add_theme_constant_override("separation", 6)
	_render_hub_hero_presence()
	_install_hologram_grid()


func _hub_copy(key: String) -> String:
	var words := {
		"active_unit": ["ACTIVE COMBATANT", "АКТИВНИЙ БОЄЦЬ", "AKTYWNY BOJOWNIK"],
		"command_link": ["COMMAND // THE GRID", "КОМАНДУВАННЯ // THE GRID", "DOWODZENIE // THE GRID"],
		"loadout": ["Loadout", "Спорядження", "Wyposażenie"],
		"recovery": ["Recovery", "Відновлення", "Leczenie"],
		"command_note": ["Prepare your team. Choose your tactics. Enter the next online battle.", "Підготуйте команду. Оберіть тактику. Вирушайте в наступний онлайн-бій.", "Przygotuj drużynę. Wybierz taktykę. Wejdź do kolejnej walki online."]
	}
	var index := maxi(0, ["en", "uk", "pl"].find(ExperienceWords.Language.current_locale()))
	return str(words.get(key, [key, key, key])[index])


func _install_hologram_grid() -> void:
	# Small authored line mesh; no textures, full-screen effects or per-frame work.
	var mesh := ImmediateMesh.new()
	var material := StandardMaterial3D.new()
	material.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	material.albedo_color = Color(0.03, 0.58, 0.73, 1.0)
	mesh.surface_begin(Mesh.PRIMITIVE_LINES, material)
	for step: int in range(-4, 5):
		var coordinate := float(step) * 0.3
		mesh.surface_add_vertex(Vector3(coordinate, 0.005, -1.2))
		mesh.surface_add_vertex(Vector3(coordinate, 0.005, 1.2))
		mesh.surface_add_vertex(Vector3(-1.2, 0.005, coordinate))
		mesh.surface_add_vertex(Vector3(1.2, 0.005, coordinate))
	for segment: int in range(64):
		var angle_a := TAU * float(segment) / 64.0
		var angle_b := TAU * float(segment + 1) / 64.0
		mesh.surface_add_vertex(Vector3(cos(angle_a) * 0.86, 0.01, sin(angle_a) * 0.86))
		mesh.surface_add_vertex(Vector3(cos(angle_b) * 0.86, 0.01, sin(angle_b) * 0.86))
	mesh.surface_end()
	var grid := MeshInstance3D.new()
	grid.name = "HologramPlatform"
	grid.mesh = mesh
	_model_root.add_child(grid)


func _refresh_operations() -> void:
	var context := {"user_id": AppState.user_id(), "token": AppState.access_token()}
	NetworkManager.get_json_for_node(ApiRoutes.AUTH_ME, self, "_on_operations_me", context)


func _on_operations_me(me: Dictionary, context: Dictionary) -> void:
	if not _same_dashboard_session(int(context.user_id), str(context.token)):
		return
	if me.get("ok", false):
		AppState.consume_authenticated_me_response(me)
		_update_money_display()
	context = context.duplicate()
	context.me_ok = bool(me.get("ok", false))
	NetworkManager.get_json_for_node(ApiRoutes.CRAFT_QUEUE, self, "_on_operations_queue", context)


func _on_operations_queue(queue: Dictionary, context: Dictionary) -> void:
	if not _same_dashboard_session(int(context.user_id), str(context.token)):
		return
	var profile := AppState.user_data()
	var queue_text := str((queue.get("items", []) as Array).size()) if queue.get("ok", false) and queue.get("items", []) is Array else "—"
	_operations_label.text = "%s: %s  ·  %s: %s\n%s: %s" % [ExperienceWords.text("balance"), AppState.balance(), ExperienceWords.text("reserved_label"), str(profile.get("reserved", "—")), ExperienceWords.text("craft_queue"), queue_text]
	_connection_label.text = ExperienceWords.text("online") if bool(context.me_ok) else ExperienceWords.text("offline")
	_connection_label.add_theme_color_override("font_color", Experience.CYAN if bool(context.me_ok) else Palette.RED)
	var room_id: int = ExperienceWords.Language.remembered_room(int(context.user_id))
	if room_id > 0:
		context = context.duplicate()
		context.room_id = room_id
		NetworkManager.get_json_for_node(ApiRoutes.BATTLE_ROOM_EXECUTION % room_id, self, "_on_operations_execution", context)


func _on_operations_execution(execution: Dictionary, context: Dictionary) -> void:
	if _same_dashboard_session(int(context.user_id), str(context.token)) and execution.get("ok", false):
		_recent_label.text = "%s #%d · %s" % [ExperienceWords.text("replays"), int(context.room_id), str(execution.get("status", execution.get("execution_status", "—")))]


func _same_dashboard_session(user_id: int, token: String) -> bool:
	return is_inside_tree() and not is_queued_for_deletion() and AppState.user_id() == user_id and AppState.access_token() == token


func _render_hub_hero_presence() -> void:
	if _first_hero_card != null:
		_first_hero_card.visible = _roster.is_empty()
	if _primary_action != null:
		_primary_action.text = ExperienceWords.text("generation" if _roster.is_empty() else "arena") + "  →"
	if _command_note != null:
		_command_note.visible = not _roster.is_empty()


func _on_primary_action_pressed() -> void:
	if _roster.is_empty():
		_on_generate_pressed()
	else:
		_on_arena_pressed()


func _update_money_display() -> void:
	_money_label.text = "◈ %s" % AppState.balance()
	print("[PlayerHub] Money loaded: %s" % AppState.balance())


# ─── Heroes ──────────────────────────────────────────────────────────────

func _on_heroes_loaded(heroes: Array) -> void:
	print("[PlayerHub] Heroes loaded: %d" % heroes.size())
	_roster = heroes
	_render_hub_hero_presence()
	_refresh_roster_view()
	_select_active_hero(heroes)


func _on_hero_load_failed(error: String) -> void:
	print("[PlayerHub] Hero load failed: %s" % error)
	_roster_count.text = ExperienceWords.text("network_error")
	_roster_count.tooltip_text = error
	if _roster.is_empty():
		_show_empty_hero_state()


func _setup_roster_controls() -> void:
	var row := HBoxContainer.new()
	row.name = "RosterFilters"
	var parent: Node = _hero_strip_row.get_parent().get_parent()
	parent.add_child(row)
	parent.move_child(row, 1)
	_hero_search = LineEdit.new()
	_hero_search.name = "HeroSearch"
	_hero_search.placeholder_text = ExperienceWords.text("search_heroes")
	_hero_search.tooltip_text = ExperienceWords.text("search_heroes_hint")
	_hero_search.clear_button_enabled = true
	_hero_search.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	row.add_child(_hero_search)
	_available_only = CheckBox.new()
	_available_only.text = ExperienceWords.text("available")
	row.add_child(_available_only)
	_hero_sort = OptionButton.new()
	_hero_sort.add_item(ExperienceWords.text("name"))
	_hero_sort.add_item(ExperienceWords.text("generation_level"))
	_hero_sort.add_item("HP")
	_hero_sort.tooltip_text = ExperienceWords.text("sort_heroes")
	_hero_sort.fit_to_longest_item = false
	_hero_sort.custom_minimum_size.x = 120
	row.add_child(_hero_sort)
	_roster_count = Label.new()
	_roster_count.text = ExperienceWords.text("loading")
	row.add_child(_roster_count)
	var refresh := Button.new()
	refresh.text = "\u21bb"
	refresh.tooltip_text = ExperienceWords.text("refresh_heroes")
	refresh.custom_minimum_size = Vector2(44, 44)
	refresh.pressed.connect(HeroManager.load_heroes)
	row.add_child(refresh)
	_roster_filter_timer = Timer.new()
	_roster_filter_timer.one_shot = true
	_roster_filter_timer.wait_time = 0.15
	add_child(_roster_filter_timer)
	_roster_filter_timer.timeout.connect(_refresh_roster_view)
	_hero_search.text_changed.connect(func(_text: String) -> void: _roster_filter_timer.start())
	_available_only.toggled.connect(func(_pressed: bool) -> void: _refresh_roster_view())
	_hero_sort.item_selected.connect(func(_index: int) -> void: _refresh_roster_view())


func _refresh_roster_view() -> void:
	var visible_heroes: Array = HeroRosterQueryScript.select(_roster, _hero_search.text, _available_only.button_pressed, _hero_sort.selected)
	_roster_count.text = "%d / %d" % [visible_heroes.size(), _roster.size()]
	_roster_count.tooltip_text = ""
	_build_hero_strip(visible_heroes)


func _build_hero_strip(heroes: Array) -> void:
	HeroDockScript.render_into(
		_hero_strip_row,
		heroes,
		AppState.active_hero_id(),
		"PlayerHub",
		Callable(self, "_on_hero_strip_clicked"),
		_HERO_SLOT_MIN,
		true,
		ExperienceWords.text("no_heroes" if _roster.is_empty() else "no_matching_heroes")
	)
	for child: Node in _hero_strip_row.get_children():
		if child is Button and child.name.begins_with("HeroDockEmpty_"):
			child.text = ""
	return
	for child in _hero_strip_row.get_children():
		child.queue_free()

	if heroes.is_empty():
		var label := Label.new()
		label.text = "No heroes detected. Generate your first hero."
		label.add_theme_color_override("font_color", Palette.TEXT_MUTED)
		label.add_theme_font_size_override("font_size", 12)
		_hero_strip_row.add_child(label)
		return

	for hero: Dictionary in heroes:
		var btn := Button.new()
		var hero_name: String = str(hero.get("name", "Hero"))
		var hero_id: int = int(hero.get("id", 0))
		btn.text = hero_name
		btn.custom_minimum_size = Vector2(110, 56)
		btn.tooltip_text = "Select %s" % hero_name
		btn.set_meta("hero_id", hero_id)
		btn.pressed.connect(_on_hero_strip_clicked.bind(hero_id))
		_hero_strip_row.add_child(btn)

	var empty_count := maxi(0, _HERO_SLOT_MIN - heroes.size())
	for i in empty_count:
		var empty_btn := Button.new()
		empty_btn.text = "—"
		empty_btn.custom_minimum_size = Vector2(110, 56)
		empty_btn.disabled = true
		_hero_strip_row.add_child(empty_btn)


func _select_active_hero(heroes: Array) -> void:
	if heroes.is_empty():
		AppState.set_active_hero_id(0)
		_show_empty_hero_state()
		print("[PlayerHub] No heroes — empty state")
		return

	var current_id: int = AppState.active_hero_id()
	var found := false
	for hero: Dictionary in heroes:
		if int(hero.get("id", 0)) == current_id:
			found = true
			_update_hero_panels(hero)
			break

	if not found:
		var first_hero: Dictionary = heroes[0]
		_update_hero_panels(first_hero)
		print("[PlayerHub] Active hero chosen: id=%d (first available)" % int(first_hero.get("id", 0)))
	else:
		print("[PlayerHub] Active hero kept: id=%d" % current_id)


func _update_hero_panels(hero: Dictionary) -> void:
	var hero_id: int = int(hero.get("id", 0))
	AppState.set_active_hero_id(hero_id)
	if _hero_info_panel != null:
		_hero_info_panel.render(hero, {}, [], false)
	_load_hero_model(hero)
	if _preview_caption != null:
		_preview_caption.text = str(hero.get("name", ""))
	_highlight_strip_button(hero_id)
	print("[PlayerHub] Hero panels updated: %s (id=%d)" % [str(hero.get("name", "")), hero_id])
	EventBus.hero_selected.emit(hero)
	return



func _show_empty_hero_state() -> void:
	if _hero_info_panel != null:
		_hero_info_panel.clear()
	if is_instance_valid(_hero_model_instance):
		_hero_model_instance.visible = false
	if _preview_caption != null:
		_preview_caption.text = ExperienceWords.text("no_heroes")
	return
	for label: Label in [
		_hero_name_label, _hero_role_label, _hero_condition_label,
		_hero_hp_label, _hero_gen_label, _hero_coherence_label, _hero_stability_label,
	]:
		label.visible = false

	_empty_hero_label.visible = true
	_empty_hero_label.text = "No hero selected"

	_detail_name_label.text = "—"
	_wins_losses_label.text = "W: — / L: —"
	_gen_level_detail.text = "Gen Level: —"

	for label: Label in [
		_health_label, _stamina_label, _defense_label, _speed_label,
		_agility_label, _vision_label, _luck_label, _willpower_label,
	]:
		label.text = label.text.split(":")[0] + ": —"

	_empty_stats_label.visible = true
	_empty_stats_label.text = "No combat data available"


func _highlight_strip_button(active_id: int) -> void:
	HeroDockScript.refresh_active(_hero_strip_row, active_id)
	return
	for child in _hero_strip_row.get_children():
		if child is Button and not child.disabled:
			var is_active := child.has_meta("hero_id") and int(child.get_meta("hero_id")) == active_id
			if is_active:
				child.add_theme_stylebox_override("normal", ThemeController.cta_btn_sb())
				child.add_theme_color_override("font_color", Palette.GOLD)
			else:
				child.remove_theme_stylebox_override("normal")
				child.remove_theme_color_override("font_color")


func _on_hero_strip_clicked(hero_id: int) -> void:
	print("[PlayerHub] Hero button clicked: id=%d" % hero_id)
	var hero := HeroManager.find_hero(hero_id)
	if not hero.is_empty():
		_update_hero_panels(hero)


# ─── Chat ────────────────────────────────────────────────────────────────

func _on_settings_pressed() -> void:
	print("[PlayerHub] Navigation: Settings")
	UIManager.navigate_to("Settings")


func _on_auction_pressed() -> void:
	print("[PlayerHub] Navigation: Auction")
	UIManager.navigate_to("Auction")


func _on_generate_pressed() -> void:
	print("[PlayerHub] Navigation: Generate")
	UIManager.navigate_to("Generate")


func _on_arena_pressed() -> void:
	print("[PlayerHub] Navigation: Arena")
	UIManager.navigate_to("Arena")


func _on_hero_pressed() -> void:
	print("[PlayerHub] Navigation: Hero")
	UIManager.navigate_to("HeroDetail")


func _on_warehouse_pressed() -> void:
	print("[PlayerHub] Navigation: Warehouse")
	UIManager.navigate_to("Warehouse")


func _on_logout_pressed() -> void:
	print("[PlayerHub] Logout requested")
	ChatManager.disconnect_current()
	EventBus.logout_requested.emit()


func _exit_tree() -> void:
	_set_preview_camera_current(false)
	if HeroManager.heroes_loaded.is_connected(_on_heroes_loaded):
		HeroManager.heroes_loaded.disconnect(_on_heroes_loaded)
	if HeroManager.hero_load_failed.is_connected(_on_hero_load_failed):
		HeroManager.hero_load_failed.disconnect(_on_hero_load_failed)


func _set_preview_camera_current(enabled: bool) -> void:
	if _preview_camera != null and is_instance_valid(_preview_camera):
		_preview_camera.current = enabled
