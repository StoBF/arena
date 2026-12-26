extends RefCounted
## One durable generation intent per authenticated account and server origin.
## No credentials, public seed, hero attributes or client-side outcome are stored.

const MAX_BOOST_AMOUNT := 2000 # Server/app/core/generation_config.py: BOOST_MAX_SPEND
var storage_path: String


func _init(path: String = "user://generation_operations.cfg") -> void:
	storage_path = path


static func scope_key(origin: String, user_id: int) -> String:
	return (origin + "\n" + str(user_id)).sha256_text()


static func valid_operation_id(value: String) -> bool:
	var parts := value.split("-")
	if parts.size() != 5:
		return false
	var lengths := [8, 4, 4, 4, 12]
	for index in range(parts.size()):
		if parts[index].length() != lengths[index] or not parts[index].is_valid_hex_number(false):
			return false
	return true


static func new_operation_id() -> String:
	var bytes := Crypto.new().generate_random_bytes(16)
	if bytes.size() != 16:
		return ""
	bytes[6] = (bytes[6] & 15) | 64
	bytes[8] = (bytes[8] & 63) | 128
	var hex := bytes.hex_encode()
	return "%s-%s-%s-%s-%s" % [hex.substr(0, 8), hex.substr(8, 4), hex.substr(12, 4), hex.substr(16, 4), hex.substr(20, 12)]


func load_pending(origin: String, user_id: int) -> Dictionary:
	var config := ConfigFile.new()
	var error := config.load(storage_path)
	if error == ERR_FILE_NOT_FOUND:
		return {"ok": true, "pending": {}}
	if error != OK:
		return {"ok": false}
	var raw: Variant = config.get_value("pending", scope_key(origin, user_id), {})
	if not raw is Dictionary:
		return {"ok": false}
	var pending: Dictionary = raw
	if pending.is_empty():
		return {"ok": true, "pending": {}}
	if not valid_operation_id(str(pending.get("operation_id", ""))) or not ["en", "uk", "pl"].has(pending.get("locale")):
		return {"ok": false}
	var boost: Variant = pending.get("boost_amount")
	if not boost is int or boost < 0 or boost > MAX_BOOST_AMOUNT:
		return {"ok": false}
	return {"ok": true, "pending": pending.duplicate(true)}


func begin(origin: String, user_id: int, locale: String, boost: int) -> Dictionary:
	var saved := load_pending(origin, user_id)
	if not saved.get("ok", false) or user_id <= 0 or origin.is_empty():
		return {"ok": false}
	if not saved.pending.is_empty():
		return {"ok": true, "created": false, "pending": saved.pending}
	if not ["en", "uk", "pl"].has(locale) or boost < 0 or boost > MAX_BOOST_AMOUNT:
		return {"ok": false}
	var operation_id := new_operation_id()
	if operation_id.is_empty():
		return {"ok": false}
	var pending := {"operation_id": operation_id, "locale": locale, "boost_amount": boost}
	var config := ConfigFile.new()
	var error := config.load(storage_path)
	if error != OK and error != ERR_FILE_NOT_FOUND:
		return {"ok": false}
	config.set_value("pending", scope_key(origin, user_id), pending)
	if config.save(storage_path) != OK:
		return {"ok": false}
	return {"ok": true, "created": true, "pending": pending}


func acknowledge(origin: String, user_id: int, operation_id: String) -> bool:
	var saved := load_pending(origin, user_id)
	if not saved.get("ok", false) or str(saved.pending.get("operation_id", "")) != operation_id:
		return false
	var config := ConfigFile.new()
	if config.load(storage_path) != OK:
		return false
	config.erase_section_key("pending", scope_key(origin, user_id))
	return config.save(storage_path) == OK


static func receipt_matches(receipt: Dictionary, pending: Dictionary) -> bool:
	var request: Variant = receipt.get("request")
	var hero: Variant = receipt.get("hero")
	if receipt.get("status") != "COMPLETED" or receipt.get("operation_id") != pending.get("operation_id") or not request is Dictionary or not hero is Dictionary:
		return false
	var boost: Variant = request.get("boost_amount")
	if not (boost is int or boost is float) or not is_finite(float(boost)) or float(boost) != floor(float(boost)):
		return false
	return request.get("locale") == pending.get("locale") and int(boost) == int(pending.get("boost_amount", -1)) and int(hero.get("id", 0)) > 0
