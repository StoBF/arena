extends RefCounted

## Resolves replay launch payloads, preferring real backend replay endpoints and
## preserving injected/result replay payloads. Debug fixture fallback is explicit.

const USE_DEBUG_FIXTURE_FALLBACK := false
const ReplayCompatibilityScript := preload("res://scripts/combat_replay/ReplayCompatibility.gd")

var _manifest_fetcher: Callable
var _events_fetcher: Callable
var _checkpoints_fetcher: Callable


func _init(
	manifest_fetcher: Callable = Callable(),
	events_fetcher: Callable = Callable(),
	checkpoints_fetcher: Callable = Callable(),
) -> void:
	_manifest_fetcher = manifest_fetcher
	_events_fetcher = events_fetcher
	_checkpoints_fetcher = checkpoints_fetcher


func is_debug_fixture_fallback_enabled() -> bool:
	return USE_DEBUG_FIXTURE_FALLBACK


func resolve_launch_payload(
	room_id: int,
	result_payload: Dictionary,
	fallback_payload: Dictionary,
) -> Dictionary:
	if room_id <= 0:
		return _apply_fallback_reason(
			room_id,
			fallback_payload,
			"Replay manifest request skipped: invalid room_id.",
		)

	var manifest_response: Dictionary = await _request_room_replay_manifest(room_id)
	if not bool(manifest_response.get("ok", false)):
		return _apply_fallback_reason(
			room_id,
			fallback_payload,
			"Replay manifest request failed.",
		)

	var manifest: Dictionary = _extract_manifest_dict(manifest_response)
	if manifest.is_empty():
		return _apply_fallback_reason(
			room_id,
			fallback_payload,
			"Replay manifest response was missing a manifest payload.",
		)

	var battle_uuid: String = _extract_battle_uuid(manifest_response, manifest)
	var expected_id := str(result_payload.get("battle_uuid", ""))
	if expected_id.is_empty() and result_payload.get("execution") is Dictionary:
		expected_id = str(result_payload.execution.get("battle_uuid", ""))
	if (int(result_payload.get("room_id", room_id)) != room_id
			or not _same_battle(manifest_response, room_id, battle_uuid)
			or not _same_battle(manifest, room_id, battle_uuid)
			or (not expected_id.is_empty() and expected_id != battle_uuid)):
		return {"ok": false, "code": "REPLAY_IDENTITY_CHANGED"}
	if battle_uuid == "":
		return _apply_fallback_reason(
			room_id,
			fallback_payload,
			"Replay manifest response was missing battle_uuid.",
		)

	# Compatibility is checked before requesting the potentially large event
	# stream.  Minimal injected debug responses predate the version contract and
	# are left to the loader's explicit bounded legacy adapter.
	var compatibility: Dictionary = ReplayCompatibilityScript.new().evaluate_manifest(manifest)
	var compatibility_code := str(compatibility.get("code", ""))
	if not bool(compatibility.get("ok", false)) and compatibility_code != ReplayCompatibilityScript.VERSION_MISSING:
		print("[CombatReplayLaunchResolver] Replay manifest rejected before event download code=%s error=%s" % [
			compatibility_code,
			str(compatibility.get("error", compatibility.get("message", "Replay compatibility failed."))),
		])
		return {
			"ok": false,
			"code": compatibility_code,
			"error": str(compatibility.get("error", compatibility.get("message", "Replay compatibility failed."))),
			"compatibility": compatibility,
		}

	var events_response: Dictionary = await _request_replay_events(battle_uuid)
	if not _same_battle(events_response, room_id, battle_uuid):
		return {"ok": false, "code": "REPLAY_IDENTITY_CHANGED"}
	if not bool(events_response.get("ok", false)):
		return _apply_fallback_reason(
			room_id,
			fallback_payload,
			"Replay events request failed.",
		)
	if not _has_events_payload(events_response):
		return _apply_fallback_reason(
			room_id,
			fallback_payload,
			"Replay events response was missing an events array.",
		)

	var checkpoints_payload: Variant = null
	var checkpoints_response: Dictionary = await _request_replay_checkpoints(battle_uuid)
	if not _same_battle(checkpoints_response, room_id, battle_uuid):
		return {"ok": false, "code": "REPLAY_IDENTITY_CHANGED"}
	if bool(checkpoints_response.get("ok", false)):
		if _has_checkpoints_payload(checkpoints_response):
			checkpoints_payload = checkpoints_response
		else:
			print("[CombatReplayLaunchResolver] Replay checkpoints response was missing a checkpoints array; continuing without checkpoints.")
	else:
		var checkpoint_status: int = int(checkpoints_response.get("_status_code", 0))
		if checkpoint_status != 404:
			print("[CombatReplayLaunchResolver] Replay checkpoints request failed battle_uuid=%s status=%s error=%s; continuing without checkpoints." % [
				battle_uuid,
				str(checkpoints_response.get("_status_code", "")),
				str(checkpoints_response.get("error", "")),
			])

	return _build_backend_launch_payload(
		room_id,
		battle_uuid,
		result_payload,
		manifest,
		events_response,
		checkpoints_payload,
	)


