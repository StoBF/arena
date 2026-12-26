extends RefCounted
## The only clock. HP-link history is verified fixture data; actions/movement are
## explicitly synthetic staging, never reported as an authentic combined battle.
const HpPlayback = preload("res://HpLinkPlayback.gd")
const ALLOWED_ACTIONS := ["basic_jab", "basic_cross", "hit_body", "skill_cast_start", "skill_cast_loop", "skill_cast_release"]
const LOCOMOTION_NAMESPACE := "@locomotion/"
var _hp = HpPlayback.new()
var _schedule: Dictionary = {}
var _actions: Array = []

static func make_synthetic_schedule(fixture: Dictionary) -> Dictionary:
	var raw: Variant = JSON.parse_string(FileAccess.get_file_as_string("res://fixtures/synthetic_actions.json"))
	if not raw is Dictionary:
		return {}
	var result: Dictionary = raw.duplicate(true)
	result.linked_case_id = fixture.get("case_id", "")
	result.linked_battle_uuid = fixture.get("battle_uuid", "")
	# The template is designed for the actual A1.3 10Hz, 0..80 fixtures. Never
	# rescale another clock or silently combine unrelated timing histories.
	return result

func _fail(message: String) -> Dictionary:
	_schedule = {}
	_actions = []
	_hp = HpPlayback.new()
	return {"ok": false, "error": message}

func _keys(value: Variant, keys: Array) -> bool:
	if not value is Dictionary or value.size() != keys.size():
		return false
	for key in keys:
		if not value.has(key):
			return false
	return true

func _id(value: Variant) -> bool:
	if not value is String or value.is_empty() or value != value.strip_edges() or value.length() > 200:
		return false
	for index in value.length():
		if value.unicode_at(index) < 32:
			return false
	return true

func _integer(value: Variant, low: int, high: int) -> bool:
	return (typeof(value) == TYPE_INT or typeof(value) == TYPE_FLOAT) and is_finite(float(value)) and float(value) == floor(float(value)) and value >= low and value <= high

func _vector(raw: Variant) -> bool:
	if not raw is Array or raw.size() != 3:
		return false
	for value in raw:
		if not _integer(value, -100000, 100000):
			return false
	return raw[1] == 0

func load_fixture(fixture: Variant, schedule: Variant) -> Dictionary:
	var hp_result: Dictionary = _hp.load_fixture(fixture)
	if not hp_result.ok:
		return _fail(hp_result.error)
	if not _keys(schedule, ["schedule_version", "synthetic", "label", "linked_case_id", "linked_battle_uuid", "tick_rate", "start_tick", "end_tick", "presentation_origins_cm", "actions", "movements"]):
		return _fail("Invalid synthetic schedule fields")
	if schedule.schedule_version != "hp_link_synthetic_actions_v1" or typeof(schedule.synthetic) != TYPE_BOOL or not schedule.synthetic or not _id(schedule.label) or not schedule.label.begins_with("SYNTHETIC"):
		return _fail("Synthetic action timing must remain explicitly labeled")
	for key in ["tick_rate", "start_tick", "end_tick"]:
		if not _integer(schedule[key], 0, 100000) or schedule[key] != fixture[key]:
			return _fail("Synthetic and HP-link clocks differ")
	if schedule.linked_case_id != fixture.case_id or schedule.linked_battle_uuid != fixture.battle_uuid:
		return _fail("Synthetic schedule is bound to a different fixture")
	var actor_ids: Array = _hp.get_snapshot().actors.keys()
	if not _keys(schedule.presentation_origins_cm, actor_ids):
		return _fail("Synthetic presentation origins must match the fixture actors")
	for origin in schedule.presentation_origins_cm.values():
		if not _vector(origin):
			return _fail("Invalid synthetic presentation origin")
	if not schedule.actions is Array or schedule.actions.size() > 200 or not schedule.movements is Array or schedule.movements.size() > 200:
		return _fail("Invalid synthetic schedule rows")
	var ids := {}
	var previous_by_actor := {}
	var compiled: Array = []
	var prior_start: int = -1
	for row in schedule.actions:
		if not _keys(row, ["instance_id", "actor_id", "logical_action", "start_tick", "end_tick", "interrupts_instance_id"]):
			return _fail("Invalid synthetic action fields")
		if not _id(row.instance_id) or row.instance_id.begins_with(LOCOMOTION_NAMESPACE) or ids.has(row.instance_id) or not actor_ids.has(row.actor_id) or not ALLOWED_ACTIONS.has(row.logical_action):
			return _fail("Invalid action instance, actor, or clip semantic")
		if not _integer(row.start_tick, int(schedule.start_tick), int(schedule.end_tick)) or not _integer(row.end_tick, int(schedule.start_tick), int(schedule.end_tick)) or row.start_tick >= row.end_tick or row.start_tick < prior_start:
			return _fail("Invalid synthetic action window/order")
		prior_start = int(row.start_tick)
		var previous: Dictionary = previous_by_actor.get(row.actor_id, {})
		if not previous.is_empty() and previous.active_until_tick > row.start_tick:
			if row.interrupts_instance_id != previous.instance_id or row.logical_action != "hit_body":
				return _fail("Overlapping action lacks an explicit synthetic interruption")
			previous.active_until_tick = row.start_tick
		elif row.interrupts_instance_id != null:
			return _fail("Interruption refers to an inactive or unrelated action")
		var item: Dictionary = row.duplicate(true)
		item.active_until_tick = row.end_tick
		item.tick_rate = schedule.tick_rate
		compiled.append(item)
		previous_by_actor[row.actor_id] = item
		ids[row.instance_id] = true
	var previous_move := {}
	prior_start = -1
	for row in schedule.movements:
		if not _keys(row, ["instance_id", "actor_id", "start_tick", "end_tick", "from_cm", "to_cm"]):
			return _fail("Invalid synthetic movement fields")
		if not _id(row.instance_id) or row.instance_id.begins_with(LOCOMOTION_NAMESPACE) or ids.has(row.instance_id) or not actor_ids.has(row.actor_id) or not _vector(row.from_cm) or not _vector(row.to_cm):
			return _fail("Invalid synthetic movement identity or coordinates")
		if not _integer(row.start_tick, int(schedule.start_tick), int(schedule.end_tick)) or not _integer(row.end_tick, int(schedule.start_tick), int(schedule.end_tick)) or row.start_tick >= row.end_tick or row.start_tick < prior_start:
			return _fail("Invalid synthetic movement window/order")
		prior_start = int(row.start_tick)
		var previous: Dictionary = previous_move.get(row.actor_id, {})
		var origin: Array = previous.to_cm if not previous.is_empty() else schedule.presentation_origins_cm[row.actor_id]
		if row.from_cm != origin or not previous.is_empty() and previous.end_tick > row.start_tick:
			return _fail("Synthetic movement must have continuous nonoverlapping paths")
		previous_move[row.actor_id] = row
		ids[row.instance_id] = true
	_schedule = schedule.duplicate(true)
	_actions = compiled
	return {"ok": true, "error": ""}

