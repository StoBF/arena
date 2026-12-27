extends Control

signal listed_success
signal cancelled

const HeroInfoPanelScript := preload("res://scripts/ui/components/HeroInfoPanel.gd")

@onready var _title: Label = %Title
@onready var _hero_name: Label = %HeroName
@onready var _starting_field: LineEdit = %StartingBidField
@onready var _buyout_field: LineEdit = %BuyoutField
@onready var _status: Label = %StatusLabel
@onready var _list_btn: Button = %ListButton
@onready var _cancel_btn: Button = %CancelButton

var _hero_id: int = 0
var _owner_epoch: int = 0
var _hero_info_panel: HeroInfoPanel = null
var _hero_display_name: String = "—"
var _listing_pending := false
const Market := preload("res://scenes/auction/AuctionScene.gd")
const Operation := preload("res://scripts/auction/MarketOperation.gd")
const Words := preload("res://scripts/ui/experience/ExperienceText.gd")
const EquipmentPresentation := preload("res://scripts/warehouse/EquipmentPresentation.gd")
var _operation_store := Operation.new()
var _pending_operation: Dictionary = {}
var _last_listing: Dictionary = {}
var _kind := "hero"
var _physical_item: Dictionary = {}
var _view_revision := 0
var _retry_allowed := false
var _storage_ok := true
var _reconcile_button: Button
var _rules_label: Label



func _ready() -> void:
	theme = ThemeController.grid_theme
	_apply_theme()
	_setup_hero_info_panel()
	_title.text = Words.text("market_list_hero")
	_list_btn.text = Words.text("market_list")
	_cancel_btn.text = Words.text("cancel")
	$CenterContainer/Panel/Margin/VBox/StartLabel.text = Words.text("market_start")
	$CenterContainer/Panel/Margin/VBox/BuyoutLabel.text = Words.text("market_buyout")
	_rules_label = Label.new()
	_rules_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_rules_label.add_theme_font_size_override("font_size", 11)
	_rules_label.text = Words.text("market_rules")
	$CenterContainer/Panel/Margin/VBox.add_child(_rules_label)
	_reconcile_button = Button.new()
	_reconcile_button.name = "ReconcileMarketListingButton"
	_reconcile_button.text = Words.text("market_reconcile")
	_reconcile_button.pressed.connect(_on_reconcile_pressed)
	$CenterContainer/Panel/Margin/VBox.add_child(_reconcile_button)
	_reconcile_button.hide()
	_status.max_lines_visible = 2
	_status.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS


func _setup_hero_info_panel() -> void:
	var box: VBoxContainer = $CenterContainer/Panel/Margin/VBox as VBoxContainer
	if box == null:
		return
	_hero_info_panel = HeroInfoPanelScript.new() as HeroInfoPanel
	_hero_info_panel.name = "SellHeroInfoPanel"
	_hero_info_panel.source_scene = "HeroSellDialog"
	_hero_info_panel.visible = false
	_hero_info_panel.custom_minimum_size.y = 150
	box.add_child(_hero_info_panel)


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
	_view_revision += 1
	_kind = "hero"
	_physical_item.clear()
	_last_listing.clear()
	_hero_id = hero_id
	_owner_epoch = int(HeroManager.find_hero(hero_id).get("owner_epoch", 0))
	_hero_display_name = hero_name
	_hero_name.text = "Hero: %s" % hero_name
	if _hero_info_panel != null:
		_hero_info_panel.visible = false
	_starting_field.text = ""
	_buyout_field.text = ""
	_status.text = ""
	_title.text = Words.text("market_list_hero")
	visible = true
	_restore_pending()
	print("[HeroSellDialog] Sell flow opened hero_id=%d name=%s" % [hero_id, hero_name])


func open_for_hero_details(hero: Dictionary) -> void:
	var hero_id: int = HeroInfoPanel.safe_int_value(hero.get("id", hero.get("hero_id", 0)), 0)
	var hero_name: String = HeroInfoPanel.display_text(hero.get("name", hero.get("display_name", "Hero")), "Hero")
	open_for_hero(hero_id, hero_name)
	_owner_epoch = int(hero.get("owner_epoch", _owner_epoch))
	if _hero_info_panel != null:
		_hero_info_panel.visible = true
		_hero_info_panel.render(hero, {}, [], false)
	print("[HeroSellDialog] canonical hero layout applied")


