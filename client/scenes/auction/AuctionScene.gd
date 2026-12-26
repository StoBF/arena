extends Control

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

@onready var _general_tab_btn: Button = %GeneralTabBtn
@onready var _trade_tab_btn: Button = %TradeTabBtn
@onready var _private_tab_btn: Button = %PrivateTabBtn
@onready var _chat_messages: RichTextLabel = %ChatMessages
@onready var _chat_input: LineEdit = %ChatInput
@onready var _send_btn: Button = %SendBtn

@onready var _hero_strip_row: HBoxContainer = %HeroStripRow
@onready var _empty_strip_label: Label = %EmptyStripLabel

const _HERO_SLOT_MIN := 6
const _DEFAULT_PAGE_QUERY := "?limit=100&offset=0"

var _current_tab: AuctionTab = AuctionTab.HERO
var _price_sort_asc: bool = true
var _gen_sort_asc: bool = true
var _current_chat_channel: String = "general"

var _hero_lots_raw: Array[Dictionary] = []
var _item_auctions_raw: Array[Dictionary] = []
var _rendered_rows: Array[Dictionary] = []
var _selected_row: Dictionary = {}
var _filter_values: Array[String] = []


func _as_dict(value: Variant) -> Dictionary:
	if value is Dictionary:
		return value
	return {}


func _ready() -> void:
	_apply_theme()
	_connect_signals()
	_connect_top_bar_pressed_handlers()
	await _load_initial_data()
	print("[AuctionScene] Ready")


func _apply_theme() -> void:
	theme = ThemeController.grid_theme
	for panel: PanelContainer in [
		$MainLayout/TopBar,
		$MainLayout/ControlsBar,
		$MainLayout/ContentArea/MainListPanel,
		$MainLayout/ContentArea/RightArea/BackPanel,
		$MainLayout/ContentArea/RightArea/SelectedPanel,
		$MainLayout/ContentArea/RightArea/ChatPanel,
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
	ChatManager.message_received.connect(_on_chat_message)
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


func _load_initial_data() -> void:
	await _refresh_user_and_money()
	HeroManager.load_heroes()
	await _load_hero_lots()
	await _load_item_auctions()
	_switch_tab(AuctionTab.HERO)
	_switch_chat_channel("trade")


func _refresh_user_and_money() -> void:
	var me: Dictionary = await NetworkManager.get_json(ApiRoutes.AUTH_ME)
	if me.get("ok", false):
		AppState.consume_authenticated_me_response(me)
	_money_label.text = "◈ %s" % AppState.balance()


func _load_hero_lots() -> void:
	var result: Dictionary = await NetworkManager.get_json(ApiRoutes.AUCTION_LOTS + _DEFAULT_PAGE_QUERY)
	if result.get("ok", false):
		_hero_lots_raw.clear()
		var items_v: Variant = result.get("items", [])
		if items_v is Array:
			for row_v: Variant in items_v:
				_hero_lots_raw.append(_as_dict(row_v))
		print("[AuctionScene] Hero lots loaded: %d" % _hero_lots_raw.size())
	else:
		_hero_lots_raw = []
		print("[AuctionScene] Hero lots load failed: %s" % str(result.get("error", "")))


func _load_item_auctions() -> void:
	var result: Dictionary = await NetworkManager.get_json(ApiRoutes.AUCTIONS + _DEFAULT_PAGE_QUERY)
	if result.get("ok", false):
		_item_auctions_raw.clear()
		var items_v: Variant = result.get("items", [])
		if items_v is Array:
			for row_v: Variant in items_v:
				_item_auctions_raw.append(_as_dict(row_v))
		print("[AuctionScene] Item auctions loaded: %d" % _item_auctions_raw.size())
	else:
		_item_auctions_raw = []
		print("[AuctionScene] Item auctions load failed: %s" % str(result.get("error", "")))


func _switch_tab(tab: AuctionTab) -> void:
	_current_tab = tab
	_selected_row = {}
	_selected_detail.text = "No lot selected."
	_bid_amount_field.text = ""
	_lots_list.clear()

	_hero_tab_btn.disabled = false
	_equipment_tab_btn.disabled = false
	_artifacts_tab_btn.disabled = false
	_resources_tab_btn.disabled = false
	match tab:
		AuctionTab.HERO:
			_hero_tab_btn.disabled = true
		AuctionTab.EQUIPMENT:
			_equipment_tab_btn.disabled = true
		AuctionTab.ARTIFACTS:
			_artifacts_tab_btn.disabled = true
		AuctionTab.RESOURCES:
			_resources_tab_btn.disabled = true

	_sort_gen_btn.disabled = tab != AuctionTab.HERO
	print("[AuctionScene] Tab switched: %s" % _tab_name(tab))
	_rebuild_filter_options()
	_apply_filter_and_sort()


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
	_filter_option.add_item("Filter: all")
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
		_filter_option.add_item(str(k))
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
				"price": float(lot.get("current_price", 0.0)),
				"seller": "seller#%s" % str(lot.get("seller_id", "?")),
				"end_time": str(lot.get("end_time", "")),
				"raw": lot,
			})
	else:
		for auc: Dictionary in _item_auctions_raw:
			var item_type: String = _item_type_for_row(auc)
			if not _item_tab_match(item_type):
				continue
			var slot_val: String = _item_slot_for_row(auc)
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
				"price": float(auc.get("current_price", 0.0)),
				"seller": "seller#%s" % str(auc.get("seller_id", "?")),
				"end_time": str(auc.get("end_time", "")),
				"item_type": item_type,
				"slot_type": slot_val,
				"raw": auc,
			})

	rows.sort_custom(func(a, b):
		if _current_tab == AuctionTab.HERO and not _sort_gen_btn.disabled:
			if int(a["gen"]) != int(b["gen"]):
				return int(a["gen"]) < int(b["gen"]) if _gen_sort_asc else int(a["gen"]) > int(b["gen"])
		return float(a["price"]) < float(b["price"]) if _price_sort_asc else float(a["price"]) > float(b["price"])
	)
	print("[AuctionScene] Filter applied: %d rows" % rows.size())
	_render_rows(rows)


