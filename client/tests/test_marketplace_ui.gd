extends Node
## Controlled delayed transport/state tests. No HTTP, wallet, DB or real sale.
const Operation := preload("res://scripts/auction/MarketOperation.gd")
const Words := preload("res://scripts/ui/experience/ExperienceText.gd")
const OWNER := 71

## What the server answers when one player sends too many actions.
const LIMITED := {"ok": false, "_status_code": 429, "detail": {"code": "TOO_MANY_ACTIONS", "retry_after_seconds": 7, "message": "Too many attempts. Wait 7 s and try again."}}

class BettingFixture extends "res://scripts/arena/BettingPanel.gd":
	var posts: Array[Dictionary] = []
	var answer: Dictionary = {}
	var quote := {"available_balance": "1000", "can_bet": true, "offers": [{"id": 5, "market_type": "pvp_outcome", "state": "OPEN", "deadline": "2099-01-01T00:00:00", "odds": {"a": "1.8000", "b": "1.8000"}, "odds_version": "v1", "limits": {"min_stake": 1, "max_stake": 1000, "account_liability": 5000, "market_payout": 50000}}]}
	func refresh() -> void:
		apply_quote(quote)
	func _post_ticket(ticket: Dictionary) -> Dictionary:
		posts.append(ticket.duplicate(true))
		await get_tree().process_frame
		return answer.duplicate(true)

class MarketFixture extends "res://scenes/auction/AuctionScene.gd":
	var origin := "http://127.0.0.1:1"
	var gets: Array[String] = []
	var posts: Array[Dictionary] = []
	var lots: Dictionary = {}
	var bids: Array = []
	var settlement: Dictionary = {}
	var response_status := 0
	var limited := false
	var get_headers: Array[Dictionary] = []
	var lose_response := false
	var commit_post := true
	var fail_reads := false
	var account := {"ok": true, "id": 71, "balance": "1000.00", "reserved": "25.50"}
	func _connect_signals() -> void:
		AppState.session_changed.connect(_market_session_changed)
	func _load_initial_data() -> void:
		pass
	func _refresh_owned_heroes() -> void:
		pass
	func _market_origin() -> String:
		return origin
	func _market_get(endpoint: String, _headers: PackedStringArray = PackedStringArray()) -> Dictionary:
		gets.append(endpoint)
		get_headers.append({"endpoint": endpoint, "headers": _headers})
		var result := {"ok": false, "_status_code": 404}
		if fail_reads:
			result = {"ok": false, "_status_code": 0}
		elif endpoint == "/auth/me":
			result = account.duplicate(true)
		elif endpoint.begins_with("/bids/?"):
			result = {"ok": true, "items": bids.duplicate(true), "total": bids.size()}
		elif endpoint == "/auctions/lots?limit=100&offset=0" or endpoint == "/auctions/?limit=100&offset=0":
			result = {"ok": true, "items": [], "total": 0}
		elif endpoint.ends_with("/settlement"):
			result = settlement.duplicate(true) if not settlement.is_empty() else {"ok": true, "settlement_id": 99, "auction_id": 7, "item_instance_id": 801, "buyer_id": int(account.id), "reason": "buyout", "intent_matches": true, "retry_allowed": false, "status": "succeeded", "gross_amount": "100.00", "fee_amount": "0.00", "seller_net_amount": "100.00"}
		elif lots.has(endpoint):
			result = lots[endpoint].duplicate(true)
		await get_tree().process_frame
		return result
	func _market_post(endpoint: String, payload: Dictionary, headers: PackedStringArray) -> Dictionary:
		posts.append({"endpoint": endpoint, "payload": payload.duplicate(true), "headers": headers})
		if limited:
			await get_tree().process_frame
			return LIMITED.duplicate(true)
		if commit_post:
			if endpoint.ends_with("/buyout"):
				var path := endpoint.trim_suffix("/buyout")
				lots[path].status = "finished" if path.begins_with("/auctions/lots/") else "sold"
				lots[path].winner_id = int(account.id)
				if not settlement.is_empty():
					settlement.status = "succeeded"
					settlement.retry_allowed = false
			elif endpoint == "/bids/":
				var row := payload.duplicate(true)
				row.bidder_id = 71
				row.id = 102
				bids.append(row)
		await get_tree().process_frame
		return {"ok": false, "_status_code": response_status} if lose_response else {"ok": true}

