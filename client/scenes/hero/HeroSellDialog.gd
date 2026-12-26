extends Control

signal listed_success
signal cancelled

@onready var _title: Label = %Title
@onready var _hero_name: Label = %HeroName
@onready var _starting_field: LineEdit = %StartingBidField
@onready var _buyout_field: LineEdit = %BuyoutField
@onready var _status: Label = %StatusLabel
@onready var _list_btn: Button = %ListButton
@onready var _cancel_btn: Button = %CancelButton

var _hero_id: int = 0
var _hero_display_name: String = "—"


func _ready() -> void:
	theme = ThemeController.grid_theme
	_apply_theme()


func _apply_theme() -> void:
	_title.add_theme_color_override("font_color", Palette.CYAN)
	_title.add_theme_font_size_override("font_size", 14)
	_hero_name.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)
	_status.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)
	_list_btn.add_theme_stylebox_override("normal", ThemeController.cta_btn_sb())
	_list_btn.add_theme_color_override("font_color", Palette.GOLD)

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


func open_for_hero(hero_id: int, hero_name: String) -> void:
	_hero_id = hero_id
	_hero_display_name = hero_name
	_hero_name.text = "Hero: %s" % hero_name
	_starting_field.text = ""
	_buyout_field.text = ""
	_status.text = ""
	visible = true
	print("[HeroSellDialog] Sell flow opened hero_id=%d name=%s" % [hero_id, hero_name])


func _on_list_pressed() -> void:
	if _hero_id <= 0:
		_status.text = "No hero selected."
		_status.add_theme_color_override("font_color", Palette.TEXT_DANGER)
		return

	var starting_s := _starting_field.text.strip_edges()
	if not starting_s.is_valid_float():
		_status.text = "Starting bid must be numeric."
		_status.add_theme_color_override("font_color", Palette.TEXT_DANGER)
		return

	var starting := float(starting_s)
	if starting <= 0.0:
		_status.text = "Starting bid must be greater than 0."
		_status.add_theme_color_override("font_color", Palette.TEXT_DANGER)
		return

	var payload := {
		"hero_id": _hero_id,
		"starting_price": starting,
		"duration": 24,
	}

	var buyout_s := _buyout_field.text.strip_edges()
	if buyout_s != "":
		if not buyout_s.is_valid_float():
			_status.text = "Buyout must be numeric."
			_status.add_theme_color_override("font_color", Palette.TEXT_DANGER)
			return
		var buyout := float(buyout_s)
		if buyout < starting:
			_status.text = "Buyout must be >= starting bid."
			_status.add_theme_color_override("font_color", Palette.TEXT_DANGER)
			return
		payload["buyout_price"] = buyout

	_status.text = "Submitting lot..."
	_status.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)
	_set_loading(true)
	print("[HeroSellDialog] Auction listing submitted hero_id=%d" % _hero_id)

	var result: Dictionary = await NetworkManager.post_json(ApiRoutes.AUCTION_LOTS, payload)
	_set_loading(false)

	if result.get("ok", false):
		_status.text = "Listed on auction successfully."
		_status.add_theme_color_override("font_color", Palette.TEXT_SUCCESS)
		print("[HeroSellDialog] Auction listing success hero_id=%d" % _hero_id)
		listed_success.emit()
		visible = false
	else:
		var err := str(result.get("error", "Failed to list hero on auction."))
		_status.text = err
		_status.add_theme_color_override("font_color", Palette.TEXT_DANGER)
		print("[HeroSellDialog] Auction listing failure hero_id=%d error=%s" % [_hero_id, err])


func _set_loading(loading: bool) -> void:
	_list_btn.disabled = loading
	_cancel_btn.disabled = loading
	_starting_field.editable = not loading
	_buyout_field.editable = not loading
	_list_btn.text = "Listing..." if loading else "List on Auction"


func _on_cancel_pressed() -> void:
	print("[HeroSellDialog] Sell flow cancelled")
	visible = false
	cancelled.emit()
