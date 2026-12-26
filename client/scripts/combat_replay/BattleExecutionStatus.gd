extends RefCounted
const ArenaText := preload("res://scripts/arena/ArenaText.gd")
## Public job lifecycle only. This never grants combat or hero-life authority.

const CONTRACT := "execution_status_v1"
const FIELDS := ["contract", "job_id", "battle_uuid", "room_id", "state", "status_version", "terminal", "replay_available", "result_available", "error_code", "winner_team"]
const TELEMETRY := ["arena_key", "queued_at", "eligible_at", "queue_age_seconds", "wait_seconds", "attempt_count", "retry_count", "queue_position", "waiting_reason"]
const STATES := ["PREPARED", "QUEUED", "LEASED", "RUNNING", "RESULT_READY", "RETRY_PENDING", "RECOVERY_BLOCKED", "COMPLETED", "TECHNICAL_CANCELLED"]
const TERMINAL_STATES := ["COMPLETED", "TECHNICAL_CANCELLED"]
const MAX_EXACT_INTEGER := 9007199254740991

var _status: Dictionary = {}


static func _positive_integer(value: Variant) -> bool:
	if typeof(value) != TYPE_INT and typeof(value) != TYPE_FLOAT:
		return false
	return is_finite(float(value)) and value > 0 and value <= MAX_EXACT_INTEGER and float(value) == floor(float(value))


static func validate(value: Variant, expected_room_id: int) -> Dictionary:
	if not value is Dictionary:
		return {"ok": false, "reason": "invalid_execution_status"}
	var raw: Dictionary = value
	for key in raw:
		if key not in FIELDS and key not in TELEMETRY:
			return {"ok": false, "reason": "unknown_execution_fields"}
	for field in ["queue_age_seconds", "wait_seconds", "attempt_count", "retry_count"]:
		if raw.has(field) and (not (raw[field] is int or raw[field] is float) or not is_finite(float(raw[field])) or float(raw[field]) < 0):
			return {"ok": false, "reason": "invalid_execution_telemetry"}
	if raw.get("queue_position") != null and not _positive_integer(raw.queue_position):
		return {"ok": false, "reason": "invalid_queue_position"}
	for field in FIELDS:
		if not raw.has(field):
			return {"ok": false, "reason": "missing_execution_field"}
	if raw.contract != CONTRACT or not raw.state is String or not STATES.has(raw.state):
		return {"ok": false, "reason": "unsupported_execution_status"}
	for field in ["job_id", "battle_uuid"]:
		if not raw[field] is String or raw[field].strip_edges().is_empty() or raw[field].length() > 128:
			return {"ok": false, "reason": "invalid_execution_identity"}
	if not _positive_integer(raw.room_id) or int(raw.room_id) != expected_room_id or not _positive_integer(raw.status_version):
		return {"ok": false, "reason": "invalid_execution_revision_or_room"}
	for field in ["terminal", "replay_available", "result_available"]:
		if typeof(raw[field]) != TYPE_BOOL:
			return {"ok": false, "reason": "invalid_execution_flags"}
	if raw.terminal != TERMINAL_STATES.has(raw.state):
		return {"ok": false, "reason": "invalid_execution_terminality"}
	if raw.error_code != null and (not raw.error_code is String or raw.error_code.is_empty()):
		return {"ok": false, "reason": "invalid_execution_error"}
	if raw.winner_team != null and (not raw.winner_team is String or not ["a", "b", "draw"].has(raw.winner_team)):
		return {"ok": false, "reason": "invalid_execution_winner"}
	if raw.replay_available and not raw.result_available:
		return {"ok": false, "reason": "uncommitted_replay"}
	if not raw.terminal and (raw.result_available or raw.replay_available or raw.winner_team != null):
		return {"ok": false, "reason": "uncommitted_execution_result"}
	if raw.terminal and not raw.result_available:
		return {"ok": false, "reason": "missing_committed_result"}
	if raw.state == "TECHNICAL_CANCELLED" and (raw.winner_team != null or raw.error_code == null):
		return {"ok": false, "reason": "invalid_technical_cancellation"}
	if raw.state == "COMPLETED" and raw.error_code != null:
		return {"ok": false, "reason": "invalid_completed_result"}
	var admitted := raw.duplicate(true)
	admitted.room_id = int(raw.room_id)
	admitted.status_version = int(raw.status_version)
	return {"ok": true, "status": admitted}


func accept(value: Variant, expected_room_id: int) -> Dictionary:
	var checked := validate(value, expected_room_id)
	if not checked.ok:
		return checked
	var next: Dictionary = checked.status
	if not _status.is_empty():
		for field in ["job_id", "battle_uuid", "room_id"]:
			if next[field] != _status[field]:
				return {"ok": false, "reason": "execution_identity_changed"}
		if next.status_version < _status.status_version:
			return {"ok": true, "applied": false, "reason": "late_execution_status"}
		if next.status_version == _status.status_version:
			for field in FIELDS:
				if next[field] != _status[field]:
					return {"ok": false, "reason": "conflicting_execution_revision"}
			_status = next
			return {"ok": true, "applied": false, "reason": "duplicate_execution_status"}
		if _status.terminal:
			return {"ok": false, "reason": "terminal_execution_changed"}
	_status = next
	return {"ok": true, "applied": true}


func snapshot() -> Dictionary:
	return _status.duplicate(true)


func reset() -> void:
	_status = {}


func has_status() -> bool:
	return not _status.is_empty()


func technical_cancelled() -> bool:
	return _status.get("state", "") == "TECHNICAL_CANCELLED"


func message() -> String:
	match _status.get("state", ""):
		"PREPARED", "QUEUED":
			return ArenaText.text("arena_execution_queued")
		"LEASED", "RUNNING":
			return ArenaText.text("arena_execution_running")
		"RESULT_READY":
			return ArenaText.text("arena_execution_saving")
		"RETRY_PENDING":
			return ArenaText.text("arena_execution_retry")
		"RECOVERY_BLOCKED":
			return ArenaText.text("arena_execution_blocked")
		"COMPLETED":
			return ArenaText.text("arena_execution_complete")
		"TECHNICAL_CANCELLED":
			return ArenaText.text("arena_execution_cancelled")
	return ArenaText.text("arena_execution_waiting")