class ListingFixture extends "res://scenes/hero/HeroSellDialog.gd":
	var origin := "http://127.0.0.1:1"
	var gets: Array[String] = []
	var posts: Array[Dictionary] = []
	var saved: Dictionary = {}
	var read_responses: Dictionary = {}
	var commit_post := true
	var lose_response := false
	var limited := false
	func _market_origin() -> String:
		return origin
	func _market_get(endpoint: String, _headers: PackedStringArray = PackedStringArray()) -> Dictionary:
		gets.append(endpoint)
		await get_tree().process_frame
		return read_responses[endpoint].duplicate(true) if read_responses.has(endpoint) else (saved.duplicate(true) if not saved.is_empty() else {"ok": false, "_status_code": 404})
	func _market_post(endpoint: String, payload: Dictionary, headers: PackedStringArray) -> Dictionary:
		posts.append({"endpoint": endpoint, "payload": payload.duplicate(true), "headers": headers})
		if limited:
			await get_tree().process_frame
			return LIMITED.duplicate(true)
		if commit_post:
			saved = {"ok": true, "id": 900, "seller_id": 71, "hero_id": payload.get("hero_id", null), "item_instance_id": payload.get("item_instance_id", null), "status": "active"}
		await get_tree().process_frame
		return {"ok": false, "_status_code": 0} if lose_response else saved.duplicate(true)

var checks := 0
var failures: Array[String] = []
var serial := 0


func _ready() -> void:
	call_deferred("_run")


func _check(value: bool, label: String) -> void:
	checks += 1
	if not value:
		failures.append(label)
		push_error(label)


func _store() -> RefCounted:
	serial += 1
	return Operation.new("user://market-fixture-%d.cfg" % serial)


func _hero() -> Dictionary:
	return {"id": 777, "name": "Saved generated hero", "hero_generation_level": 2, "stats": {"defense": 17}, "skills": [{"skill_code": "mvp_short_pulse", "skill_power": 13, "power_value": 13, "stamina_cost_value": 6, "cooldown_value": 2.0, "catalog": {"skill_family": "COMBAT", "target_team": "ENEMY", "target_type": "SINGLE", "cast_type": "INSTANT"}, "effects": [{"effect_type": "damage", "effect_target": "health", "effect_value": 13}]}]}


func _lot(kind := "hero", id := 7) -> Dictionary:
	return {"ok": true, "id": id, "hero_id": 777, "item_instance_id": 801, "seller_id": 72, "status": "active", "winner_id": null, "starting_price": "100.00", "start_price": "100.00", "current_price": "100.00", "buyout_price": "100.00", "end_time": "2099-01-01T00:00:00", "hero": {"id": 777, "name": "Slim summary"}, "hero_detail": _hero(), "item": {"id": 1, "name": "DEMO // Graphite helmet 2772ac56", "type": "equipment", "slot_type": "helmet", "bonus_defense": 3}, "item_instance": {"id": 801, "template_item_id": 1}, "test_kind": kind}


func _market(owner := OWNER) -> MarketFixture:
	AppState.store_tokens("controlled-market-token", "controlled-refresh")
	# The fixture overrides every market transport. Keep the real autoload's
	# background chat polling from sending fixture credentials to a live server.
	NetworkManager._auth_state = "recovering"
	AppState.set_user({"id": owner, "balance": "1000.00", "reserved": "25.50"})
	var node: Variant = load("res://scenes/auction/AuctionScene.tscn").instantiate()
	node.set_script(MarketFixture)
	node._operation_store = _store()
	add_child(node)
	node.account.id = owner
	node.lots = {"/auctions/lots/7": _lot(), "/auctions/7": _lot("item"), "/auctions/lots/8": _lot("hero", 8)}
	return node


func _listing() -> ListingFixture:
	var node: Variant = load("res://scenes/hero/HeroSellDialog.tscn").instantiate()
	node.set_script(ListingFixture)
	node._operation_store = _store()
	add_child(node)
	return node


func _settle() -> void:
	for frame in range(24):
		await get_tree().process_frame