func open_for_item(item: Dictionary) -> void:
	open_for_hero(0, "")
	_kind = "item"
	_physical_item = item.duplicate(true)
	_hero_id = int(item.get("id", 0))
	var template: Dictionary = item.get("template", {})
	_title.text = Words.text("market_list_item")
	_hero_name.text = "%s | #%d | %s\n%s" % [EquipmentPresentation.name(template), _hero_id, Words.text("market_physical_quantity") % [int(template.get("id", item.get("template_item_id", 0))), int(item.get("stack_qty", 1)), str(template.get("type", ""))], EquipmentPresentation.modifiers(template)]
	_hero_name.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_restore_pending()


func _listing_context() -> Dictionary:
	return {"user": AppState.user_id(), "token": str(AppState.session_epoch()), "origin": _market_origin(), "revision": _view_revision, "kind": _kind, "asset": _hero_id}


func _same_listing_context(context: Dictionary) -> bool:
	return is_inside_tree() and not is_queued_for_deletion() and context == _listing_context()


func _release_stale_listing_context(context: Dictionary) -> void:
	if is_inside_tree() and not is_queued_for_deletion() and int(context.revision) == _view_revision:
		_view_revision += 1
		_hero_id = 0
		_physical_item.clear()
		_hero_name.text = Words.text("market_pending")
		if _hero_info_panel != null:
			_hero_info_panel.hide()
		_restore_pending()


func _market_origin() -> String:
	return ServerConfig.base_url()


func _market_get(endpoint: String, headers: PackedStringArray = PackedStringArray()) -> Dictionary:
	return await NetworkManager.get_json(endpoint, headers)


func _market_post(endpoint: String, payload: Dictionary, headers: PackedStringArray) -> Dictionary:
	return await NetworkManager.post_json(endpoint, payload, headers)


func _restore_pending() -> void:
	var saved := _operation_store.load_pending(_market_origin(), AppState.user_id())
	_storage_ok = bool(saved.get("ok", false))
	_pending_operation = saved.get("pending", {})
	_retry_allowed = false
	_listing_pending = false
	if not _storage_ok:
		_status.text = Words.text("market_storage_error")
	elif not _pending_operation.is_empty():
		_status.text = Words.text("market_pending")
	_sync_listing_controls()


func _sync_listing_controls() -> void:
	var unresolved := not _pending_operation.is_empty()
	var own_intent := unresolved and str(_pending_operation.get("action")) == "list" and str(_pending_operation.get("kind")) == _kind and int(_pending_operation.get("asset_id")) == _hero_id
	_list_btn.disabled = _listing_pending or not _storage_ok or _hero_id <= 0 or (unresolved and (not own_intent or not _retry_allowed))
	_list_btn.text = Words.text("market_retry" if unresolved else "market_list")
	_cancel_btn.disabled = _listing_pending
	_starting_field.editable = not unresolved and not _listing_pending and _storage_ok
	_buyout_field.editable = _starting_field.editable
	_reconcile_button.visible = unresolved
	_reconcile_button.disabled = _listing_pending
	_status.tooltip_text = _status.text


func _on_list_pressed() -> void:
	if _listing_pending or not _storage_ok:
		return
	if not _pending_operation.is_empty():
		if _retry_allowed and str(_pending_operation.get("action")) == "list" and str(_pending_operation.get("kind")) == _kind and int(_pending_operation.get("asset_id")) == _hero_id:
			await _submit_saved_listing()
		return
	var starting_s := _starting_field.text.strip_edges()
	var buyout_s := _buyout_field.text.strip_edges()
	if _hero_id <= 0 or not Operation.positive_money(starting_s) or (not buyout_s.is_empty() and not Operation.positive_money(buyout_s)):
		_status.text = Words.text("market_money_invalid")
		return
	if not buyout_s.is_empty() and Market._decimal_less(buyout_s, starting_s):
		_status.text = Words.text("market_buyout_invalid")
		return
	var payload := {"duration": 24}
	payload["hero_id" if _kind == "hero" else "item_instance_id"] = _hero_id
	if _kind == "hero" and _owner_epoch > 1:
		payload["expected_owner_epoch"] = _owner_epoch
	payload["starting_price" if _kind == "hero" else "start_price"] = starting_s
	if not buyout_s.is_empty():
		payload.buyout_price = buyout_s
	if _kind == "item":
		var template: Dictionary = _physical_item.get("template", {})
		if not str(template.get("type", "")).to_lower() in ["equipment", "artifact", "material"] or int(_physical_item.get("owner_user_id", 0)) != AppState.user_id() or str(_physical_item.get("location_type", "")) != "WAREHOUSE" or int(_physical_item.get("version", 0)) <= 0:
			_status.text = Words.text("equipment_not_available")
			return
		if int(_physical_item.get("stack_qty", 1)) != 1:
			_status.text = Words.text("market_whole_instance_only")
			return
		payload.expected_version = int(_physical_item.version)
		payload.quantity = 1
	var intent := {"action": "list", "kind": _kind, "asset_id": _hero_id, "endpoint": ApiRoutes.AUCTION_LOTS if _kind == "hero" else ApiRoutes.AUCTIONS, "payload": payload}
	var begun := _operation_store.begin(_market_origin(), AppState.user_id(), intent)
	if not begun.get("ok", false):
		_storage_ok = false
		_status.text = Words.text("market_storage_error")
		_sync_listing_controls()
		return
	_pending_operation = begun.pending
	if not begun.get("created", false):
		_status.text = Words.text("market_pending")
		_sync_listing_controls()
		return
	await _submit_saved_listing()