static func _same_battle(packet: Dictionary, room_id: int, battle_uuid: String) -> bool:
	if packet.has("battle_uuid") and str(packet.battle_uuid) != battle_uuid:
		return false
	return packet.get("room_id") == null or int(packet.room_id) == room_id


func _request_room_replay_manifest(room_id: int) -> Dictionary:
	print("[CombatReplayLaunchResolver] Replay manifest request start room_id=%d" % room_id)
	var response: Dictionary = await _request_or_invoke(
		_manifest_fetcher,
		ApiRoutes.BATTLE_ROOM_REPLAY_MANIFEST % room_id,
		room_id,
	)
	if bool(response.get("ok", false)):
		var manifest: Dictionary = _extract_manifest_dict(response)
		var battle_uuid: String = _extract_battle_uuid(response, manifest)
		print("[CombatReplayLaunchResolver] Replay manifest request success room_id=%d battle_uuid=%s" % [
			room_id,
			battle_uuid,
		])
	else:
		print("[CombatReplayLaunchResolver] Replay manifest request failure room_id=%d status=%s error=%s" % [
			room_id,
			str(response.get("_status_code", "")),
			str(response.get("error", "")),
		])
	return response


func _request_replay_events(battle_uuid: String) -> Dictionary:
	print("[CombatReplayLaunchResolver] Replay events request start battle_uuid=%s" % battle_uuid)
	var response: Dictionary = await _request_or_invoke(
		_events_fetcher,
		ApiRoutes.COMBAT_REPLAY_EVENTS % battle_uuid,
		battle_uuid,
	)
	if bool(response.get("ok", false)):
		var event_count: int = 0
		var events_variant: Variant = response.get("events", [])
		if events_variant is Array:
			event_count = (events_variant as Array).size()
		print("[CombatReplayLaunchResolver] Replay events request success battle_uuid=%s event_count=%d" % [
			battle_uuid,
			event_count,
		])
	else:
		print("[CombatReplayLaunchResolver] Replay events request failure battle_uuid=%s status=%s error=%s" % [
			battle_uuid,
			str(response.get("_status_code", "")),
			str(response.get("error", "")),
		])
	return response


func _request_replay_checkpoints(battle_uuid: String) -> Dictionary:
	print("[CombatReplayLaunchResolver] Replay checkpoints request start battle_uuid=%s" % battle_uuid)
	var response: Dictionary = await _request_or_invoke(
		_checkpoints_fetcher,
		ApiRoutes.COMBAT_REPLAY_CHECKPOINTS % battle_uuid,
		battle_uuid,
	)
	if bool(response.get("ok", false)):
		var checkpoint_count: int = 0
		var checkpoints_variant: Variant = response.get("checkpoints", [])
		if checkpoints_variant is Array:
			checkpoint_count = (checkpoints_variant as Array).size()
		print("[CombatReplayLaunchResolver] Replay checkpoints request success battle_uuid=%s checkpoint_count=%d" % [
			battle_uuid,
			checkpoint_count,
		])
	else:
		print("[CombatReplayLaunchResolver] Replay checkpoints request failure battle_uuid=%s status=%s error=%s" % [
			battle_uuid,
			str(response.get("_status_code", "")),
			str(response.get("error", "")),
		])
	return response