func _render_rows(rows: Array[Dictionary]) -> void:
	_rendered_rows = rows
	_lots_list.clear()
	for row in rows:
		var line: String = "%s | %s | lvl %s | %.2f | %s | buy/bid | %s" % [
			"icon",
			str(row["display_name"]),
			str(row["gen"]),
			float(row["price"]),
			str(row["seller"]),
			_format_remaining(str(row["end_time"])),
		]
		_lots_list.add_item(line)

	if rows.is_empty():
		_status_label.text = "No lots for current tab/filter."
	else:
		_status_label.text = "Loaded %d rows." % rows.size()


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


func _on_sort_price_pressed() -> void:
	_price_sort_asc = not _price_sort_asc
	_sort_price_btn.text = "Sort by price %s" % ("↑" if _price_sort_asc else "↓")
	print("[AuctionScene] Sort applied: price %s" % _sort_price_btn.text)
	_apply_filter_and_sort()


func _on_sort_gen_pressed() -> void:
	if _sort_gen_btn.disabled:
		return
	_gen_sort_asc = not _gen_sort_asc
	_sort_gen_btn.text = "Sort lvl gen %s" % ("↑" if _gen_sort_asc else "↓")
	print("[AuctionScene] Sort applied: gen %s" % _sort_gen_btn.text)
	_apply_filter_and_sort()


func _on_lot_selected(index: int) -> void:
	if index < 0 or index >= _rendered_rows.size():
		return
	_selected_row = _rendered_rows[index]
	print("[AuctionScene] Selected lot changed id=%d kind=%s" % [int(_selected_row["id"]), str(_selected_row["kind"])])

	var details: Array[String] = []
	details.append("Name: %s" % str(_selected_row["display_name"]))
	details.append("Price: %.2f" % float(_selected_row["price"]))
	details.append("Seller: %s" % str(_selected_row["seller"]))
	details.append("End: %s" % str(_selected_row["end_time"]))
	if str(_selected_row["kind"]) == "hero":
		details.append("Gen: %d" % int(_selected_row["gen"]))
	else:
		details.append("Type: %s" % str(_selected_row.get("item_type", "")))
		details.append("Slot: %s" % str(_selected_row.get("slot_type", "")))

	_selected_detail.text = "\n".join(details)


func _on_buyout_pressed() -> void:
	if _selected_row.is_empty():
		return
	print("[AuctionScene] Buyout started id=%d kind=%s" % [int(_selected_row["id"]), str(_selected_row["kind"])])
	var path: String = ""
	if str(_selected_row["kind"]) == "hero":
		path = ApiRoutes.AUCTION_LOT_BUYOUT % int(_selected_row["id"])
	else:
		path = ApiRoutes.AUCTION_BUYOUT % int(_selected_row["id"])
	var result: Dictionary = await NetworkManager.post_json(path, {})
	if result.get("ok", false):
		print("[AuctionScene] Buyout success")
		_status_label.text = "Buyout success."
		_status_label.add_theme_color_override("font_color", Palette.TEXT_SUCCESS)
		await _reload_current_tab()
	else:
		var err := str(result.get("error", "Buyout failed."))
		print("[AuctionScene] Buyout failure: %s" % err)
		_status_label.text = err
		_status_label.add_theme_color_override("font_color", Palette.TEXT_DANGER)


