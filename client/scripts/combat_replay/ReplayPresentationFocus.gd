extends RefCounted

## Deterministic replay-camera focus policy.  It consumes only authoritative
## replay ticks/events and never changes combatant positions or arena rules.

const MODE_ACTION_FOCUS := "ACTION_FOCUS"
const MODE_ACTIVE_CLUSTER := "ACTIVE_CLUSTER"
const MODE_TACTICAL_OVERVIEW := "TACTICAL_OVERVIEW"
const MODE_LAST_SURVIVOR := "LAST_SURVIVOR"

var action_window_ticks: int = 90
var action_focus_dwell_ticks: int = 18
var cluster_distance_cm: float = 800.0

var _recent_activity: Dictionary = {}
var _mode: String = MODE_TACTICAL_OVERVIEW
var _mode_until_tick: int = 0
var _focus_ids: Array[String] = []
var _reason: String = "reset"
var _last_tick: int = 0


func reset() -> void:
	_recent_activity.clear()
	_mode = MODE_TACTICAL_OVERVIEW
	_mode_until_tick = 0
	_focus_ids.clear()
	_reason = "reset"
	_last_tick = 0


func record_event(event: Dictionary) -> void:
	var event_type := str(event.get("event_type", "")).to_upper()
	var tick := int(event.get("tick", _last_tick))
	_last_tick = max(_last_tick, tick)
	var payload: Dictionary = event.get("payload", {}) if event.get("payload", {}) is Dictionary else {}
	var actor := _first_id(event, payload, ["actor_combatant_id", "source_combatant_id", "combatant_id", "attacker_id", "caster_id"])
	var target := _first_id(event, payload, ["primary_target_combatant_id", "target_combatant_id", "target_id", "victim_id", "defender_id"])
	if target == "":
		var target_ids: Array = event.get("target_ids", []) as Array
		if not target_ids.is_empty():
			target = str(target_ids[0]).strip_edges()
	var active := event_type in [
		"ATTACK_START", "BASIC_ATTACK_START", "ATTACK", "DAMAGE", "HAZARD_DAMAGE",
		"HEAL", "DODGE", "MISS", "SKILL_CAST_START", "SKILL_CAST_COMMIT",
		"PROJECTILE_SPAWNED", "PROJECTILE_IMPACT", "TARGET_LOCKED", "TARGET_SPOTTED",
		"TARGET_REVEALED", "KILL", "DEATH",
	]
	if not active:
		return
	if actor != "":
		var previous_actor: Dictionary = _recent_activity.get(actor, {}) as Dictionary
		if target == "":
			target = str(previous_actor.get("target_id", ""))
		_recent_activity[actor] = {"tick": tick, "target_id": target, "event_type": event_type, "score": _event_score(event_type)}
	if target != "":
		var target_row: Dictionary = _recent_activity.get(target, {}) as Dictionary
		target_row["tick"] = tick
		target_row["target_id"] = actor
		target_row["event_type"] = event_type
		target_row["score"] = max(int(target_row.get("score", 0)), _event_score(event_type) - 1)
		_recent_activity[target] = target_row


func select_focus(snapshots: Array, current_tick: int) -> Dictionary:
	_last_tick = max(_last_tick, current_tick)
	var live: Array[Dictionary] = []
	var by_id: Dictionary = {}
	for raw: Variant in snapshots:
		if not raw is Dictionary:
			continue
		var snapshot: Dictionary = raw as Dictionary
		var combatant_id := str(snapshot.get("combatant_id", "")).strip_edges()
		if combatant_id == "":
			continue
		by_id[combatant_id] = snapshot
		if not bool(snapshot.get("is_dead", false)) and str(snapshot.get("state", "")) != "dead":
			live.append(snapshot)
	live.sort_custom(func(a: Dictionary, b: Dictionary) -> bool:
		return str(a.get("combatant_id", "")) < str(b.get("combatant_id", ""))
	)

	var desired_mode := MODE_TACTICAL_OVERVIEW
	var desired_ids: Array[String] = []
	var reason := "live_overview"
	if live.size() == 1:
		desired_mode = MODE_LAST_SURVIVOR
		desired_ids = [str(live[0].get("combatant_id", ""))]
		reason = "single_live_combatant"
	else:
		var recent: Array[Dictionary] = _recent_live_rows(by_id, current_tick)
		if recent.size() >= 1:
			var primary: Dictionary = recent[0]
			for candidate: Dictionary in recent:
				var candidate_target := str(candidate.get("target_id", ""))
				if candidate_target != "" and by_id.has(candidate_target) and _is_live(by_id[candidate_target]):
					primary = candidate
					break
			var primary_id := str(primary.get("combatant_id", ""))
			var target_id := str(primary.get("target_id", ""))
			if target_id != "" and by_id.has(target_id) and _is_live(by_id[target_id]):
				desired_mode = MODE_ACTION_FOCUS
				desired_ids = [primary_id, target_id]
				reason = "recent_%s" % str(primary.get("event_type", "action")).to_lower()
			else:
				for row: Dictionary in recent:
					var row_id := str(row.get("combatant_id", ""))
					if row_id != "" and not desired_ids.has(row_id):
						desired_ids.append(row_id)
					if desired_ids.size() >= 4:
						break
				if desired_ids.size() >= 2:
					desired_mode = MODE_ACTIVE_CLUSTER
					reason = "recent_activity_cluster"
		if desired_ids.is_empty():
				var active_rows: Array[String] = []
				for snapshot: Dictionary in live:
					var action := str(snapshot.get("current_action", "")).to_lower()
					if action not in ["", "ready", "idle", "checkpoint"]:
						active_rows.append(str(snapshot.get("combatant_id", "")))
				if active_rows.size() >= 2:
					desired_mode = MODE_ACTIVE_CLUSTER
					desired_ids = active_rows.slice(0, 4)
					reason = "current_action_cluster"
		if desired_ids.is_empty():
				# Before the first authoritative action, retain the tactical spawn
				# frame (all participants).  The camera's occlusion scorer chooses
				# the readable yaw; focus must not drop a side of a 1v1.
				desired_ids = []
				for snapshot: Dictionary in live:
					desired_ids.append(str(snapshot.get("combatant_id", "")))

	# A short tick-based dwell prevents a 5v5 camera from flapping between
	# equally valid actors.  A terminal survivor is allowed to take over.
	if desired_mode != _mode and desired_mode not in [MODE_ACTION_FOCUS, MODE_LAST_SURVIVOR] and current_tick < _mode_until_tick and _focus_ids_still_live(by_id):
		desired_mode = _mode
		desired_ids = _focus_ids.duplicate()
		reason = _reason if _reason.begins_with("dwell_") else "dwell_%s" % _reason.to_lower()
	elif desired_mode != _mode:
		_mode = desired_mode
		_mode_until_tick = current_tick + action_focus_dwell_ticks
		_focus_ids = desired_ids.duplicate()
	else:
		_focus_ids = desired_ids.duplicate()
	_mode = desired_mode
	_reason = reason
	return get_snapshot()


