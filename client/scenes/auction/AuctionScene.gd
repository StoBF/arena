extends Control
const Stats := preload("res://scripts/ui/components/StatPresentation.gd")
const Experience := preload("res://scripts/ui/experience/ExperienceStyle.gd")
const ExperienceWords := preload("res://scripts/ui/experience/ExperienceText.gd")
const Operation := preload("res://scripts/auction/MarketOperation.gd")
const EquipmentPresentation := preload("res://scripts/warehouse/EquipmentPresentation.gd")
var _transaction_dialog: ConfirmationDialog
var _confirmed_transaction: Dictionary = {}
var _lot_profile_content: VBoxContainer

enum AuctionTab { HERO, EQUIPMENT, ARTIFACTS, RESOURCES }

@onready var _settings_btn: Button = %SettingsBtn
@onready var _auction_btn: Button = %AuctionBtn
@onready var _generate_btn: Button = %GenerateBtn
@onready var _arena_btn: Button = %ArenaBtn
@onready var _hero_btn: Button = %HeroBtn
@onready var _warehouse_btn: Button = %WarehouseBtn
@onready var _money_label: Label = %MoneyLabel
@onready var _logout_btn: Button = %LogoutBtn
@onready var _exit_btn: Button = %ExitBtn

@onready var _hero_tab_btn: Button = %HeroTabBtn
@onready var _equipment_tab_btn: Button = %EquipmentTabBtn
@onready var _artifacts_tab_btn: Button = %ArtifactsTabBtn
@onready var _resources_tab_btn: Button = %ResourcesTabBtn
@onready var _filter_option: OptionButton = %FilterByTypeOption
@onready var _sort_price_btn: Button = %SortPriceBtn
@onready var _sort_gen_btn: Button = %SortGenBtn
@onready var _header_label: Label = %HeaderLabel
@onready var _lots_list: ItemList = %LotsItemList
@onready var _status_label: Label = %StatusLabel

@onready var _back_btn: Button = %BackBtn
@onready var _selected_title: Label = %SelectedTitle
@onready var _selected_detail: Label = %SelectedDetailLabel
@onready var _bid_amount_field: LineEdit = %BidAmountField
@onready var _buyout_btn: Button = %BuyoutBtn
@onready var _bid_btn: Button = %BidBtn


@onready var _hero_strip_row: HBoxContainer = %HeroStripRow
@onready var _empty_strip_label: Label = %EmptyStripLabel

const HeroDockScript := preload("res://scripts/ui/components/HeroDock.gd")
const HeroInfoPanelScript := preload("res://scripts/ui/components/HeroInfoPanel.gd")
const _HERO_SLOT_MIN := 5
const _DEFAULT_PAGE_QUERY := "?limit=100&offset=0"

var _current_tab: AuctionTab = AuctionTab.HERO
var _price_sort_asc: bool = true
var _gen_sort_asc: bool = true

var _hero_lots_raw: Array[Dictionary] = []
var _item_auctions_raw: Array[Dictionary] = []
var _rendered_rows: Array[Dictionary] = []
var _selected_row: Dictionary = {}
var _filter_values: Array[String] = []
var _selected_hero_info_panel: HeroInfoPanel = null
var _auction_command_pending: bool = false
var _auction_command_keys: Dictionary = {}
var _operation_store := Operation.new()
var _pending_operation: Dictionary = {}
var _last_market_operation: Dictionary = {}
var _market_revision := 0
var _market_refresh_pending := false
var _detail_revision := 0
var _detail_known := false
var _storage_ok := true
var _retry_allowed := false
var _refresh_button: Button
var _reconcile_button: Button
var _retry_button: Button
var _cancel_listing_button: Button
var _history_option: OptionButton
var _funds_label: Label
var _empty_market_panel: CenterContainer
var _empty_market_title: Label
var _empty_market_note: Label
var _empty_market_refresh: Button
var _market_load_errors: Dictionary = {}



func _as_dict(value: Variant) -> Dictionary:
	if value is Dictionary:
		return value
	return {}


func _ready() -> void:
	_apply_theme()
	_prepare_market_navigation()
	Experience.install(self, "market")
	_setup_market_experience()
	_setup_canonical_selected_hero_panel()
	_connect_signals()
	_connect_top_bar_pressed_handlers()
	await _load_initial_data()
	print("[Auction] canonical hero layout applied")
	print("[AuctionScene] Ready")


func _prepare_market_navigation() -> void:
	var row: HBoxContainer = $MainLayout/TopBar/TopBarContent
	var grid := GridContainer.new()
	grid.name = "GridContainer"
	grid.add_theme_constant_override("h_separation", 4)
	grid.add_theme_constant_override("v_separation", 4)
	row.add_child(grid)
	row.move_child(grid, 0)
	for button: Button in [_settings_btn, _auction_btn, _generate_btn, _arena_btn, _hero_btn, _warehouse_btn]:
		button.reparent(grid)


func _setup_market_experience() -> void:
	_transaction_dialog = ConfirmationDialog.new()
	_transaction_dialog.name = "ConfirmAuctionTransaction"
	_transaction_dialog.title = ExperienceWords.text("confirm")
	_transaction_dialog.ok_button_text = ExperienceWords.text("confirm")
	_transaction_dialog.cancel_button_text = ExperienceWords.text("cancel")
	_transaction_dialog.min_size = Vector2i(520, 200)
	_transaction_dialog.confirmed.connect(_confirm_transaction)
	_transaction_dialog.canceled.connect(func() -> void: _confirmed_transaction.clear())
	add_child(_transaction_dialog)
	_localize_market_controls()
	_bound_market_workspace()
	var actions := HFlowContainer.new()
	actions.name = "MarketOperationControls"
	actions.add_theme_constant_override("h_separation", 8)
	actions.add_theme_constant_override("v_separation", 8)
	$MainLayout/ControlsBar/ControlsMargin/ControlsVBox.add_child(actions)
	_refresh_button = Experience.button(ExperienceWords.text("market_refresh"), _refresh_market)
	_refresh_button.name = "MarketRefreshButton"
	actions.add_child(_refresh_button)
	_reconcile_button = Experience.button(ExperienceWords.text("market_reconcile"), _reconcile_pending)
	_reconcile_button.name = "MarketReconcileButton"
	actions.add_child(_reconcile_button)
	_retry_button = Experience.button(ExperienceWords.text("market_retry"), _retry_pending)
	_retry_button.name = "MarketRetryButton"
	actions.add_child(_retry_button)
	_history_option = OptionButton.new()
	_history_option.name = "MarketHistoryOption"
	_history_option.fit_to_longest_item = false
	_history_option.custom_minimum_size.x = 210
	_history_option.item_selected.connect(_on_history_selected)
	actions.add_child(_history_option)
	_funds_label = Label.new()
	_funds_label.name = "MarketFundsLabel"
	_funds_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_funds_label.add_theme_font_size_override("font_size", 14)
	$MainLayout/ControlsBar/ControlsMargin/ControlsVBox.add_child(_funds_label)
	_cancel_listing_button = Experience.button(ExperienceWords.text("market_cancel_listing"), func() -> void: _request_transaction("cancel"))
	_cancel_listing_button.name = "MarketCancelListingButton"
	$MainLayout/ContentArea/RightArea/SelectedPanel/SelectedMargin/SelectedVBox.add_child(_cancel_listing_button)
	_load_pending_operation()
	_load_history()
	_header_label.text = _market_copy("sector")
	_header_label.add_theme_font_size_override("font_size", 18)
	_header_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_lots_list.fixed_column_width = 0
	_lots_list.max_columns = 1
	_lots_list.max_text_lines = 2
	_lots_list.add_theme_font_size_override("font_size", 15)
	_lots_list.add_theme_constant_override("v_separation", 16)
	$MainLayout/ContentArea/RightArea.custom_minimum_size.x = 370
	_selected_title.add_theme_font_size_override("font_size", 18)
	_selected_title.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_selected_title.max_lines_visible = 2
	_selected_title.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_selected_title.custom_minimum_size.y = ceilf(_selected_title.get_theme_font("font").get_height(18) * 2.0)
	var note := Experience.label(ExperienceWords.text("reserved"), 11)
	note.name = "MarketReservedNote"
	note.max_lines_visible = 1
	note.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	note.tooltip_text = note.text
	$MainLayout/ContentArea/RightArea/SelectedPanel/SelectedMargin/SelectedVBox.add_child(note)
	_build_market_empty_state()
	_update_market_empty_state()


