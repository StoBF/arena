extends Control

@onready var _title: Label = %Title
@onready var _hero_btn: Button = %HeroBtn
@onready var _back_btn: Button = %BackBtn
@onready var _deleted_list: ItemList = %DeletedList
@onready var _status: Label = %StatusLabel
@onready var _refresh_btn: Button = %RefreshBtn
@onready var _restore_btn: Button = %RestoreBtn

var _deleted_items: Array[Dictionary] = []


func _as_dict(value: Variant) -> Dictionary:
	if value is Dictionary:
		return value
	return {}


func _ready() -> void:
	theme = ThemeController.grid_theme
	_apply_theme()
	_connect_pressed_handlers()
	await _load_deleted()
	print("[DeletedHeroes] Ready")


func _connect_pressed_handlers() -> void:
	_hero_btn.pressed.connect(_on_hero_pressed)
	_back_btn.pressed.connect(_on_back_pressed)
	_refresh_btn.pressed.connect(_on_refresh_pressed)
	_restore_btn.pressed.connect(_on_restore_pressed)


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
	_status.text = "Loading deleted heroes..."
	_deleted_list.clear()

	var result: Dictionary = await NetworkManager.get_json(ApiRoutes.HERO_DELETED + "?limit=100&offset=0")
	if not result.get("ok", false):
		_status.text = str(result.get("error", "Failed to load deleted heroes."))
		_status.add_theme_color_override("font_color", Palette.TEXT_DANGER)
		return

	_deleted_items.clear()
	var items_v: Variant = result.get("items", [])
	if items_v is Array:
		for hero_v: Variant in items_v:
			_deleted_items.append(_as_dict(hero_v))

	for hero: Dictionary in _deleted_items:
		var remain_s: String = ""
		if hero.has("remaining_seconds"):
			var sec: int = int(hero.get("remaining_seconds", 0))
			var hrs: int = sec / 3600
			remain_s = " | %dh remaining" % hrs
		_deleted_list.add_item("%s (Gen %d)%s" % [
			str(hero.get("name", "Unknown")),
			int(hero.get("hero_generation_level", 1)),
			remain_s,
		])

	_status.text = "Loaded %d deleted heroes." % _deleted_items.size()
	_status.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)


func _on_restore_pressed() -> void:
	var selected: PackedInt32Array = _deleted_list.get_selected_items()
	if selected.is_empty():
		_status.text = "Select a hero to restore."
		_status.add_theme_color_override("font_color", Palette.TEXT_DANGER)
		return

	var idx: int = int(selected[0])
	var hero: Dictionary = _deleted_items[idx]
	var hero_id: int = int(hero.get("id", 0))
	if hero_id <= 0:
		return

	_status.text = "Restoring hero..."
	var result: Dictionary = await NetworkManager.post_json(ApiRoutes.HERO_RESTORE % hero_id, {})
	if result.get("ok", false):
		_status.text = "Hero restored successfully."
		_status.add_theme_color_override("font_color", Palette.TEXT_SUCCESS)
		await _load_deleted()
	else:
		_status.text = str(result.get("error", "Restore failed."))
		_status.add_theme_color_override("font_color", Palette.TEXT_DANGER)


func _on_refresh_pressed() -> void:
	await _load_deleted()


func _on_hero_pressed() -> void:
	UIManager.navigate_to("Hero")


func _on_back_pressed() -> void:
	UIManager.navigate_to("Hero")
