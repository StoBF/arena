extends RefCounted

## Canonical Arena V2 gameplay serialization shared with the Python server.

const SUPPORTED_ARENA_VERSION := 1
const FLOAT_PRECISION_SCALE := 1000000.0
const GAMEPLAY_FIELDS: Array[String] = [
	"arena_id", "arena_version", "units", "bounds", "spawn_zones",
	"obstacles", "terrain_zones", "cover_zones", "elevation_zones",
	"water_zones", "hazard_zones", "jumpable_barriers", "search_waypoints",
]
const ID_SORTED_GROUPS: Array[String] = [
	"spawn_zones", "obstacles", "terrain_zones", "cover_zones",
	"elevation_zones", "water_zones", "hazard_zones",
	"jumpable_barriers", "search_waypoints",
]


func canonical_payload(definition: Dictionary) -> Dictionary:
	var payload: Dictionary = {}
	for field: String in GAMEPLAY_FIELDS:
		if not definition.has(field):
			continue
		var normalized: Variant = _normalize_value(_strip_metadata(definition[field]), field)
		if field in ID_SORTED_GROUPS and normalized is Array:
			(normalized as Array).sort_custom(func(a: Variant, b: Variant) -> bool:
				return str((a as Dictionary).get("id", "")) < str((b as Dictionary).get("id", ""))
			)
		payload[field] = normalized
	return payload


func canonical_json(definition: Dictionary) -> String:
	return _encode_json(canonical_payload(definition))


func compute_checksum(definition: Dictionary) -> String:
	if _has_non_finite_number(definition):
		return ""
	var context := HashingContext.new()
	context.start(HashingContext.HASH_SHA256)
	context.update(canonical_json(definition).to_utf8_buffer())
	return "sha256:%s" % context.finish().hex_encode()


func finalize_definition(definition: Dictionary) -> Dictionary:
	var output: Dictionary = definition.duplicate(true)
	output["checksum"] = compute_checksum(output)
	return output


func validate_definition(definition: Dictionary) -> Dictionary:
	var arena_id: String = str(definition.get("arena_id", "")).strip_edges()
	var version: int = int(definition.get("arena_version", 0))
	var declared: String = str(definition.get("checksum", "")).strip_edges()
	if arena_id == "":
		return {"ok": false, "error": "Arena definition is missing arena_id."}
	if version != SUPPORTED_ARENA_VERSION:
		return {"ok": false, "error": "Unsupported arena version %d; supported=%d." % [version, SUPPORTED_ARENA_VERSION]}
	if str(definition.get("units", "")) != "cm":
		return {"ok": false, "error": "Arena coordinate units must be cm."}
	if _has_non_finite_number(definition):
		return {"ok": false, "error": "Arena definition contains unsupported NaN/Infinity coordinate or numeric value."}
	if declared == "":
		return {"ok": false, "error": "Arena definition is missing gameplay checksum."}
	var computed: String = compute_checksum(definition)
	if declared != computed:
		return {"ok": false, "error": "Arena gameplay checksum mismatch.", "declared_checksum": declared, "computed_checksum": computed}
	return {"ok": true, "arena_id": arena_id, "arena_version": version, "checksum": computed, "canonical_json": canonical_json(definition)}


func _has_non_finite_number(value: Variant) -> bool:
	if value is Dictionary:
		for child: Variant in (value as Dictionary).values():
			if _has_non_finite_number(child):
				return true
	elif value is Array:
		for child: Variant in value:
			if _has_non_finite_number(child):
				return true
	elif typeof(value) == TYPE_FLOAT:
		return is_nan(float(value)) or is_inf(float(value))
	return false


func _strip_metadata(value: Variant) -> Variant:
	if value is Dictionary:
		var output: Dictionary = {}
		var keys: Array = (value as Dictionary).keys()
		keys.sort_custom(func(a: Variant, b: Variant) -> bool: return str(a) < str(b))
		for raw_key: Variant in keys:
			var key: String = str(raw_key)
			if key in ["checksum", "client_metadata", "metadata"]:
				continue
			output[key] = _strip_metadata((value as Dictionary)[raw_key])
		return output
	if value is Array:
		var output_array: Array = []
		for item: Variant in value:
			output_array.append(_strip_metadata(item))
		return output_array
	return value


func _normalize_value(value: Variant, parent_key: String = "") -> Variant:
	if value is Dictionary:
		var output: Dictionary = {}
		var keys: Array = (value as Dictionary).keys()
		keys.sort_custom(func(a: Variant, b: Variant) -> bool: return str(a) < str(b))
		for raw_key: Variant in keys:
			var key: String = str(raw_key)
			output[key] = _normalize_value((value as Dictionary)[raw_key], key)
		return output
	if value is Array:
		var output_array: Array = []
		for item: Variant in value:
			output_array.append(_normalize_value(item, parent_key))
		if parent_key == "tags":
			output_array.sort_custom(func(a: Variant, b: Variant) -> bool: return str(a) < str(b))
		return output_array
	if typeof(value) == TYPE_FLOAT:
		var number: float = float(value)
		var rounded: float = round(number * FLOAT_PRECISION_SCALE) / FLOAT_PRECISION_SCALE
		if rounded == 0.0:
			return 0
		if rounded == floor(rounded):
			return int(rounded)
		return rounded
	return value


func _encode_json(value: Variant) -> String:
	if value is Dictionary:
		var keys: Array = (value as Dictionary).keys()
		keys.sort_custom(func(a: Variant, b: Variant) -> bool: return str(a) < str(b))
		var parts: Array[String] = []
		for raw_key: Variant in keys:
			var key: String = str(raw_key)
			parts.append("%s:%s" % [JSON.stringify(key), _encode_json((value as Dictionary)[raw_key])])
		return "{%s}" % ",".join(parts)
	if value is Array:
		var parts: Array[String] = []
		for item: Variant in value:
			parts.append(_encode_json(item))
		return "[%s]" % ",".join(parts)
	return JSON.stringify(value, "", false, false)
