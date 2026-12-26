extends Control
const ExperienceWords := preload("res://scripts/ui/experience/ExperienceText.gd")
const Words := preload("res://scripts/arena/ArenaText.gd")

@onready var _title: Label = %Title
@onready var _hero_btn: Button = %HeroBtn
@onready var _back_btn: Button = %BackBtn
@onready var _deleted_list: ItemList = %DeletedList
@onready var _status: Label = %StatusLabel
@onready var _refresh_btn: Button = %RefreshBtn
@onready var _restore_btn: Button = %RestoreBtn

const HeroInfoPanelScript := preload("res://scripts/ui/components/HeroInfoPanel.gd")

var _restore_pending := false
var _list_revision := 0
var _deleted_preview: Node3D

var _deleted_items: Array[Dictionary] = []
var _deleted_hero_info_panel: HeroInfoPanel = null


func _as_dict(value: Variant) -> Dictionary:
	if value is Dictionary:
		return value
	return {}


func _ready() -> void:
	theme = ThemeController.grid_theme
	_apply_theme()
	_title.text = Words.text("deleted_title")
	_restore_btn.text = Words.text("deleted_restore")
	_refresh_btn.text = Words.text("deleted_refresh")
	_back_btn.text = Words.text("deleted_back")
	_hero_btn.text = Words.text("deleted_back")
	_restore_btn.disabled = true
	$MainVBox/ContentPanel/ContentMargin/ContentVBox/Hint.text = Words.text("deleted_hint")
	_setup_canonical_deleted_hero_panel()
	_connect_pressed_handlers()
	await _load_deleted()
	print("[DeletedHeroes] canonical hero layout applied")
	print("[DeletedHeroes] Ready")


func _connect_pressed_handlers() -> void:
	_hero_btn.pressed.connect(_on_hero_pressed)
	_back_btn.pressed.connect(_on_back_pressed)
	_refresh_btn.pressed.connect(_on_refresh_pressed)
	_restore_btn.pressed.connect(_on_restore_pressed)
	_deleted_list.item_selected.connect(_on_deleted_selected)


func _setup_canonical_deleted_hero_panel() -> void:
	var box: VBoxContainer = $MainVBox/ContentPanel/ContentMargin/ContentVBox as VBoxContainer
	if box == null:
		return

	var row := HBoxContainer.new()
	row.name = "DeletedHeroWorkspace"
	row.custom_minimum_size.y = 360
	row.add_theme_constant_override("separation", 8)
	row.size_flags_vertical = Control.SIZE_EXPAND_FILL
	box.add_child(row)
	box.move_child(row, 1)
	_deleted_list.reparent(row)
	row.move_child(_deleted_list, 0)
	_deleted_list.custom_minimum_size = Vector2(230, 160)
	_deleted_list.size_flags_horizontal = Control.SIZE_FILL
	_deleted_list.size_flags_vertical = Control.SIZE_EXPAND_FILL
	var host := SubViewportContainer.new()
	host.name = "DeletedHeroPreview"
	host.custom_minimum_size = Vector2(240, 360)
	host.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	host.stretch = true
	host.mouse_filter = Control.MOUSE_FILTER_IGNORE
	row.add_child(host)
	var viewport := SubViewport.new()
	viewport.own_world_3d = true
	viewport.transparent_bg = true
	host.add_child(viewport)
	var camera := Camera3D.new()
	camera.fov = 32
	viewport.add_child(camera)
	camera.look_at_from_position(Vector3(0, 1.3, 4), Vector3(0, 1, 0), Vector3.UP)
	camera.current = true
	var light := DirectionalLight3D.new()
	light.rotation_degrees = Vector3(-40,-25,0)
	light.light_energy = 1.5
	viewport.add_child(light)
	_deleted_preview = preload("res://scenes/presentation/Hero3D.tscn").instantiate()
	viewport.add_child(_deleted_preview)
	_deleted_preview.hide()
	_deleted_hero_info_panel = HeroInfoPanelScript.new() as HeroInfoPanel
	_deleted_hero_info_panel.name = "DeletedHeroInfoPanel"
	_deleted_hero_info_panel.source_scene = "DeletedHeroes"
	_deleted_hero_info_panel.custom_minimum_size = Vector2(420, 306)
	_deleted_hero_info_panel.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_deleted_hero_info_panel.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	row.add_child(_deleted_hero_info_panel)
	_deleted_hero_info_panel.clear()



func _apply_theme() -> void:
	_title.add_theme_color_override("font_color", Palette.CYAN)
	_title.add_theme_font_size_override("font_size", 14)
	_restore_btn.add_theme_stylebox_override("normal", ThemeController.cta_btn_sb())
	_restore_btn.add_theme_color_override("font_color", Palette.GOLD)
	_status.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)

	for panel: PanelContainer in [$MainVBox/TopBar, $MainVBox/ContentPanel]:
		var sb := StyleBoxFlat.new()
		sb.bg_color = Palette.PANEL_BG
		sb.set_border_width_all(1)
		sb.border_color = Palette.BORDER_DIM
		sb.corner_radius_top_left = 0
		sb.corner_radius_top_right = 4
		sb.corner_radius_bottom_left = 4
		sb.corner_radius_bottom_right = 0
		panel.add_theme_stylebox_override("panel", sb)


