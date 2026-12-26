extends RefCounted
## Durable client command identity only. Server owns prices, money and assets.
const GenerationIdentity := preload("res://scripts/generation/GenerationOperation.gd")
var storage_path: String


func _init(path := "user://market_operations.cfg") -> void:
	storage_path = path


static func valid_money(value: String) -> bool:
	var expression := RegEx.new()
	expression.compile("^[0-9]+(\\.[0-9]{1,2})?$")
	return expression.search(value) != null


static func positive_money(value: String) -> bool:
	return valid_money(value) and _minor_digits(value).length() <= 12 and not value.replace(".", "").lstrip("0").is_empty()


static func available(balance: String, reserved: String) -> String:
	if not valid_money(balance) or not valid_money(reserved):
		return "—"
	var left := _minor_digits(balance)
	var right := _minor_digits(reserved)
	var negative := left.length() < right.length() or (left.length() == right.length() and left < right)
	if negative:
		var swap := left
		left = right
		right = swap
	right = right.lpad(left.length(), "0")
	var result := ""
	var borrow := 0
	for index in range(left.length() - 1, -1, -1):
		var digit := int(left[index]) - int(right[index]) - borrow
		borrow = 1 if digit < 0 else 0
		result = str(digit + (10 if digit < 0 else 0)) + result
	result = result.lstrip("0").lpad(3, "0")
	return ("-" if negative else "") + result.left(-2) + "." + result.right(2)


static func _minor_digits(value: String) -> String:
	var pieces := value.split(".")
	return (pieces[0] + (pieces[1] if pieces.size() > 1 else "").rpad(2, "0")).lstrip("0").lpad(1, "0")


static func valid_command(command: Dictionary) -> bool:
	if not GenerationIdentity.valid_operation_id(str(command.get("operation_id", ""))):
		return false
	if command.get("kind") == "craft" and command.get("action") == "start":
		if not command.get("payload") is Dictionary or not command.get("asset_id") is int or int(command.asset_id) <= 0 or command.get("endpoint") != "/craft/start":
			return false
		var craft_payload: Dictionary = command.payload
		if craft_payload.get("recipe_id") != command.asset_id or not craft_payload.get("inputs") is Array or craft_payload.inputs.is_empty() or craft_payload.size() != 2:
			return false
		var seen := {}
		for raw: Variant in craft_payload.inputs:
			if not raw is Dictionary or raw.size() != 3:
				return false
			for key: String in ["item_instance_id", "expected_version", "quantity"]:
				if not raw.get(key) is int or int(raw[key]) <= 0:
					return false
			if seen.has(raw.item_instance_id):
				return false
			seen[raw.item_instance_id] = true
		return true
	if not str(command.get("kind", "")) in ["hero", "item"] or not str(command.get("action", "")) in ["list", "bid", "buyout", "cancel"]:
		return false
	if not command.get("payload") is Dictionary or not command.get("asset_id") is int or int(command.asset_id) <= 0:
		return false
	var payload: Dictionary = command.payload
	if command.action == "list":
		var price_key := "starting_price" if command.kind == "hero" else "start_price"
		var identity_key := "hero_id" if command.kind == "hero" else "item_instance_id"
		if int(payload.get(identity_key, 0)) != int(command.asset_id) or not positive_money(str(payload.get(price_key, ""))) or payload.get("duration") != 24:
			return false
		if command.kind == "item" and (int(payload.get("expected_version", 0)) <= 0 or payload.get("quantity") != 1):
			return false
		if payload.has("buyout_price") and not positive_money(str(payload.buyout_price)):
			return false
	elif command.action == "bid":
		if not positive_money(str(payload.get("amount", ""))) or int(payload.get("lot_id" if command.kind == "hero" else "auction_id", 0)) != int(command.asset_id):
			return false
	elif not payload.is_empty():
		return false
	var prefix := "/auctions/lots" if str(command.kind) == "hero" else "/auctions"
	var expected := prefix + ("" if str(command.kind) == "hero" else "/")
	if str(command.action) != "list":
		expected = "/bids/" if str(command.action) == "bid" else prefix + "/%d/%s" % [int(command.asset_id), "delete" if str(command.action) == "cancel" and str(command.kind) == "hero" else str(command.action)]
	return str(command.get("endpoint", "")) == expected


func load_pending(origin: String, user_id: int) -> Dictionary:
	var config := ConfigFile.new()
	var error := config.load(storage_path)
	if error == ERR_FILE_NOT_FOUND:
		return {"ok": true, "pending": {}}
	if error != OK:
		return {"ok": false}
	var pending: Variant = config.get_value("pending", GenerationIdentity.scope_key(origin, user_id), {})
	if not pending is Dictionary or (not pending.is_empty() and not valid_command(pending)):
		return {"ok": false}
	return {"ok": true, "pending": pending.duplicate(true)}