func get_snapshot() -> Dictionary:
	return {
		"mode": _mode,
		"focus_ids": _focus_ids.duplicate(),
		"reason": _reason,
		"mode_until_tick": _mode_until_tick,
		"last_tick": _last_tick,
		"recent_activity_ids": _sorted_recent_ids(),
		"recent_activity": _recent_activity.duplicate(true),
	}


func _recent_live_rows(by_id: Dictionary, current_tick: int) -> Array[Dictionary]:
	var rows: Array[Dictionary] = []
	for combatant_id: Variant in _recent_activity.keys():
		var row: Dictionary = _recent_activity[combatant_id] as Dictionary
		var tick := int(row.get("tick", -INF))
		if current_tick - tick > action_window_ticks or not by_id.has(str(combatant_id)) or not _is_live(by_id[str(combatant_id)]):
			continue
		var copy := row.duplicate(true)
		copy["combatant_id"] = str(combatant_id)
		rows.append(copy)
	rows.sort_custom(func(a: Dictionary, b: Dictionary) -> bool:
		var tick_a := int(a.get("tick", 0))
		var tick_b := int(b.get("tick", 0))
		if tick_a != tick_b:
			return tick_a > tick_b
		var score_a := int(a.get("score", 0))
		var score_b := int(b.get("score", 0))
		if score_a != score_b:
			return score_a > score_b
		return str(a.get("combatant_id", "")) < str(b.get("combatant_id", ""))
	)
	return rows


func _nearest_cluster(live: Array[Dictionary]) -> Array[String]:
	if live.is_empty():
		return []
	var anchor: Dictionary = live[0]
	var anchor_id := str(anchor.get("combatant_id", ""))
	var ax := float(anchor.get("position_x_cm", 0.0))
	var az := float(anchor.get("position_z_cm", 0.0))
	var result: Array[String] = [anchor_id]
	for snapshot: Dictionary in live:
		var id := str(snapshot.get("combatant_id", ""))
		var dx := float(snapshot.get("position_x_cm", 0.0)) - ax
		var dz := float(snapshot.get("position_z_cm", 0.0)) - az
		if id != anchor_id and (dx * dx + dz * dz) <= cluster_distance_cm * cluster_distance_cm:
			result.append(id)
			if result.size() >= 4:
				break
	return result


func _focus_ids_still_live(by_id: Dictionary) -> bool:
	if _focus_ids.is_empty():
		return false
	for id: String in _focus_ids:
		if not by_id.has(id) or not _is_live(by_id[id]):
			return false
	return true


func _is_live(value: Variant) -> bool:
	if not value is Dictionary:
		return false
	var row: Dictionary = value as Dictionary
	return not bool(row.get("is_dead", false)) and str(row.get("state", "")) != "dead"


func _first_id(event: Dictionary, payload: Dictionary, keys: Array[String]) -> String:
	for key: String in keys:
		var direct := str(event.get(key, "")).strip_edges()
		if direct != "":
			return direct
		var nested := str(payload.get(key, "")).strip_edges()
		if nested != "":
			return nested
	return ""


func _event_score(event_type: String) -> int:
	if event_type in ["DAMAGE", "ATTACK", "PROJECTILE_IMPACT", "DEATH", "KILL"]:
		return 5
	if event_type in ["ATTACK_START", "BASIC_ATTACK_START", "SKILL_CAST_COMMIT", "HEAL"]:
		return 4
	return 2


func _sorted_recent_ids() -> Array[String]:
	var ids: Array[String] = []
	for value: Variant in _recent_activity.keys():
		ids.append(str(value))
	ids.sort()
	return ids