func _request_or_invoke(fetcher: Callable, path: String, argument: Variant) -> Dictionary:
	if fetcher.is_valid():
		var injected_response: Variant = fetcher.call(argument)
		if injected_response is Dictionary:
			return (injected_response as Dictionary).duplicate(true)
		return {
			"ok": false,
			"error": "Injected replay fetcher did not return a Dictionary.",
		}
	var network_manager: Object = _get_network_manager()
	if network_manager == null:
		return {
			"ok": false,
			"error": "NetworkManager autoload is unavailable.",
		}
	var response: Variant = await network_manager.call("get_json", path)
	if response is Dictionary:
		return (response as Dictionary).duplicate(true)
	return {
		"ok": false,
		"error": "NetworkManager.get_json did not return a Dictionary.",
	}


func _get_network_manager() -> Object:
	var main_loop: MainLoop = Engine.get_main_loop()
	var scene_tree: SceneTree = main_loop as SceneTree
	if scene_tree == null or scene_tree.root == null:
		return null
	return scene_tree.root.get_node_or_null("NetworkManager")


func _build_backend_launch_payload(
	room_id: int,
	battle_uuid: String,
	result_payload: Dictionary,
	manifest: Dictionary,
	events_payload: Dictionary,
	checkpoints_payload: Variant = null,
) -> Dictionary:
	var replay_inputs: Dictionary = {
		"manifest": manifest.duplicate(true),
		"events": events_payload.duplicate(true),
	}
	if checkpoints_payload is Dictionary:
		replay_inputs["checkpoints"] = (checkpoints_payload as Dictionary).duplicate(true)

	print("[CombatReplayLaunchResolver] Replay launch will use real backend payload room_id=%d battle_uuid=%s data_source=backend.replay_endpoints" % [
		room_id,
		battle_uuid,
	])
	return {
		"room_id": room_id,
		"battle_uuid": battle_uuid,
		"winner_team": str(result_payload.get("winner_team", "")),
		"result": result_payload.duplicate(true),
		"data_source": "backend.replay_endpoints",
		"replay_inputs": replay_inputs,
	}


func _apply_fallback_reason(room_id: int, fallback_payload: Dictionary, failure_reason: String) -> Dictionary:
	var source: String = str(fallback_payload.get("data_source", "")).strip_edges()
	if not fallback_payload.is_empty() and source != "debug_fixture_fallback":
		var payload: Dictionary = fallback_payload.duplicate(true)
		payload["fallback_reason"] = failure_reason
		print("[CombatReplayLaunchResolver] Replay launch using non-backend replay payload room_id=%d data_source=%s reason=%s" % [
			room_id,
			source,
			failure_reason,
		])
		return payload

	if USE_DEBUG_FIXTURE_FALLBACK:
		var debug_payload: Dictionary = fallback_payload.duplicate(true)
		debug_payload["room_id"] = int(debug_payload.get("room_id", room_id))
		debug_payload["data_source"] = "debug_fixture_fallback"
		var existing_debug_reason: String = str(debug_payload.get("debug_reason", "")).strip_edges()
		debug_payload["debug_reason"] = failure_reason if existing_debug_reason == "" else "%s %s" % [
			failure_reason,
			existing_debug_reason,
		]
		print("[CombatReplayLaunchResolver] Replay launch using debug fixture fallback room_id=%d data_source=debug_fixture_fallback reason=%s" % [
			room_id,
			failure_reason,
		])
		return debug_payload

	print("[CombatReplayLaunchResolver] Replay data unavailable room_id=%d reason=%s debug_fixture_fallback_enabled=false" % [
		room_id,
		failure_reason,
	])
	return {}


func _extract_manifest_dict(response: Dictionary) -> Dictionary:
	var manifest_variant: Variant = response.get("manifest", {})
	if manifest_variant is Dictionary and not manifest_variant.is_empty():
		return (manifest_variant as Dictionary).duplicate(true)
	if response.has("battle_uuid") and response.has("summary"):
		return response.duplicate(true)
	return {}


func _extract_battle_uuid(response: Dictionary, manifest: Dictionary) -> String:
	return str(response.get("battle_uuid", manifest.get("battle_uuid", ""))).strip_edges()


func _has_events_payload(response: Dictionary) -> bool:
	return response.get("events", null) is Array


func _has_checkpoints_payload(response: Dictionary) -> bool:
	return response.get("checkpoints", null) is Array