func _load_deleted() -> void:
	_list_revision += 1
	var revision: int = _list_revision
	var epoch: int = AppState.session_epoch()
	_status.text = Words.text("deleted_loading")

	var result: Dictionary = await NetworkManager.get_json(ApiRoutes.HERO_DELETED + "?limit=100&offset=0")
	if not is_inside_tree() or epoch != AppState.session_epoch() or revision != _list_revision:
		return
	if not result.get("ok", false):
		_status.text = str(result.get("error", ExperienceWords.text("deleted_load_failed")))
		_status.add_theme_color_override("font_color", Palette.TEXT_DANGER)
		return

	_deleted_list.clear()
	_deleted_items.clear()
	_deleted_preview.hide()
	_restore_btn.disabled = true
	var items_v: Variant = result.get("items", [])
	if items_v is Array:
		for hero_v: Variant in items_v:
			_deleted_items.append(_as_dict(hero_v))

	for hero: Dictionary in _deleted_items:
		var remain_s: String = ""
		if hero.has("remaining_seconds"):
			var sec: int = int(hero.get("remaining_seconds", 0))
			var hrs: int = sec / 3600
			remain_s = " | " + Words.text("deleted_remaining", {"hours": str(hrs)})
		_deleted_list.add_item("%s (Gen %d)%s" % [
			str(hero.get("name", "Unknown")),
			int(hero.get("hero_generation_level", 1)),
			remain_s,
		])

	_status.text = Words.text("deleted_loaded", {"count": str(_deleted_items.size())})
	_status.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)
	if _deleted_hero_info_panel != null:
		_deleted_hero_info_panel.clear()
	if not _deleted_items.is_empty():
		_deleted_list.select(0)
		_on_deleted_selected(0)


func _on_deleted_selected(index: int) -> void:
	if index < 0 or index >= _deleted_items.size():
		return
	var hero: Dictionary = _deleted_items[index]
	var extra: Array[String] = []
	for key in ["deleted_at", "expires_at", "remaining_seconds"]:
		if hero.has(key):
			extra.append("%s: %s" % [Words.text("deleted_" + str(key)), str(hero.get(key))])
	if _deleted_hero_info_panel != null:
		_deleted_hero_info_panel.render(hero, {}, extra)
	_deleted_preview.show()
	_deleted_preview.call("configure_from_hero", hero)
	_deleted_preview.call("set_preview_pose")
	_restore_btn.disabled = _restore_pending or int(hero.get("remaining_seconds", 0)) <= 0


func _on_restore_pressed() -> void:
	if _restore_pending:
		return
	var selected: PackedInt32Array = _deleted_list.get_selected_items()
	if selected.is_empty():
		_status.text = ExperienceWords.text("deleted_select_hero")
		_status.add_theme_color_override("font_color", Palette.TEXT_DANGER)
		return

	var idx: int = int(selected[0])
	var hero: Dictionary = _deleted_items[idx]
	var hero_id: int = int(hero.get("id", 0))
	if hero_id <= 0:
		return

	var epoch: int = AppState.session_epoch()
	_list_revision += 1
	_restore_pending = true
	_restore_btn.disabled = true
	_status.text = Words.text("deleted_restoring")
	var endpoint := ApiRoutes.HERO_RESTORE % hero_id
	var owner_epoch := int(hero.get("owner_epoch", 0))
	if owner_epoch > 1:
		endpoint += "?expected_owner_epoch=%d" % owner_epoch
	var intent := preload("res://scripts/generation/GenerationOperation.gd").new_operation_id()
	var result: Dictionary = await NetworkManager.post_json(endpoint, {}, PackedStringArray(["Idempotency-Key: " + intent]))
	if not is_inside_tree() or epoch != AppState.session_epoch():
		return
	if not result.get("ok", false) and (int(result.get("_status_code", 0)) == 0 or int(result.get("_status_code", 0)) >= 500 or bool(result.get("_auth_recovered", false))):
		var current: Dictionary = await NetworkManager.get_json(ApiRoutes.HEROES_BY_ID % hero_id)
		if current.get("ok", false) and not bool(current.get("is_deleted", false)):
			result = current
	if not is_inside_tree() or epoch != AppState.session_epoch():
		return
	_restore_pending = false
	_restore_btn.disabled = false
	if result.get("ok", false):
		HeroManager.apply_restored_hero(result)
		_status.text = Words.text("deleted_restored")
		_status.add_theme_color_override("font_color", Palette.TEXT_SUCCESS)
		await _load_deleted()
	else:
		_status.text = str(result.get("error", ExperienceWords.text("deleted_restore_failed")))
		_status.add_theme_color_override("font_color", Palette.TEXT_DANGER)


func _on_refresh_pressed() -> void:
	await _load_deleted()


func _on_hero_pressed() -> void:
	UIManager.navigate_to("Hero")


func _on_back_pressed() -> void:
	UIManager.navigate_to("Hero")