func _localize_market_controls() -> void:
	for pair: Array in [[_hero_tab_btn, "market_heroes"], [_equipment_tab_btn, "equipment"], [_artifacts_tab_btn, "market_artifacts"], [_resources_tab_btn, "resources"], [_sort_price_btn, "market_sort_price"], [_sort_gen_btn, "market_sort_generation"], [_selected_title, "market_selected"], [_buyout_btn, "market_buyout"], [_bid_btn, "market_bid"]]:
		pair[0].text = ExperienceWords.text(pair[1])
	_selected_detail.text = ExperienceWords.text("market_no_selection")
	_bid_amount_field.placeholder_text = ExperienceWords.text("market_bid_amount")
	$MainLayout/BottomStrip/BottomMargin/BottomContent/StripTitle.text = ExperienceWords.text("roster")
	_empty_strip_label.text = ExperienceWords.text("no_heroes")


func _bound_market_workspace() -> void:
	# Filters wrap without forcing the root wider than its viewport.
	var controls: VBoxContainer = $MainLayout/ControlsBar/ControlsMargin/ControlsVBox
	var flow := HFlowContainer.new()
	flow.name = "MarketFilters"
	flow.add_theme_constant_override("h_separation", 8)
	flow.add_theme_constant_override("v_separation", 8)
	controls.add_child(flow)
	controls.move_child(flow, 0)
	for control: Button in [_hero_tab_btn, _equipment_tab_btn, _artifacts_tab_btn, _resources_tab_btn]:
		control.reparent(flow)
		control.toggle_mode = true
		control.custom_minimum_size.y = 44
	var sorting := HFlowContainer.new()
	sorting.name = "MarketSorting"
	sorting.add_theme_constant_override("h_separation", 8)
	sorting.add_theme_constant_override("v_separation", 8)
	controls.add_child(sorting)
	controls.move_child(sorting, 1)
	for control: Control in [_sort_price_btn, _sort_gen_btn, _filter_option]:
		control.reparent(sorting)
	_filter_option.fit_to_longest_item = false
	_filter_option.custom_minimum_size.x = 180
	controls.get_node("CategoryRow").hide()
	controls.get_node("SortRow").hide()
	controls.add_theme_constant_override("separation", 8)
	var selected: PanelContainer = $MainLayout/ContentArea/RightArea/SelectedPanel
	selected.custom_minimum_size.y = 0
	selected.size_flags_vertical = Control.SIZE_EXPAND_FILL
	var box: VBoxContainer = $MainLayout/ContentArea/RightArea/SelectedPanel/SelectedMargin/SelectedVBox
	var profile := ScrollContainer.new()
	profile.name = "LotProfileScroll"
	profile.custom_minimum_size.y = 40
	profile.size_flags_vertical = Control.SIZE_EXPAND_FILL
	profile.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	box.add_child(profile)
	box.move_child(profile, 1)
	_lot_profile_content = VBoxContainer.new()
	_lot_profile_content.name = "LotProfileContent"
	_lot_profile_content.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_lot_profile_content.add_theme_constant_override("separation", 8)
	profile.add_child(_lot_profile_content)
	_selected_detail.reparent(_lot_profile_content)
	_selected_detail.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	# Keep the existing transaction button paths and the visible bid field.
	for panel: PanelContainer in [$MainLayout/ControlsBar, $MainLayout/ContentArea/RightArea/BackPanel, selected, $MainLayout/BottomStrip]:
		var style := Experience.panel()
		style.set_content_margin_all(8)
		panel.add_theme_stylebox_override("panel", style)
	for margin: MarginContainer in [$MainLayout/ControlsBar/ControlsMargin, $MainLayout/ContentArea/RightArea/BackPanel/BackMargin, $MainLayout/ContentArea/RightArea/SelectedPanel/SelectedMargin, $MainLayout/BottomStrip/BottomMargin]:
		for edge: String in ["left", "top", "right", "bottom"]:
			margin.add_theme_constant_override("margin_" + edge, 6)
	$MainLayout/ContentArea/RightArea/BackPanel.custom_minimum_size.y = 0
	$MainLayout/ContentArea/RightArea/BackPanel.hide()
	# Owned heroes are managed in the shared Heroes route. These non-interactive
	# duplicate cards previously consumed the market's workspace at narrow sizes.
	$MainLayout/BottomStrip.hide()
	$MainLayout/ContentArea.add_theme_constant_override("separation", 12)
	_status_label.add_theme_font_size_override("font_size", 13)


func _build_market_empty_state() -> void:
	_empty_market_panel = CenterContainer.new()
	_empty_market_panel.name = "MarketEmptyState"
	_empty_market_panel.size_flags_vertical = Control.SIZE_EXPAND_FILL
	var list_box: VBoxContainer = $MainLayout/ContentArea/MainListPanel/MainListMargin/MainListVBox
	list_box.add_child(_empty_market_panel)
	list_box.move_child(_empty_market_panel, _lots_list.get_index() + 1)
	var card := PanelContainer.new()
	card.custom_minimum_size.x = 300
	card.add_theme_stylebox_override("panel", Experience.panel(Palette.CYAN_DIM))
	_empty_market_panel.add_child(card)
	var content := VBoxContainer.new()
	content.custom_minimum_size.x = 280
	content.add_theme_constant_override("separation", 14)
	card.add_child(content)
	var kicker := Experience.label(_market_copy("exchange"), 12, Palette.CYAN)
	kicker.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	content.add_child(kicker)
	_empty_market_title = Experience.label("", 22, Palette.TEXT_PRIMARY)
	_empty_market_title.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	content.add_child(_empty_market_title)
	_empty_market_note = Experience.label("", 14)
	_empty_market_note.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	content.add_child(_empty_market_note)
	var actions := HBoxContainer.new()
	actions.alignment = BoxContainer.ALIGNMENT_CENTER
	actions.add_theme_constant_override("separation", 8)
	content.add_child(actions)
	_empty_market_refresh = Experience.button(_market_copy("refresh"), _refresh_market, true)
	actions.add_child(_empty_market_refresh)
	actions.add_child(Experience.button(ExperienceWords.text("heroes"), _on_hero_pressed))