func _run() -> void:
	get_tree().root.size = Vector2i(1280, 720)
	var restart_phase := OS.get_environment("ARENA_MARKET_R1_RESTART_PHASE")
	if not restart_phase.is_empty():
		await _run_native_restart_phase(restart_phase)
		return
	for invalid: String in ["NaN", "inf", "1e3", "1.234", "-1", "0", ""]:
		_check(not Operation.positive_money(invalid), "invalid/nonfinite/nondecimal input rejected: " + invalid)
	_check(Operation.available("900719925474099312345.67", "12.34") == "900719925474099312333.33", "available balance display uses exact decimal strings beyond binary float/int64")
	_check(Operation.available("10.00", "12.50") == "-2.50" and Operation.available("5", "0") == "5.00", "decimal borrow and zero fractions are exact")
	var store := _store()
	var intent := {"action": "buyout", "kind": "hero", "asset_id": 7, "endpoint": "/auctions/lots/7/buyout", "payload": {}}
	var initial: Dictionary = store.begin("origin", OWNER, intent)
	var repeated: Dictionary = store.begin("origin", OWNER, intent)
	_check(initial.created and not repeated.created and initial.pending == repeated.pending, "same-frame duplicate intent retains one persisted crypto UUID")
	_check(Operation.new(store.storage_path).load_pending("origin", OWNER).pending == initial.pending, "new process/store restores exact command")
	_check(store.load_pending("other-origin", OWNER).pending.is_empty() and store.load_pending("origin", OWNER + 1).pending.is_empty(), "pending command is account and origin scoped")
	var config := ConfigFile.new()
	config.load(store.storage_path)
	config.set_value("pending", Operation.GenerationIdentity.scope_key("origin", OWNER), {"bad": true})
	config.save(store.storage_path)
	_check(not store.load_pending("origin", OWNER).ok and not store.begin("origin", OWNER, intent).ok, "corrupt pending state blocks fresh intent")
	await _check_too_many_attempts()
	var market := _market()
	await market._select_historical_lot("hero", 7)
	_check(market._detail_known and market._selected_hero_info_panel._name_label.text.contains("Saved generated hero"), "normal detail GET renders full saved hero instead of slim list summary")
	_check(market._selected_hero_info_panel._skills_label.text.contains("13"), "market profile renders saved generated ability power")
	await market._select_historical_lot("item", 7)
	_check(market._selected_detail.text.contains("801") and market._selected_detail.text.contains(Words.text("equipment_modifier") % ["DEF", 3]), "physical lot detail distinguishes instance and canonical three-letter modifiers")
	market.lose_response = true
	market._execute_buyout()
	market._execute_buyout()
	_check(market.posts.size() == 1 and market._auction_command_pending, "rapid duplicate purchase sends one command")
	await _settle()
	_check(market._pending_operation.is_empty() and market._last_market_operation.accepted and market._selected_row.raw.status == "sold", "lost purchase response reconciles terminal winner without another POST")
	_check(market.posts.size() == 1 and market._selected_detail.text.contains("99"), "settlement receipt renders after read-only reconciliation")
	await market._execute_buyout()
	_check(market.posts.size() == 1, "terminal listing cannot produce a replacement purchase")
	await market._select_historical_lot("hero", 7)
	market.commit_post = false
	market._execute_buyout()
	await _settle()
	var pending := market._pending_operation.duplicate(true)
	_check(not pending.is_empty() and market._retry_allowed and not market._retry_button.disabled, "unconfirmed active purchase remains persisted with explicit same-intent retry")
	var replayed := _market()
	replayed._operation_store = market._operation_store
	await replayed._refresh_market()
	_check(replayed.posts.is_empty() and replayed._pending_operation == pending, "scene/process recovery and ordinary Refresh use GETs only")
	await replayed._reconcile_pending()
	replayed._retry_pending()
	await _settle()
	_check(replayed.posts.size() == 1 and replayed.posts[0].headers == PackedStringArray(["Idempotency-Key: " + str(pending.operation_id)]) and replayed._pending_operation.is_empty(), "explicit retry after recovery reuses original UUID")
	replayed.queue_free()
	await get_tree().process_frame
	market._pending_operation.clear()
	market._operation_store = _store()
	market.commit_post = true
	await market._select_historical_lot("hero", 7)
	market._execute_buyout()
	market._select_historical_lot("hero", 8)
	await _settle()
	_check(int(market._selected_row.id) == 8 and market._last_market_operation.accepted, "late purchase result cannot replace another selected lot")
	for change: String in ["owner", "token", "origin"]:
		market._operation_store = _store()
		market._load_pending_operation()
		market.lots["/auctions/lots/7"] = _lot()
		await market._select_historical_lot("hero", 7)
		market._execute_buyout()
		if change == "owner":
			AppState.set_user({"id": OWNER + 1})
		elif change == "token":
			AppState.store_tokens("new-controlled-token", "controlled-refresh")
			NetworkManager._auth_state = "recovering"
		else:
			market.origin += "/changed"
		await _settle()
		_check(market._selected_row.is_empty() and not market._detail_known and not market._auction_command_pending and not market._refresh_button.disabled, "late operation clears stale authority and leaves Refresh after " + change)
		AppState.set_user({"id": OWNER, "balance": "1000.00", "reserved": "25.50"})
	market.queue_free()
	await get_tree().process_frame
	var listing := _listing()
	listing.open_for_hero_details(_hero())
	listing._starting_field.text = "100.00"
	listing._buyout_field.text = "100.00"
	listing.lose_response = true
	listing._on_list_pressed()
	listing._on_list_pressed()
	await _settle()
	_check(listing.posts.size() == 1 and int(listing._last_listing.id) == 900 and listing._pending_operation.is_empty(), "lost listing response resolves owner-scoped durable command without a second listing")
	_check(listing.gets[0].begins_with("/auctions/lots/commands/"), "hero listing lookup uses exact accepted owner-scoped route")
	listing.queue_free()
	await get_tree().process_frame
	var unknown := _listing()
	unknown.commit_post = false
	unknown.lose_response = true
	unknown.open_for_hero_details(_hero())
	unknown._starting_field.text = "100.00"
	unknown._buyout_field.text = "100.00"
	await unknown._on_list_pressed()
	var listing_intent := unknown._pending_operation.duplicate(true)
	_check(not listing_intent.is_empty() and unknown._retry_allowed and not unknown._starting_field.editable, "unconfirmed listing retains immutable price/key and locks another intent")
	var reopened := _listing()
	reopened._operation_store = unknown._operation_store
	reopened.open_for_hero_details(_hero())
	_check(reopened.posts.is_empty() and reopened._pending_operation == listing_intent, "listing restart/navigation never silently sends another POST")
	await reopened._on_reconcile_pressed()
	await reopened._on_list_pressed()
	_check(reopened.posts.size() == 1 and reopened.posts[0].headers == PackedStringArray(["Idempotency-Key: " + str(listing_intent.operation_id)]), "explicit listing retry reuses original persisted UUID after lookup")
	reopened.queue_free()
	unknown.queue_free()
	await get_tree().process_frame
	var stale := _listing()
	stale.open_for_hero_details(_hero())
	stale._starting_field.text = "100.00"
	stale._on_list_pressed()
	stale.origin = "http://127.0.0.1:2"
	await _settle()
	_check(stale._last_listing.is_empty() and not stale._listing_pending and stale._hero_id == 0 and stale._list_btn.disabled, "late listing from old server clears stale asset authority without stranding Cancel")
	stale.queue_free()
	await get_tree().process_frame
	for locale: String in ["en", "uk", "pl"]:
		Words.Language.set_locale(locale)
		var localized := _listing()
		localized.open_for_hero_details(_hero())
		await _settle()
		_check(Rect2(Vector2.ZERO, Vector2(get_tree().root.size)).encloses(localized._list_btn.get_global_rect()), "normal listing action fits 1280x720 in " + locale)
		_check(localized._title.text == Words.text("market_list_hero") and localized._rules_label.text == Words.text("market_rules"), "rendered actual duration/zero-fee listing labels in " + locale)
		var material := {"id": 801, "version": 1, "owner_user_id": OWNER, "location_type": "WAREHOUSE", "template": {"id": 2, "name": "Alloy", "type": "material", "slot_type": "artifact"}}
		localized.open_for_item(material)
		localized._starting_field.text = "30.00"
		await localized._on_list_pressed()
		_check(localized.posts.size() == 1 and localized.posts[0].payload.item_instance_id == 801 and localized.posts[0].payload.quantity == 1, "owned physical material can enter existing market listing flow in " + locale)
		material.stack_qty = 2
		localized.open_for_item(material)
		localized._starting_field.text = "30.00"
		await localized._on_list_pressed()
		_check(localized.posts.size() == 1 and localized._status.text == Words.text("market_whole_instance_only"), "unsupported material stack cannot submit a partial listing in " + locale)
		localized.queue_free()
		await get_tree().process_frame
	await get_tree().process_frame
	await _test_recoverable_physical_buyout()
	print("[MarketplaceUITest] checks=%d failures=%d; controlled transport/state fixtures, no HTTP/DB/sales" % [checks, failures.size()])
	get_tree().quit(0 if failures.is_empty() else 1)