func _on_bid_pressed() -> void:
	if _selected_row.is_empty():
		return
	var amount_s := _bid_amount_field.text.strip_edges()
	if not amount_s.is_valid_float():
		_status_label.text = "Bid amount must be numeric."
		_status_label.add_theme_color_override("font_color", Palette.TEXT_DANGER)
		return
	var amount: float = float(amount_s)
	if amount <= 0.0:
		_status_label.text = "Bid amount must be > 0."
		_status_label.add_theme_color_override("font_color", Palette.TEXT_DANGER)
		return

	print("[AuctionScene] Bid started id=%d kind=%s amount=%.2f" % [int(_selected_row["id"]), str(_selected_row["kind"]), amount])
	var payload: Dictionary = {"amount": amount}
	if str(_selected_row["kind"]) == "hero":
		payload["lot_id"] = int(_selected_row["id"])
	else:
		payload["auction_id"] = int(_selected_row["id"])
	var result: Dictionary = await NetworkManager.post_json(ApiRoutes.BIDS, payload)
	if result.get("ok", false):
		print("[AuctionScene] Bid success")
		_status_label.text = "Bid placed."
		_status_label.add_theme_color_override("font_color", Palette.TEXT_SUCCESS)
		await _reload_current_tab()
	else:
		var err := str(result.get("error", "Bid failed."))
		print("[AuctionScene] Bid failure: %s" % err)
		_status_label.text = err
		_status_label.add_theme_color_override("font_color", Palette.TEXT_DANGER)


func _reload_current_tab() -> void:
	if _current_tab == AuctionTab.HERO:
		await _load_hero_lots()
	else:
		await _load_item_auctions()
	_apply_filter_and_sort()


func _switch_chat_channel(channel: String) -> void:
	_current_chat_channel = channel
	_chat_messages.clear()
	_chat_messages.text = ""
	_general_tab_btn.set_pressed_no_signal(channel == "general")
	_trade_tab_btn.set_pressed_no_signal(channel == "trade")
	_private_tab_btn.set_pressed_no_signal(channel == "private")

	if channel == "private":
		_chat_messages.append_text("[color=#555555]Select a player to start private chat.[/color]\n")
		_chat_input.editable = false
		_send_btn.disabled = true
		ChatManager.disconnect_current()
		print("[AuctionScene] Chat tab loaded: private (no target)")
		return

	_chat_input.editable = true
	_send_btn.disabled = false
	var history: Array = await ChatManager.load_history(channel)
	for msg: Dictionary in history:
		_append_chat_message(msg)
	ChatManager.connect_channel(channel)
	print("[AuctionScene] Chat tab loaded: %s" % channel)


func _append_chat_message(data: Dictionary) -> void:
	var sender_name: String = str(data.get(
		"username",
		"User#%s" % str(data.get("sender_id", "?"))
	))
	var text: String = str(data.get("text", ""))
	_chat_messages.append_text("[color=#00d0ff]%s[/color]: %s\n" % [sender_name, text])


func _on_chat_message(channel: String, data: Dictionary) -> void:
	if channel == _current_chat_channel:
		_append_chat_message(data)


func _send_chat_message() -> void:
	var text := _chat_input.text.strip_edges()
	if text == "":
		return
	_chat_input.text = ""
	ChatManager.send_message(text)


func _on_general_tab() -> void:
	_switch_chat_channel("general")


func _on_trade_tab() -> void:
	_switch_chat_channel("trade")


func _on_private_tab() -> void:
	_switch_chat_channel("private")


func _on_send_chat() -> void:
	_send_chat_message()


func _on_chat_submitted(_text: String) -> void:
	_send_chat_message()


func _on_heroes_loaded(heroes: Array) -> void:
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
	label.text = "Failed to load heroes."
	label.add_theme_color_override("font_color", Palette.TEXT_DANGER)
	_hero_strip_row.add_child(label)


func _on_settings_pressed() -> void:
	print("[AuctionScene] Settings (no UIManager scene yet)")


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
	get_tree().quit()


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
	ChatManager.disconnect_current()
	if ChatManager.message_received.is_connected(_on_chat_message):
		ChatManager.message_received.disconnect(_on_chat_message)
	if HeroManager.heroes_loaded.is_connected(_on_heroes_loaded):
		HeroManager.heroes_loaded.disconnect(_on_heroes_loaded)
	if HeroManager.hero_load_failed.is_connected(_on_hero_load_failed):
		HeroManager.hero_load_failed.disconnect(_on_hero_load_failed)