func begin(origin: String, user_id: int, intent: Dictionary) -> Dictionary:
	var existing := load_pending(origin, user_id)
	if not existing.get("ok", false) or origin.is_empty() or user_id <= 0:
		return {"ok": false}
	if not existing.pending.is_empty():
		return {"ok": true, "created": false, "pending": existing.pending}
	var command := intent.duplicate(true)
	command.operation_id = GenerationIdentity.new_operation_id()
	if not valid_command(command):
		return {"ok": false}
	var config := ConfigFile.new()
	var error := config.load(storage_path)
	if error != OK and error != ERR_FILE_NOT_FOUND:
		return {"ok": false}
	config.set_value("pending", GenerationIdentity.scope_key(origin, user_id), command)
	if config.save(storage_path) != OK:
		return {"ok": false}
	return {"ok": true, "created": true, "pending": command}


func acknowledge(origin: String, user_id: int, operation_id: String) -> bool:
	var pending := load_pending(origin, user_id)
	if not pending.get("ok", false) or str(pending.pending.get("operation_id", "")) != operation_id:
		return false
	var config := ConfigFile.new()
	if config.load(storage_path) != OK:
		return false
	config.erase_section_key("pending", GenerationIdentity.scope_key(origin, user_id))
	return config.save(storage_path) == OK


func history(origin: String, user_id: int) -> Array:
	var config := ConfigFile.new()
	if config.load(storage_path) != OK:
		return []
	var value: Variant = config.get_value("history", GenerationIdentity.scope_key(origin, user_id), [])
	return value.duplicate(true) if value is Array else []


func remember(origin: String, user_id: int, kind: String, lot_id: int) -> bool:
	if not kind in ["hero", "item"] or lot_id <= 0:
		return false
	var entries := history(origin, user_id)
	var entry := {"kind": kind, "id": lot_id}
	entries.erase(entry)
	entries.push_front(entry)
	if entries.size() > 100:
		entries.resize(100)
	var config := ConfigFile.new()
	var error := config.load(storage_path)
	if error != OK and error != ERR_FILE_NOT_FOUND:
		return false
	config.set_value("history", GenerationIdentity.scope_key(origin, user_id), entries)
	return config.save(storage_path) == OK


static func definitive_rejection(response: Dictionary) -> bool:
	return int(response.get("_status_code", 0)) in [400, 401, 403, 404, 410, 422]


static func detail_path(kind: String, lot_id: int) -> String:
	return ("/auctions/lots/%d" if kind == "hero" else "/auctions/%d") % lot_id