func _test_recoverable_physical_buyout() -> void:
	var scene := _market()
	var original_store: RefCounted = scene._operation_store
	var owner := OWNER
	var lot_id := 7
	var fixture_path := OS.get_environment("ARENA_MARKET_R1_API_FIXTURE")
	var recorded: Dictionary = {}
	if not fixture_path.is_empty():
		recorded = JSON.parse_string(FileAccess.get_file_as_string(fixture_path))
		owner = int(recorded.ids.buyer)
		lot_id = int(recorded.ids.auction)
		AppState.set_user({"id": owner, "balance": "1000.00", "reserved": "0.00"})
		scene.account = {"ok": true, "id": owner, "balance": "1000.00", "reserved": "0.00"}
	var intent := {"action": "buyout", "kind": "item", "asset_id": lot_id, "endpoint": "/auctions/%d/buyout" % lot_id, "payload": {}}
	var begun: Dictionary = original_store.begin(scene.origin, owner, intent)
	var command: Dictionary = begun.pending.duplicate(true)
	if not recorded.is_empty():
		command.operation_id = str(recorded.operation_id)
		var config := ConfigFile.new()
		config.load(original_store.storage_path)
		config.set_value("pending", Operation.GenerationIdentity.scope_key(scene.origin, owner), command)
		config.save(original_store.storage_path)
		scene.lots["/auctions/%d" % lot_id] = recorded.authenticated_auction.duplicate(true)
		scene.settlement = recorded.authenticated_settlement.duplicate(true)
	else:
		scene.lots["/auctions/7"].status = "settlement_failed"
		scene.lots["/auctions/7"].settlement_reason = "buyout"
		scene.lots["/auctions/7"].winner_id = null
		scene.settlement = {"settlement_id": 99, "item_instance_id": 801, "intent_matches": true, "retry_allowed": true, "ok": true, "auction_id": 7, "status": "failed", "reason": "buyout", "seller_id": 72, "buyer_id": owner, "gross_amount": "100.00", "fee_amount": "0.00", "seller_net_amount": "100.00", "policy_code": "seller_bps_0_v1", "attempt_count": 1, "settled_at": null}
	scene._load_pending_operation()
	var checked: Dictionary = await Operation.reconcile(scene._market_get, command, owner)
	await scene._reconcile_pending()
	var reloaded: Dictionary = Operation.new(original_store.storage_path).load_pending(scene.origin, owner)
	var evidence := {"method": "controlled authenticated-response fixture; actual production GDScript; no HTTP/PG/fault injection", "recorded_api_fixture": fixture_path, "command": command, "failed_auction": scene.lots["/auctions/%d" % lot_id], "failed_journal_response": scene.settlement, "shared_reconcile": checked, "after_actual_AuctionScene_reconcile": reloaded, "post_count": scene.posts.size()}
	var file := FileAccess.open(OS.get_environment("LOCALAPPDATA").path_join("failed-physical-reconcile.json"), FileAccess.WRITE)
	file.store_string(JSON.stringify(evidence, "  ") + "\n")
	file.close()
	_check(not checked.get("resolved", false), "recoverable physical failure is not a completed or terminal rejected command")
	_check(reloaded.get("pending", {}) == command, "actual AuctionScene reconciliation retains exact durable original key K")
	_check(scene.posts.is_empty(), "status reconciliation does not write or automatically retry")
	if scene.settlement.has("intent_matches"):
		await _exercise_retained_intent(scene, command, owner, lot_id)
	scene.queue_free()
	await get_tree().process_frame