func _market_copy(key: String) -> String:
	var words := {
		"sector": ["Trading sector · Player exchange", "Торговий сектор · Біржа гравців", "Sektor handlowy · Giełda graczy"],
		"exchange": ["THE GRID // EXCHANGE", "THE GRID // БІРЖА", "THE GRID // GIEŁDA"],
		"empty_title": ["No listings here yet", "Лотів поки немає", "Nie ma jeszcze ofert"],
		"empty_note": ["Try another category or filter. Manage your heroes to list one on the exchange.", "Спробуйте іншу категорію чи фільтр. Власного героя можна виставити через керування героями.", "Wybierz inną kategorię lub filtr. W zarządzaniu bohaterami możesz wystawić własnego."],
		"failed_title": ["The exchange did not load", "Не вдалося завантажити біржу", "Nie udało się wczytać giełdy"],
		"failed_note": ["Your balance and listings have not been changed. Try loading the exchange again.", "Ваш баланс і лоти не змінено. Спробуйте завантажити біржу ще раз.", "Saldo i oferty nie zostały zmienione. Spróbuj ponownie wczytać giełdę."],
		"loading_title": ["Loading listings…", "Завантажуємо лоти…", "Wczytywanie ofert…"],
		"loading_note": ["Reading current listings and available funds.", "Отримуємо актуальні лоти та доступні кошти.", "Pobieramy aktualne oferty i dostępne środki."],
		"refresh": ["Refresh", "Оновити", "Odśwież"],
		"instance": ["Item #%s", "Екземпляр #%s", "Przedmiot #%s"]
	}
	var index := maxi(0, ["en", "uk", "pl"].find(ExperienceWords.Language.current_locale()))
	return str(words.get(key, [key, key, key])[index])


func _update_market_empty_state() -> void:
	if _empty_market_panel == null:
		return
	var empty := _rendered_rows.is_empty()
	_empty_market_panel.visible = empty
	_lots_list.visible = not empty
	if not empty:
		return
	var path: String = ApiRoutes.AUCTION_LOTS if _current_tab == AuctionTab.HERO else ApiRoutes.AUCTIONS
	var failed := bool(_market_load_errors.get(path, false))
	var state := "loading" if _market_refresh_pending else ("failed" if failed else "empty")
	_empty_market_title.text = _market_copy(state + "_title")
	_empty_market_note.text = _market_copy(state + "_note")
	_empty_market_refresh.disabled = _market_refresh_pending or _auction_command_pending
	if failed and not _market_refresh_pending:
		_status_label.text = ExperienceWords.text("network_error")


func _request_transaction(kind: String) -> void:
	if _selected_row.is_empty() or _auction_command_pending or not _detail_known or not _pending_operation.is_empty() or not _storage_ok:
		return
	var raw: Dictionary = _as_dict(_selected_row.get("raw", {}))
	if kind != "cancel" and int(raw.get("seller_id", 0)) == AppState.user_id():
		_status_label.text = ExperienceWords.text("market_own_listing")
		return
	if kind == "buyout" and raw.get("buyout_price") == null:
		_status_label.text = ExperienceWords.text("market_no_buyout")
		return
	_confirmed_transaction = {"kind": kind, "row": _selected_row.duplicate(true), "amount": _bid_amount_field.text.strip_edges(), "user_id": AppState.user_id(), "token": str(AppState.session_epoch()), "origin": _market_origin(), "revision": _market_revision, "detail_revision": _detail_revision}
	_transaction_dialog.dialog_text = "%s\n%s · %s\n\n%s" % [str(_selected_row.get("display_name", "—")), ExperienceWords.text("market_cancel_listing" if kind == "cancel" else "market_" + kind), str(raw.get("buyout_price", "—")) if kind == "buyout" else _bid_amount_field.text.strip_edges(), ExperienceWords.text("reserved")]
	_transaction_dialog.popup_centered()


func _confirm_transaction() -> void:
	var command := _confirmed_transaction.duplicate(true)
	_confirmed_transaction.clear()
	if command.is_empty() or int(command.user_id) != AppState.user_id() or str(command.token) != str(AppState.session_epoch()) or str(command.origin) != _market_origin() or int(command.revision) != _market_revision or int(command.detail_revision) != _detail_revision or _auction_command_pending:
		return
	# Confirm exactly the displayed listing/amount even if the selection changed.
	_selected_row = command.row
	_bid_amount_field.text = str(command.amount)
	if str(command.kind) == "buyout":
		_execute_buyout()
	elif str(command.kind) == "cancel":
		_begin_market_command("cancel")
	else:
		_execute_bid()


func _setup_canonical_selected_hero_panel() -> void:
	var selected_box: VBoxContainer = $MainLayout/ContentArea/RightArea/SelectedPanel/SelectedMargin/SelectedVBox as VBoxContainer
	if selected_box == null:
		return
	_selected_hero_info_panel = HeroInfoPanelScript.new() as HeroInfoPanel
	_selected_hero_info_panel.name = "SelectedLotHeroInfoPanel"
	_selected_hero_info_panel.source_scene = "Auction"
	_selected_hero_info_panel.visible = false
	_selected_hero_info_panel.custom_minimum_size.y = 280
	_lot_profile_content.add_child(_selected_hero_info_panel)


func _apply_theme() -> void:
	theme = ThemeController.grid_theme
	for panel: PanelContainer in [
		$MainLayout/TopBar,
		$MainLayout/ControlsBar,
		$MainLayout/ContentArea/MainListPanel,
		$MainLayout/ContentArea/RightArea/BackPanel,
		$MainLayout/ContentArea/RightArea/SelectedPanel,
		$MainLayout/BottomStrip,
	]:
		var sb := StyleBoxFlat.new()
		sb.bg_color = Palette.PANEL_BG
		sb.set_border_width_all(1)
		sb.border_color = Palette.BORDER_DIM
		sb.corner_radius_top_left = 0
		sb.corner_radius_top_right = 4
		sb.corner_radius_bottom_left = 4
		sb.corner_radius_bottom_right = 0
		panel.add_theme_stylebox_override("panel", sb)

	_money_label.add_theme_color_override("font_color", Palette.GOLD)
	_money_label.add_theme_font_size_override("font_size", 14)
	_auction_btn.add_theme_stylebox_override("normal", ThemeController.cta_btn_sb())
	_auction_btn.add_theme_color_override("font_color", Palette.GOLD)

	_status_label.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)
	_selected_title.add_theme_color_override("font_color", Palette.CYAN)
	_selected_detail.add_theme_color_override("font_color", Palette.TEXT_SECONDARY)
	_header_label.add_theme_color_override("font_color", Palette.CYAN)
	_empty_strip_label.add_theme_color_override("font_color", Palette.TEXT_MUTED)


func _connect_signals() -> void:
	AppState.session_changed.connect(_market_session_changed)
	HeroManager.heroes_loaded.connect(_on_heroes_loaded)
	HeroManager.hero_load_failed.connect(_on_hero_load_failed)