static func reconcile(get_json: Callable, command: Dictionary, user_id: int) -> Dictionary:
	# Ordinary refresh performs reads only. An explicit retry reuses this command.
	if user_id <= 0 or not valid_command(command):
		return _decision("check_status")
	var response: Dictionary
	if command.kind == "craft":
		response = await get_json.call("/craft/queue")
		if not response.get("ok", false) or not response.get("items") is Array:
			return _decision("check_status")
		for raw: Variant in response.items:
			if raw is Dictionary and str(raw.get("operation_key", "")) == str(command.operation_id):
				if int(raw.get("id", 0)) > 0 and int(raw.get("user_id", 0)) == user_id and int(raw.get("recipe_id", 0)) == int(command.asset_id):
					return _decision("completed", raw, false, true, true)
				return _decision("conflict")
		return _decision("not_admitted", {}, true, false, false, true)
	if command.action == "list":
		var path := "/auctions/lots/commands/%s" if command.kind == "hero" else "/auctions/commands/%s"
		response = await get_json.call(path % str(command.operation_id))
		if response.get("ok", false):
			var field := "hero_id" if command.kind == "hero" else "item_instance_id"
			if int(response.get("seller_id", 0)) == user_id and int(response.get(field, 0)) == int(command.asset_id):
				return _decision("completed", response, false, true, true)
		return _decision("not_admitted" if int(response.get("_status_code", 0)) == 404 else "check_status", {}, int(response.get("_status_code", 0)) == 404, false, false, int(response.get("_status_code", 0)) == 404)
	if command.action == "bid":
		var offset := 0
		while true:
			response = await get_json.call("/bids/?limit=100&offset=%d" % offset)
			if not response.get("ok", false) or not response.get("items") is Array:
				return {"resolved": false, "retry_allowed": false}
			for raw: Variant in response.items:
				if raw is Dictionary and str(raw.get("request_id", "")) == str(command.operation_id):
					var field := "lot_id" if command.kind == "hero" else "auction_id"
					if int(raw.get("bidder_id", 0)) == user_id and int(raw.get(field, 0)) == int(command.asset_id) and valid_money(str(raw.get("amount", ""))) and _minor_digits(str(raw.amount)) == _minor_digits(str(command.payload.amount)):
						return _decision("completed", raw, false, true, true)
					return {"resolved": false, "retry_allowed": false}
			offset += response.items.size()
			if offset >= int(response.get("total", offset)):
				return _decision("not_admitted", {}, true, false, false, true)
			if response.items.is_empty():
				return {"resolved": false, "retry_allowed": false}
	response = await get_json.call(detail_path(str(command.kind), int(command.asset_id)))
	if not response.get("ok", false) or int(response.get("id", 0)) != int(command.asset_id):
		return _decision("check_status")
	var status := str(response.get("status", "")).to_lower()
	var winner := int(response.get("winner_id") if response.get("winner_id") != null else 0)
	if command.action == "cancel":
		if status == "cancelled" and int(response.get("seller_id", 0)) == user_id:
			return _decision("completed", response, false, true, true)
		if status in ["sold", "finished", "expired_no_bids", "expired"]:
			return _decision("terminal_rejected", response, false, false, true)
		return _decision("not_admitted" if status == "active" else "check_status", response, status == "active", false, false, status == "active")
	if command.kind == "hero":
		if status == "active":
			return _decision("not_admitted", response, true, false, false, true)
		if status in ["sold", "finished", "cancelled", "expired_no_bids", "expired"]:
			var bought := winner == user_id and status in ["sold", "finished"]
			return _decision("completed" if bought else "terminal_rejected", response, false, bought, true)
		if status == "settlement_failed" and str(response.get("settlement_reason", "")) in ["CAPACITY", "BUYER_CAPACITY_EXCEEDED", "INSUFFICIENT_AVAILABLE_BALANCE"]:
			return _decision("terminal_rejected", response, false, false, true)
		return _decision("check_status", response)
	# A physical journal can survive a rolled-back settlement. The status text
	# alone proves neither completion nor which buyer/key may resume it.
	var journal: Dictionary = await get_json.call("/auctions/%d/settlement" % int(command.asset_id), PackedStringArray(["Idempotency-Key: " + str(command.operation_id)]))
	if not journal.get("ok", false):
		if int(journal.get("_status_code", 0)) == 404 and status == "active":
			return _decision("not_admitted", response, true, false, false, true)
		return _decision("conflict" if int(journal.get("_status_code", 0)) == 403 else "check_status", response)
	if journal.get("auction_id") == null or journal.get("settlement_id") == null or journal.get("item_instance_id") == null or response.get("item_instance_id") == null:
		return _decision("check_status", response)
	if int(journal.auction_id) != int(command.asset_id) or int(journal.settlement_id) <= 0 or int(journal.item_instance_id) <= 0 or int(journal.item_instance_id) != int(response.item_instance_id):
		return _decision("check_status", response)
	var journal_status := str(journal.get("status", ""))
	if str(journal.get("reason", "")) != "buyout":
		if journal_status == "succeeded" and status in ["sold", "finished", "cancelled", "expired_no_bids", "expired"]:
			return _decision("terminal_rejected", response, false, false, true)
		return _decision("check_status", response)
	if not journal.has("intent_matches") or not journal.get("intent_matches") is bool:
		return _decision("check_status", response)
	if journal.get("buyer_id") == null or int(journal.buyer_id) != user_id or journal.intent_matches != true:
		return _decision("conflict", response)
	if journal_status == "failed":
		var quoted := positive_money(str(journal.get("gross_amount", ""))) and valid_money(str(journal.get("fee_amount", ""))) and valid_money(str(journal.get("seller_net_amount", "")))
		var retry: bool = quoted and journal.get("retry_allowed") == true and status in ["active", "settlement_failed"]
		return _decision("recoverable" if retry else "check_status", response, retry)
	if journal_status == "pending":
		return _decision("pending", response)
	if journal_status == "succeeded" and status in ["sold", "finished"] and winner == user_id:
		return _decision("completed", response, false, true, true)
	return _decision("check_status", response)


static func _decision(state: String, row: Dictionary = {}, retry := false, accepted := false, acknowledge := false, rejection_can_ack := false) -> Dictionary:
	return {"state": state, "resolved": acknowledge, "accepted": accepted, "acknowledge": acknowledge, "retry_allowed": retry, "rejection_can_ack": rejection_can_ack, "retain_pending": not acknowledge, "row": row}