func _exercise_retained_intent(scene: MarketFixture, command: Dictionary, owner: int, lot_id: int) -> void:
	var original_store: RefCounted = scene._operation_store
	var auction: Dictionary = scene.lots["/auctions/%d" % lot_id].duplicate(true)
	var journal := scene.settlement.duplicate(true)
	_check(scene._retry_allowed and scene._status_label.text == Words.text("market_recoverable"), "matched failed physical journal retains K and offers explicit original-intent retry")
	_check(scene.get_headers.any(func(row: Dictionary): return str(row.endpoint).ends_with("/settlement") and row.headers == PackedStringArray(["Idempotency-Key: " + str(command.operation_id)])), "authenticated status lookup forwards original key without requesting another buyer's key")
	var fresh := _market(owner)
	fresh._operation_store = Operation.new(original_store.storage_path)
	fresh.lots["/auctions/%d" % lot_id] = auction.duplicate(true)
	fresh.settlement = journal.duplicate(true)
	await fresh._refresh_market()
	await fresh._reconcile_pending()
	_check(fresh._pending_operation == command and fresh.posts.is_empty(), "fresh store and scene plus Refresh/Check status retain exact K without writes")
	fresh.commit_post = false
	fresh.lose_response = true
	fresh.response_status = 422
	await fresh._retry_pending()
	_check(fresh._operation_store.load_pending(fresh.origin, owner).pending == command and fresh._retry_allowed, "typed POST rejection cannot discard an admitted recoverable journal intent")
	fresh.settlement.status = "pending"
	fresh.settlement.retry_allowed = false
	await fresh._reconcile_pending()
	_check(fresh._pending_operation == command and not fresh._retry_allowed and fresh._status_label.text == Words.text("market_pending"), "physical pending journal retains intent and exposes Check status only")
	fresh.settlement = journal.duplicate(true)
	fresh.settlement.intent_matches = false
	fresh.settlement.status = "succeeded"
	fresh.lots["/auctions/%d" % lot_id].status = "sold"
	fresh.lots["/auctions/%d" % lot_id].winner_id = owner
	await fresh._reconcile_pending()
	_check(fresh._pending_operation == command and not fresh._retry_allowed and fresh._status_label.text == Words.text("market_conflict"), "wrong original key cannot authorize retry or silently discard intent")
	fresh.lots["/auctions/%d" % lot_id] = auction.duplicate(true)
	fresh.settlement = journal.duplicate(true)
	fresh.settlement.buyer_id = owner + 1
	await fresh._reconcile_pending()
	_check(fresh._pending_operation == command and not fresh._retry_allowed, "another buyer's failed intent cannot authorize this buyer's retry")
	fresh.settlement = journal.duplicate(true)
	fresh.settlement.reason = "expired"
	await fresh._reconcile_pending()
	_check(fresh._pending_operation == command and not fresh._retry_allowed, "failed expiry cannot be treated as a resumable client buyout")
	fresh.settlement = journal.duplicate(true)
	fresh.fail_reads = true
	await fresh._reconcile_pending()
	_check(fresh._pending_operation == command and not fresh._retry_allowed, "unavailable or ambiguous status read retains original intent without retry eligibility")
	fresh.fail_reads = false
	# The other shared caller must not acknowledge the physical purchase either.
	var dialog := _listing()
	dialog._operation_store = Operation.new(original_store.storage_path)
	dialog.read_responses["/auctions/%d" % lot_id] = auction.duplicate(true)
	dialog.read_responses["/auctions/%d/settlement" % lot_id] = journal.duplicate(true)
	dialog.open_for_hero_details(_hero())
	await dialog._on_reconcile_pressed()
	_check(dialog._operation_store.load_pending(fresh.origin, owner).pending == command and not dialog._pending_operation.is_empty(), "HeroSellDialog shared non-list reconciliation cannot acknowledge recoverable physical K")
	dialog.queue_free()
	await get_tree().process_frame
	fresh.settlement = journal.duplicate(true)
	await fresh._reconcile_pending()
	fresh.commit_post = true
	fresh.response_status = 0
	var posts_before := fresh.posts.size()
	await fresh._retry_pending()
	_check(fresh.posts.size() == posts_before + 1 and fresh.posts.back().endpoint == command.endpoint and fresh.posts.back().payload == command.payload and fresh.posts.back().headers == PackedStringArray(["Idempotency-Key: " + str(command.operation_id)]), "explicit retry uses the exact original key, endpoint and body")
	_check(fresh._pending_operation.is_empty() and fresh._last_market_operation.accepted and fresh._last_market_operation.command == command, "lost response after successful original retry acknowledges only matched succeeded purchase")
	await fresh._retry_pending()
	_check(fresh.posts.size() == posts_before + 1, "completed original operation does not trigger another UI retry")
	# The typed failure text has the separate terminal hero meaning.
	for reason: String in ["BUYER_CAPACITY_EXCEEDED", "INSUFFICIENT_AVAILABLE_BALANCE"]:
		fresh._operation_store = _store()
		var intent := {"action": "buyout", "kind": "hero", "asset_id": 7, "endpoint": "/auctions/lots/7/buyout", "payload": {}}
		var begun: Dictionary = fresh._operation_store.begin(fresh.origin, owner, intent)
		fresh.lots["/auctions/lots/7"].status = "settlement_failed"
		fresh.lots["/auctions/lots/7"].settlement_reason = reason
		fresh._load_pending_operation()
		await fresh._reconcile_pending()
		_check(fresh._operation_store.load_pending(fresh.origin, owner).pending.is_empty() and not fresh._last_market_operation.accepted, "hero terminal failure remains acknowledged rejection: " + reason)
	# Acceptance of LIST does not depend on subsequent settlement success.
	fresh._operation_store = _store()
	var list_intent := {"action": "list", "kind": "item", "asset_id": int(auction.item_instance_id), "endpoint": "/auctions/", "payload": {"item_instance_id": int(auction.item_instance_id), "expected_version": 1, "quantity": 1, "duration": 24, "start_price": "10.00"}}
	var begun: Dictionary = fresh._operation_store.begin(fresh.origin, owner, list_intent)
	var listed := auction.duplicate(true)
	listed.seller_id = owner
	fresh.lots["/auctions/commands/" + str(begun.pending.operation_id)] = listed
	fresh._load_pending_operation()
	await fresh._reconcile_pending()
	_check(fresh._pending_operation.is_empty() and fresh._last_market_operation.accepted, "accepted LIST is complete even when later physical settlement failed")
	for locale: String in ["en", "uk", "pl"]:
		Words.Language.set_locale(locale)
		_check(Words.text("market_recoverable") != "market_recoverable" and Words.text("market_check_status") != "market_check_status" and Words.text("market_conflict") != "market_conflict", "recoverable/pending/conflict labels available in " + locale)
	fresh.queue_free()
	await get_tree().process_frame