func _connect_top_bar_pressed_handlers() -> void:
	_settings_btn.pressed.connect(_on_settings_pressed)
	_auction_btn.pressed.connect(_on_auction_pressed)
	_generate_btn.pressed.connect(_on_generate_pressed)
	_arena_btn.pressed.connect(_on_arena_pressed)
	_hero_btn.pressed.connect(_on_hero_pressed)
	_warehouse_btn.pressed.connect(_on_warehouse_pressed)
	_logout_btn.pressed.connect(_on_logout_pressed)
	_exit_btn.pressed.connect(_on_exit_pressed)


func _market_origin() -> String:
	return ServerConfig.base_url()


func _market_context() -> Dictionary:
	return {"user": AppState.user_id(), "token": str(AppState.session_epoch()), "origin": _market_origin(), "revision": _market_revision}


func _same_market_owner(context: Dictionary) -> bool:
	return is_inside_tree() and not is_queued_for_deletion() and int(context.user) == AppState.user_id() and str(context.token) == str(AppState.session_epoch()) and str(context.origin) == _market_origin()


func _market_session_changed(_user_id: int) -> void:
	_market_revision += 1
	_detail_revision += 1
	_auction_command_pending = false
	_market_refresh_pending = false
	_detail_known = false
	_selected_row.clear()
	_last_market_operation.clear()
	_hero_lots_raw.clear()
	_item_auctions_raw.clear()
	_render_rows([])
	_selected_detail.text = ExperienceWords.text("market_no_selection")
	if _selected_hero_info_panel != null:
		_selected_hero_info_panel.hide()
	if _refresh_button != null:
		_refresh_button.disabled = false
	_load_pending_operation()
	_load_history()


func _release_stale_market_request(context: Dictionary) -> void:
	if is_inside_tree() and not is_queued_for_deletion() and int(context.revision) == _market_revision:
		_market_session_changed(AppState.user_id())


func _same_market_context(context: Dictionary) -> bool:
	return _same_market_owner(context) and int(context.revision) == _market_revision


func _market_get(endpoint: String, headers: PackedStringArray = PackedStringArray()) -> Dictionary:
	return await NetworkManager.get_json(endpoint, headers)


func _market_post(endpoint: String, payload: Dictionary, headers: PackedStringArray) -> Dictionary:
	return await NetworkManager.post_json(endpoint, payload, headers)


func _load_initial_data() -> void:
	_switch_tab(AuctionTab.HERO)
	await _refresh_market()


func _refresh_market() -> void:
	_market_refresh_pending = true
	_market_load_errors.clear()
	_update_market_empty_state()
	_market_revision += 1
	var context := _market_context()
	if _refresh_button != null:
		_refresh_button.disabled = true
	await _refresh_user_and_money()
	if not _same_market_context(context):
		_release_stale_market_request(context)
		return
	await _load_hero_lots()
	if not _same_market_context(context):
		_release_stale_market_request(context)
		return
	await _load_item_auctions()
	if not _same_market_context(context):
		_release_stale_market_request(context)
		return
	await _refresh_owned_heroes()
	if not _same_market_context(context):
		_release_stale_market_request(context)
		return
	_load_pending_operation()
	_load_history()
	_rebuild_filter_options()
	_apply_filter_and_sort()
	if not _selected_row.is_empty():
		await _load_selected_detail()
	if not _same_market_context(context):
		_release_stale_market_request(context)
		return
	_market_refresh_pending = false
	_refresh_button.disabled = false
	_update_transaction_controls()
	_update_market_empty_state()


func _refresh_owned_heroes() -> void:
	var context := _market_context()
	while HeroManager._loading:
		await get_tree().process_frame
		if not _same_market_context(context):
			return
	HeroManager.load_heroes()


func _refresh_user_and_money() -> void:
	var context := _market_context()
	var me: Dictionary = await _market_get(ApiRoutes.AUTH_ME)
	if not _same_market_context(context):
		_release_stale_market_request(context)
		return
	if me.get("ok", false) and int(me.get("id", 0)) == int(context.user):
		AppState.consume_authenticated_me_response(me)
	_money_label.text = "\u25c8 %s" % AppState.balance()
	if _funds_label != null:
		var reserved := str(AppState.user_data().get("reserved", "0"))
		_funds_label.text = ExperienceWords.text("market_funds") % [AppState.balance(), reserved, Operation.available(AppState.balance(), reserved)] if me.get("ok", false) and int(me.get("id", 0)) == int(context.user) else ExperienceWords.text("reward_account_unavailable")


func _market_pages(path: String) -> Array[Dictionary]:
	var context := _market_context()
	var rows: Array[Dictionary] = []
	var offset := 0
	while true:
		var result: Dictionary = await _market_get(path + "?limit=100&offset=%d" % offset)
		if not _same_market_context(context):
			return []
		if not result.get("ok", false) or not result.get("items") is Array:
			_market_load_errors[path] = true
			return []
		for raw: Variant in result.items:
			if raw is Dictionary:
				rows.append(raw.duplicate(true))
		offset += result.items.size()
		if offset >= int(result.get("total", offset)):
			_market_load_errors[path] = false
			return rows
		if result.items.is_empty():
			_market_load_errors[path] = true
			return []
	return rows


func _load_hero_lots() -> void:
	var context := _market_context()
	var rows := await _market_pages(ApiRoutes.AUCTION_LOTS)
	if _same_market_context(context):
		_hero_lots_raw = rows


func _load_item_auctions() -> void:
	var context := _market_context()
	var rows := await _market_pages(ApiRoutes.AUCTIONS)
	if _same_market_context(context):
		_item_auctions_raw = rows


func _switch_tab(tab: AuctionTab) -> void:
	_detail_revision += 1
	_detail_known = false
	_current_tab = tab
	_selected_row = {}
	_selected_title.text = ExperienceWords.text("market_selected")
	_selected_detail.text = ExperienceWords.text("market_no_selection")
	if _selected_hero_info_panel != null:
		_selected_hero_info_panel.visible = false
	_bid_amount_field.text = ""
	_lots_list.clear()

	var tabs: Array[Button] = [_hero_tab_btn, _equipment_tab_btn, _artifacts_tab_btn, _resources_tab_btn]
	for index: int in range(tabs.size()):
		tabs[index].disabled = false
		tabs[index].set_pressed_no_signal(index == int(tab))

	_sort_gen_btn.disabled = tab != AuctionTab.HERO
	print("[AuctionScene] Tab switched: %s" % _tab_name(tab))
	_rebuild_filter_options()
	_apply_filter_and_sort()
	_update_transaction_controls()


func _tab_name(tab: AuctionTab) -> String:
	match tab:
		AuctionTab.HERO: return "hero"
		AuctionTab.EQUIPMENT: return "equipment"
		AuctionTab.ARTIFACTS: return "artifacts"
		AuctionTab.RESOURCES: return "resources"
	return "unknown"