func seek_tick(tick: float) -> void:
	_hp.seek_tick(tick)

func play() -> void:
	_hp.play()

func pause() -> void:
	_hp.pause()

func set_speed(speed: float) -> bool:
	return _hp.set_speed(speed)

func advance(delta: float) -> void:
	_hp.advance(delta)

func restart() -> void:
	_hp.restart()

func _v3(raw: Array) -> Vector3:
	return Vector3(float(raw[0]), float(raw[1]), float(raw[2]))

func get_snapshot() -> Dictionary:
	if _schedule.is_empty():
		return {}
	var state: Dictionary = _hp.get_snapshot()
	var tick: float = state.position_tick
	var motions := {}
	var selected_actions := {}
	for actor_id in state.actors:
		var point := _v3(_schedule.presentation_origins_cm[actor_id])
		var facing: float = 0.0 if actor_id != "c0" else 180.0
		var active_move: Dictionary = {}
		var settled_at: float = float(_schedule.start_tick)
		for move in _schedule.movements:
			if move.actor_id != actor_id or tick < move.start_tick:
				continue
			var start := _v3(move.from_cm)
			var end := _v3(move.to_cm)
			var progress: float = clampf((tick - float(move.start_tick)) / float(move.end_tick - move.start_tick), 0.0, 1.0)
			point = start.lerp(end, progress)
			if start.distance_squared_to(end) > 0.001:
				facing = rad_to_deg(atan2(end.z - start.z, end.x - start.x))
			if tick < move.end_tick:
				active_move = move
			else:
				settled_at = maxf(settled_at, float(move.end_tick))
		var selected: Dictionary = {}
		for action in _actions:
			if action.actor_id != actor_id or tick < action.start_tick:
				continue
			if tick < action.active_until_tick:
				selected = action
			else:
				settled_at = maxf(settled_at, float(action.active_until_tick))
		if selected.is_empty():
			var moving: bool = not active_move.is_empty()
			var start: float = maxf(float(active_move.start_tick), settled_at) if moving else settled_at
			# Generated identities cannot collide with accepted explicit commands;
			# JSON tuple encoding also prevents ambiguous delimiter concatenation.
			var instance: String = LOCOMOTION_NAMESPACE + JSON.stringify([actor_id, "move" if moving else "idle", active_move.instance_id if moving else null, start])
			selected = {"actor_id": actor_id, "logical_action": "move" if moving else "idle", "instance_id": instance, "start_tick": start, "end_tick": active_move.end_tick if moving else _schedule.end_tick, "active_until_tick": active_move.end_tick if moving else _schedule.end_tick, "interrupts_instance_id": null, "tick_rate": _schedule.tick_rate}
		selected_actions[actor_id] = selected.duplicate(true)
		motions[actor_id] = {"position_cm": point, "facing_deg": facing, "moving": not active_move.is_empty()}
	state.actions = selected_actions
	state.motion = motions
	state.synthetic = true
	state.timeline_label = _schedule.label
	state.time_ms = maxf(0.0, tick * 1000.0 / float(state.tick_rate))
	return state