func _check_too_many_attempts() -> void:
	var words := {"en": "Too many attempts, wait 7 s.", "uk": "Забагато спроб, зачекай 7 с.", "pl": "Zbyt wiele prób, poczekaj 7 s."}
	for locale: String in words:
		Words.Language.set_locale(locale)
		_check(Words.limit_notice(LIMITED) == words[locale], "wait message in " + locale)
	Words.Language.set_locale("uk")
	_check(Words.limit_notice({"ok": false, "_status_code": 429, "error": "Rate limit exceeded: 5 per 1 minute"}).is_empty() and Words.limit_notice({"ok": false, "_status_code": 400, "detail": "no"}).is_empty(), "other refusals keep their own text")
	for action: String in ["bid", "buyout"]:
		var market := _market()
		await market._select_historical_lot("hero", 7)
		market._bid_amount_field.text = "150.00"
		market.limited = true
		await market._begin_market_command(action)
		_check(market._status_label.text == words.uk, action + ": the player reads how long to wait")
		await _settle()
		_check(market.posts.size() == 1 and market._retry_allowed and not market._pending_operation.is_empty(), action + ": the game does not repeat the refused command by itself")
		market.limited = false
		await market._retry_pending()
		_check(market.posts.size() == 2 and market.posts[0] == market.posts[1] and market._last_market_operation.accepted, action + ": the player's own retry sends the same command")
		market.queue_free()
	var dialog := _listing()
	dialog.open_for_hero_details(_hero())
	dialog._starting_field.text = "100.00"
	dialog.limited = true
	await dialog._on_list_pressed()
	await _settle()
	_check(dialog._status.text == words.uk and dialog.posts.size() == 1 and not dialog._list_btn.disabled, "listing: wait message, no automatic repeat, retry is possible")
	dialog.limited = false
	await dialog._on_list_pressed()
	_check(dialog.posts.size() == 2 and dialog.posts[0] == dialog.posts[1] and dialog._pending_operation.is_empty(), "listing: the player's own retry sends the same command")
	dialog.queue_free()
	var bets := BettingFixture.new()
	add_child(bets)
	bets.refresh()
	bets.answer = LIMITED
	bets._review()
	bets._send()
	bets._send()
	await _settle()
	_check(bets.posts.size() == 1 and bets._status.text == words.uk, "battle bet: one request and the wait message")
	bets.refresh()
	_check(bets._status.text == words.uk, "battle bet: the message outlives the two-second refresh")
	bets._limit_until = 0
	bets.refresh()
	_check(bets._status.text.is_empty() and bets.posts.size() == 1, "battle bet: the message goes away, nothing was sent again")
	bets.answer = {"ok": true, "locked_odds": "1.8000"}
	bets._review()
	await bets._send()
	_check(bets.posts.size() == 2 and bets.posts[0] == bets.posts[1], "battle bet: the player's own retry keeps the same request key")
	bets.queue_free()
	await get_tree().process_frame