func _rebuild_filter_options() -> void:
	_filter_option.clear()
	_filter_values.clear()
	_filter_option.add_item(ExperienceWords.text("market_filter_all"))
	_filter_values.append("")

	var values: Dictionary = {}
	if _current_tab == AuctionTab.HERO:
		for row: Dictionary in _hero_lots_raw:
			var hero: Dictionary = _as_dict(row.get("hero", {}))
			var role: String = str(hero.get("primary_role", "")).strip_edges()
			if role != "":
				values[role] = true
	else:
		for row: Dictionary in _item_auctions_raw:
			var type_val: String = _item_type_for_row(row)
			var slot_val: String = _item_slot_for_row(row)
			if type_val != "":
				values["type:" + type_val] = true
			if slot_val != "":
				values["slot:" + slot_val] = true

	var keys := values.keys()
	keys.sort()
	for k in keys:
		var caption := str(k)
		if caption.begins_with("slot:"):
			caption = ExperienceWords.text("market_slot") + ": " + ExperienceWords.equipment_slot(caption.trim_prefix("slot:"))
		elif caption.begins_with("type:"):
			caption = ExperienceWords.text("market_type") + ": " + caption.trim_prefix("type:")
		if _current_tab == AuctionTab.HERO:
			caption = Stats.role(k)
		_filter_option.add_item(caption)
		_filter_values.append(str(k))
	_filter_option.select(0)
	print("[AuctionScene] Filter options built: %d" % _filter_values.size())


func _apply_filter_and_sort() -> void:
	var selected_filter: String = _filter_values[_filter_option.selected] if _filter_option.selected < _filter_values.size() else ""
	var rows: Array[Dictionary] = []

	if _current_tab == AuctionTab.HERO:
		for lot: Dictionary in _hero_lots_raw:
			var hero: Dictionary = _as_dict(lot.get("hero", {}))
			var role: String = str(hero.get("primary_role", "")).strip_edges()
			if selected_filter != "" and role != selected_filter:
				continue
			rows.append({
				"kind": "hero",
				"id": int(lot.get("id", 0)),
				"display_name": str(hero.get("name", "Hero Lot")),
				"gen": int(hero.get("hero_generation_level", 0)),
				"price": str(lot.get("current_price", lot.get("starting_price", "0.00"))),
				"seller": _seller_caption(lot),
				"end_time": str(lot.get("end_time", "")),
				"raw": lot,
			})
	else:
		for auc: Dictionary in _item_auctions_raw:
			var item_type: String = _item_type_for_row(auc)
			if not _item_tab_match(item_type):
				continue
			var slot_val: String = _item_slot_for_row(auc)
			if slot_val == "weapon":
				continue
			if selected_filter != "":
				if selected_filter.begins_with("type:") and item_type != selected_filter.trim_prefix("type:"):
					continue
				if selected_filter.begins_with("slot:") and slot_val != selected_filter.trim_prefix("slot:"):
					continue

			rows.append({
				"kind": "item",
				"id": int(auc.get("id", 0)),
				"display_name": _item_name_for_row(auc),
				"gen": 0,
				"price": str(auc.get("current_price", auc.get("starting_price", "0.00"))),
				"seller": _seller_caption(auc),
				"end_time": str(auc.get("end_time", "")),
				"item_type": item_type,
				"slot_type": slot_val,
				"raw": auc,
			})

	rows.sort_custom(func(a, b):
		if _current_tab == AuctionTab.HERO and not _sort_gen_btn.disabled:
			if int(a["gen"]) != int(b["gen"]):
				return int(a["gen"]) < int(b["gen"]) if _gen_sort_asc else int(a["gen"]) > int(b["gen"])
		return _decimal_less(str(a["price"]), str(b["price"])) if _price_sort_asc else _decimal_less(str(b["price"]), str(a["price"]))
	)
	print("[AuctionScene] Filter applied: %d rows" % rows.size())
	_render_rows(rows)


func _seller_caption(payload: Dictionary) -> String:
	# Current market contracts may supply only seller_id. An ID is not a name.
	var seller := _as_dict(payload.get("seller", {}))
	for raw: Variant in [payload.get("seller_nickname"), payload.get("seller_name"), seller.get("nickname"), seller.get("display_name"), seller.get("username")]:
		if raw is String and not raw.strip_edges().is_empty():
			return raw.strip_edges()
	return ""


func _render_rows(rows: Array[Dictionary]) -> void:
	_rendered_rows = rows
	_lots_list.clear()
	_lots_list.fixed_icon_size = Vector2i(48,48)
	for row in rows:
		var line: String = "%s     ◈ %s\n" % [str(row["display_name"]), str(row["price"])]
		if str(row.get("kind", "")) == "hero" and int(row.get("gen", 0)) > 0:
			line += "%s %s" % [ExperienceWords.text("generation_short"), str(row["gen"])]
		else:
			line += ExperienceWords.text("equipment") if _current_tab == AuctionTab.EQUIPMENT else ExperienceWords.text("resources" if _current_tab == AuctionTab.RESOURCES else "market_artifacts")
		if not str(row.get("seller", "")).is_empty():
			line += " · " + str(row.seller)
		line += " · " + _remaining_display(str(row["end_time"]))
		var texture: Texture2D = null
		if str(row.get("kind","")) == "item":
			var raw: Dictionary = row.get("raw",{})
			var template: Dictionary = raw.get("item",raw.get("template",{}))
			var icon: Dictionary = load("res://scripts/warehouse/ItemIconResolver.gd").new().item_icon_info({"template":template,"item_id":raw.get("item_id",0)})
			texture = icon.get("texture")
		_lots_list.add_item(line,texture)
		_lots_list.set_item_tooltip(_lots_list.item_count - 1, line)

	if rows.is_empty():
		_status_label.text = ExperienceWords.text("market_no_lots")
	else:
		_status_label.text = ExperienceWords.text("market_loaded") % rows.size()
	_update_market_empty_state()


func _item_tab_match(item_type: String) -> bool:
	match _current_tab:
		AuctionTab.EQUIPMENT:
			return item_type == "equipment" or item_type == "weapon" or item_type == "armor" or item_type == "helmet"
		AuctionTab.ARTIFACTS:
			return item_type == "artifact"
		AuctionTab.RESOURCES:
			return item_type == "resource" or item_type == "material" or item_type == "consumable"
		_:
			return false


func _item_type_for_row(row: Dictionary) -> String:
	var item: Dictionary = _as_dict(row.get("item", {}))
	if item is Dictionary and item.has("type"):
		return str(item.get("type", "")).to_lower()
	var inst: Dictionary = _as_dict(row.get("item_instance", {}))
	if inst is Dictionary:
		var template: Dictionary = _as_dict(inst.get("template", {}))
		if template is Dictionary and template.has("type"):
			return str(template.get("type", "")).to_lower()
	return ""


func _item_slot_for_row(row: Dictionary) -> String:
	var item: Dictionary = _as_dict(row.get("item", {}))
	if item is Dictionary and item.has("slot_type"):
		return str(item.get("slot_type", "")).to_lower()
	var inst: Dictionary = _as_dict(row.get("item_instance", {}))
	if inst is Dictionary:
		var template: Dictionary = _as_dict(inst.get("template", {}))
		if template is Dictionary and template.has("slot_type"):
			return str(template.get("slot_type", "")).to_lower()
	return ""


func _item_name_for_row(row: Dictionary) -> String:
	var item: Dictionary = _as_dict(row.get("item", {}))
	if item is Dictionary and item.has("name"):
		return str(item.get("name", "Item"))
	var inst: Dictionary = _as_dict(row.get("item_instance", {}))
	if inst is Dictionary:
		var template: Dictionary = _as_dict(inst.get("template", {}))
		if template is Dictionary and template.has("name"):
			return str(template.get("name", "Item"))
	return str(row.get("list_title", "Item Auction"))


