extends SceneTree

const CombatReplayLaunchResolverScript := preload("res://scripts/combat_replay/CombatReplayLaunchResolver.gd")

var _manifest_response: Dictionary = {}
var _events_response: Dictionary = {}
var _checkpoints_response: Dictionary = {}


func _initialize() -> void:
	call_deferred("_run_tests")


func _run_tests() -> void:
	var exit_code: int = 0
	if not await _test_prefers_real_backend_payload():
		exit_code = 1
	elif not await _test_falls_back_to_fixture_when_manifest_request_fails():
		exit_code = 1
	elif not await _test_preserves_non_fixture_fallback_when_backend_requests_fail():
		exit_code = 1

	if exit_code == 0:
		print("[CombatReplayLaunchResolverTest] All tests passed.")
	quit(exit_code)


func _test_prefers_real_backend_payload() -> bool:
	_manifest_response = {
		"ok": true,
		"battle_uuid": "battle-real-001",
		"manifest": {
			"battle_uuid": "battle-real-001",
			"room_id": 41,
			"summary": {"status": "completed"},
		},
	}
	_events_response = {
		"ok": true,
		"battle_uuid": "battle-real-001",
		"events": [
			{"seq": 0, "tick": 0, "event_type": "BATTLE_STARTED", "payload": {}},
			{"seq": 1, "tick": 1, "event_type": "BATTLE_ENDED", "payload": {}},
		],
	}
	_checkpoints_response = {
		"ok": true,
		"battle_uuid": "battle-real-001",
		"checkpoints": [
			{"tick": 0, "seq_after": 0, "metadata": {"checkpoint_kind": "initial"}},
			{"tick": 1, "seq_after": 2, "metadata": {"checkpoint_kind": "final"}},
		],
	}

	var resolver: CombatReplayLaunchResolverScript = CombatReplayLaunchResolverScript.new(
		Callable(self, "_manifest_stub"),
		Callable(self, "_events_stub"),
		Callable(self, "_checkpoints_stub"),
	)
	var fallback_payload: Dictionary = {
		"room_id": 41,
		"winner_team": "a",
		"result": {},
		"data_source": "debug_fixture_fallback",
		"debug_reason": "fixture fallback",
	}
	var result_payload: Dictionary = {
		"room_id": 41,
		"winner_team": "a",
	}

	var payload: Dictionary = await resolver.resolve_launch_payload(41, result_payload, fallback_payload)
	if not _expect(str(payload.get("data_source", "")) == "backend.replay_endpoints", "Expected backend replay payload to be preferred."):
		return false
	var replay_inputs_variant: Variant = payload.get("replay_inputs", {})
	if not _expect(replay_inputs_variant is Dictionary, "Expected replay_inputs dictionary in backend payload."):
		return false
	var replay_inputs: Dictionary = replay_inputs_variant as Dictionary
	if not _expect(replay_inputs.has("manifest"), "Expected backend payload to include manifest."):
		return false
	if not _expect(replay_inputs.has("events"), "Expected backend payload to include events."):
		return false
	if not _expect(replay_inputs.has("checkpoints"), "Expected backend payload to include checkpoints."):
		return false
	return true


func _test_falls_back_to_fixture_when_manifest_request_fails() -> bool:
	_manifest_response = {
		"ok": false,
		"_status_code": 404,
		"error": "Replay manifest not found",
	}
	_events_response = {}
	_checkpoints_response = {}

	var resolver: CombatReplayLaunchResolverScript = CombatReplayLaunchResolverScript.new(
		Callable(self, "_manifest_stub"),
		Callable(self, "_events_stub"),
		Callable(self, "_checkpoints_stub"),
	)
	var fallback_payload: Dictionary = {
		"room_id": 42,
		"winner_team": "b",
		"result": {},
		"data_source": "debug_fixture_fallback",
		"debug_reason": "No replay manifest/events payload is present in GET /battle/room/{room_id}/result.",
	}
	var payload: Dictionary = await resolver.resolve_launch_payload(
		42,
		{"room_id": 42, "winner_team": "b"},
		fallback_payload,
	)
	if not _expect(str(payload.get("data_source", "")) == "debug_fixture_fallback", "Expected debug fixture fallback when manifest request fails."):
		return false
	if not _expect(str(payload.get("debug_reason", "")).find("Replay manifest request failed.") >= 0, "Expected manifest failure reason to be preserved in debug fallback payload."):
		return false
	return true


func _test_preserves_non_fixture_fallback_when_backend_requests_fail() -> bool:
	_manifest_response = {
		"ok": false,
		"_status_code": 500,
		"error": "manifest boom",
	}
	_events_response = {}
	_checkpoints_response = {}

	var resolver: CombatReplayLaunchResolverScript = CombatReplayLaunchResolverScript.new(
		Callable(self, "_manifest_stub"),
		Callable(self, "_events_stub"),
		Callable(self, "_checkpoints_stub"),
	)
	var fallback_payload: Dictionary = {
		"room_id": 43,
		"winner_team": "a",
		"result": {},
		"data_source": "result.replay_inputs",
		"replay_inputs": {
			"manifest": {"battle_uuid": "embedded-43"},
			"events": {"events": []},
		},
	}
	var payload: Dictionary = await resolver.resolve_launch_payload(
		43,
		{"room_id": 43, "winner_team": "a"},
		fallback_payload,
	)
	if not _expect(str(payload.get("data_source", "")) == "result.replay_inputs", "Expected embedded replay inputs fallback to be preserved."):
		return false
	if not _expect(str(payload.get("fallback_reason", "")).find("Replay manifest request failed.") >= 0, "Expected fallback_reason when backend replay request fails."):
		return false
	return true


func _manifest_stub(_room_id: int) -> Dictionary:
	return _manifest_response.duplicate(true)


func _events_stub(_battle_uuid: String) -> Dictionary:
	return _events_response.duplicate(true)


func _checkpoints_stub(_battle_uuid: String) -> Dictionary:
	return _checkpoints_response.duplicate(true)


func _expect(condition: bool, message: String) -> bool:
	if condition:
		return true
	push_error("[CombatReplayLaunchResolverTest] %s" % message)
	return false