func _submit_saved_listing() -> void:
	_listing_pending = true
	_sync_listing_controls()
	_status.text = Words.text("market_listing")
	var context := _listing_context()
	var command := _pending_operation.duplicate(true)
	var result: Dictionary = await _market_post(str(command.endpoint), command.payload, PackedStringArray(["Idempotency-Key: " + str(command.operation_id)]))
	if not _same_listing_context(context):
		_release_stale_listing_context(context)
		return
	if result.get("ok", false):
		await _resolve_listing(result)
		return
	# A lost response can follow a committed listing; reconcile before rejection.
	var checked := await Operation.reconcile(_market_get, command, int(context.user))
	if not _same_listing_context(context):
		_release_stale_listing_context(context)
		return
	_listing_pending = false
	if checked.get("resolved", false) and checked.get("acknowledge", false):
		await _resolve_listing(checked.row)
	elif Operation.definitive_rejection(result) and checked.get("rejection_can_ack", false):
		if _operation_store.acknowledge(str(context.origin), int(context.user), str(command.operation_id)):
			_pending_operation.clear()
		_status.text = str(result.get("error", Words.text("market_rejected")))
	else:
		# Also after "too many attempts": the command stays saved for the player's own retry.
		_retry_allowed = bool(checked.get("retry_allowed", false))
		var limited := Words.limit_notice(result)
		_status.text = limited if not limited.is_empty() else Words.text("market_" + str(checked.get("state", "check_status")))
	_sync_listing_controls()


func _on_reconcile_pressed() -> void:
	if _listing_pending or _pending_operation.is_empty():
		return
	_listing_pending = true
	_sync_listing_controls()
	var context := _listing_context()
	var command := _pending_operation.duplicate(true)
	var checked := await Operation.reconcile(_market_get, command, int(context.user))
	if not _same_listing_context(context):
		_release_stale_listing_context(context)
		return
	_listing_pending = false
	if checked.get("resolved", false) and checked.get("acknowledge", false):
		if str(command.action) == "list":
			await _resolve_listing(checked.row)
		else:
			_operation_store.acknowledge(str(context.origin), int(context.user), str(command.operation_id))
			_restore_pending()
	else:
		_retry_allowed = bool(checked.get("retry_allowed", false))
		_status.text = Words.text("market_" + str(checked.get("state", "check_status")))
	_sync_listing_controls()


func _resolve_listing(result: Dictionary) -> void:
	var command := _pending_operation.duplicate(true)
	if int(result.get("id", 0)) <= 0 or int(result.get("seller_id", 0)) != AppState.user_id() or int(result.get("hero_id" if command.get("kind") == "hero" else "item_instance_id", 0)) != int(command.get("asset_id", -1)) or not _operation_store.remember(_market_origin(), AppState.user_id(), str(command.kind), int(result.id)) or not _operation_store.acknowledge(_market_origin(), AppState.user_id(), str(command.get("operation_id", ""))):
		_status.text = Words.text("market_pending")
		_listing_pending = false
		_sync_listing_controls()
		return
	_last_listing = result.duplicate(true)
	_pending_operation.clear()
	_listing_pending = false
	_status.text = Words.text("market_listed") % int(result.id)
	_sync_listing_controls()
	listed_success.emit()
	visible = false


static func _valid_money(value: String) -> bool:
	var expression := RegEx.new()
	expression.compile("^[0-9]+(\\.[0-9]{1,2})?$")
	return Operation.valid_money(value)


func _set_loading(loading: bool) -> void:
	_list_btn.disabled = loading
	_cancel_btn.disabled = loading
	_starting_field.editable = not loading
	_buyout_field.editable = not loading
	_list_btn.text = "Listing..." if loading else "List on Auction"


func _on_cancel_pressed() -> void:
	_view_revision += 1
	print("[HeroSellDialog] Sell flow cancelled")
	visible = false
	cancelled.emit()