func _run_native_restart_phase(phase: String) -> void:
	# Two separate native processes share the actual ConfigFile; HTTP remains controlled.
	var fixture_path := OS.get_environment("ARENA_MARKET_R1_API_FIXTURE")
	var recorded: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(fixture_path))
	var owner := int(recorded.ids.buyer)
	var lot_id := int(recorded.ids.auction)
	var scene := _market(owner)
	scene._operation_store = Operation.new("user://r1-native-pending.cfg")
	scene.lots["/auctions/%d" % lot_id] = recorded.authenticated_auction.duplicate(true)
	scene.settlement = recorded.authenticated_settlement.duplicate(true)
	var command: Dictionary
	if phase == "producer":
		var intent := {"action": "buyout", "kind": "item", "asset_id": lot_id, "endpoint": "/auctions/%d/buyout" % lot_id, "payload": {}}
		var begun: Dictionary = scene._operation_store.begin(scene.origin, owner, intent)
		command = begun.pending.duplicate(true)
		command.operation_id = str(recorded.operation_id)
		var config := ConfigFile.new()
		config.load(scene._operation_store.storage_path)
		config.set_value("pending", Operation.GenerationIdentity.scope_key(scene.origin, owner), command)
		_check(config.save(scene._operation_store.storage_path) == OK, "producer persists original recorded K to actual user ConfigFile")
	else:
		command = scene._operation_store.load_pending(scene.origin, owner).pending
		_check(command.get("operation_id") == recorded.operation_id and int(command.get("asset_id", 0)) == lot_id, "second native process reloads original K and lot from first process filesystem")
	scene._load_pending_operation()
	await scene._refresh_market()
	await scene._reconcile_pending()
	_check(scene._pending_operation == command and scene._retry_allowed and scene.posts.is_empty(), "native " + phase + " read-only Refresh/Check preserves failed original intent")
	var before: Dictionary = scene._operation_store.load_pending(scene.origin, owner)
	if phase == "consumer":
		scene.lose_response = true
		await scene._retry_pending()
		_check(scene.posts.size() == 1 and scene.posts[0].headers == PackedStringArray(["Idempotency-Key: " + str(recorded.operation_id)]) and scene.posts[0].endpoint == command.endpoint and scene.posts[0].payload == command.payload, "second native process explicit retry sends exact original command once")
		_check(scene._pending_operation.is_empty() and scene._last_market_operation.accepted, "matched succeeded response acknowledges original persisted K after native restart")
	var receipt := {"method": "controlled transport; two real native Godot processes and shared ConfigFile; no HTTP/PG/fault-restart E2E", "phase": phase, "process_id": OS.get_process_id(), "recorded_api_fixture": fixture_path, "command": command, "before_explicit_retry": before, "after": scene._operation_store.load_pending(scene.origin, owner), "posts": scene.posts, "checks": checks, "failures": failures}
	var file := FileAccess.open(OS.get_environment("LOCALAPPDATA").path_join("native-" + phase + ".json"), FileAccess.WRITE)
	file.store_string(JSON.stringify(receipt, "  ") + "\n")
	file.close()
	scene.queue_free()
	await get_tree().process_frame
	print("[MarketplaceUINativeRestartTest] checks=%d failures=%d; phase=%s controlled transport, actual ConfigFile" % [checks, failures.size(), phase])
	get_tree().quit(0 if failures.is_empty() else 1)