func _format_remaining(end_time_s: String) -> String:
	if end_time_s == "":
		return "no end"
	var unix_end := Time.get_unix_time_from_datetime_string(end_time_s)
	if unix_end <= 0:
		return end_time_s
	var now := Time.get_unix_time_from_system()
	var sec := int(unix_end - now)
	if sec <= 0:
		print("[AuctionScene] Remaining time formatted: ended")
		return "ended"
	var h := sec / 3600
	var m := (sec % 3600) / 60
	var s := sec % 60
	var out := "%02dh %02dm %02ds" % [h, m, s]
	print("[AuctionScene] Remaining time formatted: %s" % out)
	return out


func _on_filter_selected(_idx: int) -> void:
	_apply_filter_and_sort()


func _remaining_display(end_time_s: String) -> String:
	# Keep the existing canonical status comparison independent of display text.
	var remaining := _format_remaining(end_time_s)
	if remaining == "ended":
		return ExperienceWords.text("market_ended")
	if remaining == "no end":
		return ExperienceWords.text("market_no_end")
	return remaining


func _on_sort_price_pressed() -> void:
	_price_sort_asc = not _price_sort_asc
	_sort_price_btn.text = ExperienceWords.text("market_sort_price") + " " + ("↑" if _price_sort_asc else "↓")
	print("[AuctionScene] Sort applied: price %s" % _sort_price_btn.text)
	_apply_filter_and_sort()


func _on_sort_gen_pressed() -> void:
	if _sort_gen_btn.disabled:
		return
	_gen_sort_asc = not _gen_sort_asc
	_sort_gen_btn.text = ExperienceWords.text("market_sort_generation") + " " + ("↑" if _gen_sort_asc else "↓")
	print("[AuctionScene] Sort applied: gen %s" % _sort_gen_btn.text)
	_apply_filter_and_sort()


func _on_lot_selected(index: int) -> void:
	if index < 0 or index >= _rendered_rows.size():
		return
	_selected_row = _rendered_rows[index].duplicate(true)
	_detail_revision += 1
	_detail_known = false
	_render_selected_detail()
	await _load_selected_detail()


func _load_selected_detail() -> void:
	if _selected_row.is_empty():
		return
	var context := _market_context()
	var revision := _detail_revision
	var kind := str(_selected_row.kind)
	var lot_id := int(_selected_row.id)
	var response: Dictionary = await _market_get(Operation.detail_path(kind, lot_id))
	if not _same_market_context(context) or revision != _detail_revision or str(_selected_row.get("kind", "")) != kind or int(_selected_row.get("id", 0)) != lot_id:
		return
	var valid_detail := bool(response.get("ok", false)) and int(response.get("id", 0)) == lot_id
	if not valid_detail:
		_update_transaction_controls()
		return
	_selected_row.raw = response.duplicate(true)
	_selected_row.price = str(response.get("current_price", "0.00"))
	_selected_row.seller = _seller_caption(response)
	_selected_row.end_time = str(response.get("end_time", ""))
	if kind == "hero":
		var hero: Dictionary = _as_dict(response.get("hero_detail", response.get("hero", {})))
		_selected_row.display_name = str(hero.get("name", ""))
		_selected_row.gen = int(hero.get("hero_generation_level", 0))
	if kind == "item":
		_selected_row.item_type = _item_type_for_row(response)
		_selected_row.slot_type = _item_slot_for_row(response)
		_selected_row.display_name = _item_name_for_row(response)
		if int(response.get("seller_id", 0)) == AppState.user_id() or int(response.get("winner_id") if response.get("winner_id") != null else 0) == AppState.user_id():
			var settlement: Dictionary = await _market_get(ApiRoutes.AUCTION_SETTLEMENT % lot_id)
			if not _same_market_context(context) or revision != _detail_revision:
				return
			_selected_row.settlement = settlement if settlement.get("ok", false) else {}
	if response.get("winner_id") != null and int(response.winner_id) != AppState.user_id() and int(response.get("seller_id", 0)) != AppState.user_id():
		var own_bids := await _market_pages(ApiRoutes.BIDS)
		if not _same_market_context(context) or revision != _detail_revision:
			return
		_selected_row.own_bids = own_bids.filter(func(row: Dictionary): return int(row.get("lot_id" if kind == "hero" else "auction_id", 0) if row.get("lot_id" if kind == "hero" else "auction_id") != null else 0) == lot_id)
	_detail_known = true
	_render_selected_detail()


func _render_selected_detail() -> void:
	if _selected_row.is_empty():
		return
	var details: Array[String] = []
	_selected_title.text = str(_selected_row.get("display_name", ExperienceWords.text("market_selected")))
	var raw: Dictionary = _as_dict(_selected_row.get("raw", {}))
	var kind := str(_selected_row.get("kind", ""))
	var status := str(raw.get("status", "")).to_lower()
	var reason := str(raw.get("settlement_reason", ""))
	if reason in ["CAPACITY", "BUYER_CAPACITY_EXCEEDED", "INSUFFICIENT_AVAILABLE_BALANCE"]:
		details.append(ExperienceWords.text("market_capacity_failed" if reason in ["CAPACITY", "BUYER_CAPACITY_EXCEEDED"] else "market_funds_failed"))
	var status_key := "market_status_" + status
	details.append(ExperienceWords.text("market_state_short") % (ExperienceWords.text(status_key) if ExperienceWords.WORDS.has(status_key) else ExperienceWords.text("no_data")))
	details.append("%s: %s" % [ExperienceWords.text("name"), str(_selected_row["display_name"])])
	details.append("%s: %s" % [ExperienceWords.text("market_price"), str(_selected_row["price"])])
	var current_lot: Dictionary = _as_dict(_selected_row.get("raw", {}))
	details.append("%s: %s · %s: %s" % [ExperienceWords.text("market_start"), str(current_lot.get("starting_price", "—")), ExperienceWords.text("market_buyout"), str(current_lot.get("buyout_price", "—"))])
	if not str(_selected_row.get("seller", "")).is_empty():
		details.append("%s: %s" % [ExperienceWords.text("market_seller"), str(_selected_row.seller)])
	details.append("%s: %s" % [ExperienceWords.text("market_end"), str(_selected_row["end_time"])])
	if str(_selected_row["kind"]) == "hero":
		details.append("%s: %d" % [ExperienceWords.text("generation_level"), int(_selected_row["gen"])])
		var training := preload("res://scripts/ui/components/LessonWords.gd").auction_text(_as_dict(raw.get("training_summary")))
		if not training.is_empty():
			details.append(training)
		if _selected_hero_info_panel != null:
			var raw_lot: Dictionary = _as_dict(_selected_row.get("raw", {}))
			var hero: Dictionary = _as_dict(raw_lot.get("hero_detail", {}))
			_selected_hero_info_panel.visible = not hero.is_empty()
			if not hero.is_empty():
				_selected_hero_info_panel.render(hero, {}, [], false)
	else:
		if _selected_hero_info_panel != null:
			_selected_hero_info_panel.visible = false
		details.append("%s: %s" % [ExperienceWords.text("market_type"), str(_selected_row.get("item_type", ""))])
		details.append("%s: %s" % [ExperienceWords.text("market_slot"), ExperienceWords.equipment_slot(str(_selected_row.get("slot_type", "")))])
		var raw_item: Dictionary = _as_dict(_selected_row.get("raw", {}))
		details.append("%s: %s" % [ExperienceWords.text("market_fee"), str(raw_item.get("fee_amount", "0.00"))])

	if kind == "item":
		var physical: Dictionary = _as_dict(raw.get("item_instance", {}))
		var template: Dictionary = EquipmentPresentation.template(raw)
		var instance_id := int(raw["item_instance_id"]) if raw.get("item_instance_id") != null else int(physical.get("id", 0))
		if instance_id > 0:
			details.append(_market_copy("instance") % str(instance_id))
		details.append(ExperienceWords.text("item_quantity") % str(int(raw.get("quantity", physical.get("stack_qty", 1)))))
		details.append(EquipmentPresentation.modifiers(EquipmentPresentation.template(raw)))
	elif not raw.get("hero_detail") is Dictionary:
		details.append(ExperienceWords.text("no_data"))
	if status == "active" and not _selected_row.get("own_bids", []).is_empty():
		details.append(ExperienceWords.text("market_status_outbid"))
	if status != "active":
		details.append(ExperienceWords.text("market_historical"))
	var settlement: Dictionary = _as_dict(_selected_row.get("settlement", {}))
	if not settlement.is_empty():
		details.append(ExperienceWords.text("market_settlement_amounts") % [str(settlement.get("gross_amount", "—")), str(settlement.get("fee_amount", "—")), str(settlement.get("seller_net_amount", "—"))])
	else:
		details.append(ExperienceWords.text("market_fee") + ": 0.00")
	_selected_detail.text = "\n".join(details)
	_update_transaction_controls()


func _on_buyout_pressed() -> void:
	_request_transaction("buyout")


func _execute_buyout() -> void:
	await _begin_market_command("buyout")


func _on_bid_pressed() -> void:
	_request_transaction("bid")


func _execute_bid() -> void:
	await _begin_market_command("bid")


func _begin_market_command(action: String) -> void:
	if _selected_row.is_empty() or _auction_command_pending or not _detail_known or not _storage_ok or not _pending_operation.is_empty():
		return
	var raw: Dictionary = _as_dict(_selected_row.raw)
	if str(raw.get("status", "")).to_lower() != "active":
		return
	var kind := str(_selected_row.kind)
	var lot_id := int(_selected_row.id)
	var payload := {}
	var path := Operation.detail_path(kind, lot_id) + ("/delete" if action == "cancel" and kind == "hero" else "/" + action)
	if action == "bid":
		var amount_s := _bid_amount_field.text.strip_edges()
		if not Operation.positive_money(amount_s):
			_status_label.text = ExperienceWords.text("market_money_invalid")
			return
		payload = {"amount": amount_s}
		payload["lot_id" if kind == "hero" else "auction_id"] = lot_id
		path = ApiRoutes.BIDS
	var begun := _operation_store.begin(_market_origin(), AppState.user_id(), {"action": action, "kind": kind, "asset_id": lot_id, "endpoint": path, "payload": payload})
	if not begun.get("ok", false):
		_storage_ok = false
		_status_label.text = ExperienceWords.text("market_storage_error")
		_update_transaction_controls()
		return
	_pending_operation = begun.pending
	if begun.get("created", false):
		await _submit_pending_operation()
	else:
		_status_label.text = ExperienceWords.text("market_pending")
		_update_transaction_controls()


func _load_pending_operation() -> void:
	var saved := _operation_store.load_pending(_market_origin(), AppState.user_id())
	_storage_ok = bool(saved.get("ok", false))
	_pending_operation = saved.get("pending", {})
	_retry_allowed = false
	if not _storage_ok:
		_status_label.text = ExperienceWords.text("market_storage_error")
	elif not _pending_operation.is_empty():
		_status_label.text = ExperienceWords.text("market_pending")
	_update_transaction_controls()


func _submit_pending_operation() -> void:
	if _auction_command_pending or _pending_operation.is_empty():
		return
	_auction_command_pending = true
	_update_transaction_controls()
	var context := _market_context()
	var command := _pending_operation.duplicate(true)
	var selected_revision := _detail_revision
	var key := str(command.operation_id)
	var payload: Dictionary = command.payload.duplicate(true)
	if command.action == "bid":
		payload.merge({"request_id": key})
	var result: Dictionary = await _market_post(str(command.endpoint), payload, PackedStringArray(["Idempotency-Key: " + key]))
	if not _same_market_context(context):
		_release_stale_market_request(context)
		return
	var checked := await Operation.reconcile(_market_get, command, int(context.user))
	if not _same_market_context(context):
		_release_stale_market_request(context)
		return
	_auction_command_pending = false
	if checked.get("resolved", false) and checked.get("acknowledge", false):
		await _resolve_market_operation(command, checked, selected_revision)
	elif Operation.definitive_rejection(result) and checked.get("rejection_can_ack", false):
		if not _operation_store.acknowledge(str(context.origin), int(context.user), key):
			_status_label.text = ExperienceWords.text("market_storage_error")
			_update_transaction_controls()
			return
		_pending_operation.clear()
		await _refresh_market()
		if _same_market_owner(context) and selected_revision == _detail_revision:
			_status_label.text = str(result.get("error", ExperienceWords.text("market_rejected")))
	else:
		# Also after "too many attempts": the command stays saved for the player's own retry.
		_retry_allowed = bool(checked.get("retry_allowed", false))
		var limited := ExperienceWords.limit_notice(result)
		_status_label.text = limited if not limited.is_empty() else ExperienceWords.text("market_" + str(checked.get("state", "check_status")))
	_update_transaction_controls()


func _reconcile_pending() -> void:
	if _auction_command_pending or _pending_operation.is_empty():
		return
	_auction_command_pending = true
	_update_transaction_controls()
	var context := _market_context()
	var command := _pending_operation.duplicate(true)
	var selected_revision := _detail_revision
	var checked := await Operation.reconcile(_market_get, command, int(context.user))
	if not _same_market_context(context):
		_release_stale_market_request(context)
		return
	_auction_command_pending = false
	if checked.get("resolved", false) and checked.get("acknowledge", false):
		await _resolve_market_operation(command, checked, selected_revision)
	else:
		_retry_allowed = bool(checked.get("retry_allowed", false))
		_status_label.text = ExperienceWords.text("market_" + str(checked.get("state", "check_status")))
	_update_transaction_controls()


func _retry_pending() -> void:
	if _retry_allowed and not _pending_operation.is_empty():
		await _submit_pending_operation()


func _resolve_market_operation(command: Dictionary, checked: Dictionary, selected_revision: int) -> void:
	if not checked.get("acknowledge", false) or not checked.get("resolved", false) or command != _pending_operation:
		return
	var context := _market_context()
	var lot_id := int(checked.row.get("id", 0)) if command.action == "list" else int(command.asset_id)
	_operation_store.remember(_market_origin(), AppState.user_id(), str(command.kind), lot_id)
	if not _operation_store.acknowledge(_market_origin(), AppState.user_id(), str(command.operation_id)):
		_status_label.text = ExperienceWords.text("market_storage_error")
		return
	_last_market_operation = {"command": command.duplicate(true), "accepted": checked.get("accepted", false), "row": checked.row.duplicate(true)}
	_pending_operation.clear()
	await _refresh_market()
	if not _same_market_owner(context) or selected_revision != _detail_revision:
		return
	await _select_historical_lot(str(command.kind), lot_id)
	if not _same_market_owner(context) or _detail_revision != selected_revision + 1:
		return
	if not checked.get("accepted", false):
		_status_label.text = ExperienceWords.text("market_rejected")
	elif str(command.action) == "list":
		_status_label.text = ExperienceWords.text("market_listed") % lot_id
	else:
		_status_label.text = ExperienceWords.text("market_" + str(command.action) + "_success")


func _load_history() -> void:
	if _history_option == null:
		return
	_history_option.clear()
	_history_option.add_item(ExperienceWords.text("market_history"))
	for raw: Variant in _operation_store.history(_market_origin(), AppState.user_id()):
		if raw is Dictionary and str(raw.get("kind", "")) in ["hero", "item"] and int(raw.get("id", 0)) > 0:
			_history_option.add_item("%s #%d" % [ExperienceWords.text("market_hero" if raw.kind == "hero" else "market_physical"), int(raw.id)])
			_history_option.set_item_metadata(_history_option.item_count - 1, raw.duplicate(true))


func _on_history_selected(index: int) -> void:
	var raw: Variant = _history_option.get_item_metadata(index)
	if raw is Dictionary:
		await _select_historical_lot(str(raw.kind), int(raw.id))


func _select_historical_lot(kind: String, lot_id: int) -> void:
	_detail_revision += 1
	_detail_known = false
	_selected_row = {"kind": kind, "id": lot_id, "raw": {}, "display_name": "", "price": "", "seller": "", "end_time": "", "gen": 0}
	await _load_selected_detail()


func _update_transaction_controls() -> void:
	if _bid_btn == null:
		return
	var raw: Dictionary = _as_dict(_selected_row.get("raw", {}))
	var owned := int(raw.get("seller_id", 0)) == AppState.user_id()
	var ended := _format_remaining(str(raw.get("end_time", ""))) == "ended"
	var locked := _auction_command_pending or not _storage_ok or not _pending_operation.is_empty() or not _detail_known or str(raw.get("status", "")).to_lower() != "active"
	_bid_btn.disabled = _selected_row.is_empty() or owned or ended or locked
	_buyout_btn.disabled = _bid_btn.disabled or raw.get("buyout_price") == null
	if _cancel_listing_button != null:
		_cancel_listing_button.disabled = locked or not owned or raw.get("winner_id") != null
	if _reconcile_button != null:
		_reconcile_button.visible = not _pending_operation.is_empty()
		_reconcile_button.disabled = _auction_command_pending
		_retry_button.visible = _reconcile_button.visible and _retry_allowed
		_retry_button.disabled = _auction_command_pending
	if _refresh_button != null:
		_refresh_button.disabled = _auction_command_pending or _market_refresh_pending


static func _decimal_less(left: String, right: String) -> bool:
	# Authoritative nonnegative prices are decimal strings, including values
	# beyond binary float's exact integer range. No client settlement math.
	var a := left.split(".")
	var b := right.split(".")
	var ai := a[0].lstrip("0")
	var bi := b[0].lstrip("0")
	if ai.length() != bi.length():
		return ai.length() < bi.length()
	if ai != bi:
		return ai < bi
	var af: String = a[1] if a.size() > 1 else ""
	var bf: String = b[1] if b.size() > 1 else ""
	var digits := maxi(af.length(), bf.length())
	return af.rpad(digits, "0") < bf.rpad(digits, "0")


func _command_key(_action: String, _row: Dictionary) -> String:
	return str(_pending_operation.get("operation_id", ""))


func _reload_current_tab() -> void:
	if _current_tab == AuctionTab.HERO:
		await _load_hero_lots()
	else:
		await _load_item_auctions()
	_apply_filter_and_sort()


func _on_heroes_loaded(heroes: Array) -> void:
	HeroDockScript.render_into(
		_hero_strip_row,
		heroes,
		AppState.active_hero_id(),
		"Auction",
		Callable(self, "_on_hero_dock_ignored"),
		_HERO_SLOT_MIN,
		false,
		ExperienceWords.text("no_heroes")
	)
	return
	for child in _hero_strip_row.get_children():
		child.queue_free()
	if heroes.is_empty():
		var label := Label.new()
		label.text = "No heroes detected."
		label.add_theme_color_override("font_color", Palette.TEXT_MUTED)
		_hero_strip_row.add_child(label)
		return
	for hero_v: Variant in heroes:
		var hero: Dictionary = _as_dict(hero_v)
		var btn := Button.new()
		btn.text = str(hero.get("name", "Hero"))
		btn.custom_minimum_size = Vector2(110, 52)
		btn.disabled = true
		_hero_strip_row.add_child(btn)
	var empty_count := maxi(0, _HERO_SLOT_MIN - heroes.size())
	for i in empty_count:
		var empty_btn := Button.new()
		empty_btn.text = "—"
		empty_btn.custom_minimum_size = Vector2(110, 52)
		empty_btn.disabled = true
		_hero_strip_row.add_child(empty_btn)


func _on_hero_load_failed(_error: String) -> void:
	for child in _hero_strip_row.get_children():
		child.queue_free()
	var label := Label.new()
	label.text = ExperienceWords.text("market_heroes_failed")
	label.add_theme_color_override("font_color", Palette.TEXT_DANGER)
	_hero_strip_row.add_child(label)


func _on_hero_dock_ignored(_hero_id: int) -> void:
	pass


func _on_settings_pressed() -> void:
	print("[AuctionScene] Navigation: Settings")
	UIManager.navigate_to("Settings")


func _on_auction_pressed() -> void:
	print("[AuctionScene] Already on Auction scene")


func _on_generate_pressed() -> void:
	UIManager.navigate_to("Generate")


func _on_arena_pressed() -> void:
	UIManager.navigate_to("Arena")


func _on_hero_pressed() -> void:
	UIManager.navigate_to("Hero")


func _on_warehouse_pressed() -> void:
	UIManager.navigate_to("Warehouse")


func _on_logout_pressed() -> void:
	ChatManager.disconnect_current()
	EventBus.logout_requested.emit()


func _on_exit_pressed() -> void:
	UIManager.request_quit()


func _on_back_pressed() -> void:
	UIManager.navigate_to("PlayerHub")


func _on_tab_hero() -> void:
	_switch_tab(AuctionTab.HERO)


func _on_tab_equipment() -> void:
	_switch_tab(AuctionTab.EQUIPMENT)


func _on_tab_artifacts() -> void:
	_switch_tab(AuctionTab.ARTIFACTS)


func _on_tab_resources() -> void:
	_switch_tab(AuctionTab.RESOURCES)


func _exit_tree() -> void:
	if AppState.session_changed.is_connected(_market_session_changed):
		AppState.session_changed.disconnect(_market_session_changed)
	if HeroManager.heroes_loaded.is_connected(_on_heroes_loaded):
		HeroManager.heroes_loaded.disconnect(_on_heroes_loaded)
	if HeroManager.hero_load_failed.is_connected(_on_hero_load_failed):
		HeroManager.hero_load_failed.disconnect(_on_hero_load_failed)
