extends RefCounted
## Cross-row validation for the negotiated v1 traversal replay capability.
const Compatibility := preload("res://scripts/combat_replay/ReplayCompatibility.gd")
const Profile := preload("res://scripts/combat_replay/ReplayRaidContract.gd")

func validate_candidate(manifest: Dictionary, events: Array, checkpoints: Array, arena_contract: Dictionary) -> Dictionary:
	if Profile.manifest_error(manifest, true) != "" or manifest.get("required_capabilities") != ["arena_traversal_v1"]:
		return {"ok": false, "error": "capability mismatch"}
	if manifest.get("mode") != "one_v_one" or manifest.get("arena_id") != "signal_ring_v1" or manifest.get("initial_state", {}).get("mode") != "one_v_one":
		return {"ok": false, "error": "unsupported traversal mode or arena"}
	if int(manifest.get("event_count", -1)) != events.size() or int(manifest.get("summary", {}).get("total_events", -1)) != events.size():
		return {"ok": false, "error": "traversal replay event count mismatch"}
	var compat := Compatibility.new()
	var starts := {}
	var progress_by_actor := {}
	var position_by_actor := {}
	var all_starts: Array = []
	var roster := {}
	for participant: Dictionary in manifest.initial_state.get("participants", []):
		roster[str(participant.get("combatant_id", ""))] = true
	var expected_seq := 0
	for row: Variant in events:
		if not row is Dictionary or int(row.get("seq", -1)) != expected_seq:
			return {"ok": false, "error": "event order invalid"}
		expected_seq += 1
		var kind := str(row.get("event_type", ""))
		var payload: Dictionary = row.get("payload", {})
		if kind.begins_with("TRAVERSAL_"):
			if not bool(compat.validate_experimental_traversal(kind, payload).get("ok", false)) or int(row.get("importance", 0)) < 50:
				return {"ok": false, "error": "malformed traversal event"}
			var cid := str(row.get("actor_combatant_id", ""))
			if kind == "TRAVERSAL_START":
				if cid == "" or not roster.has(cid) or starts.has(cid) or int(payload.start_tick) != int(row.tick):
					return {"ok": false, "error": "invalid traversal start sequence"}
				starts[cid] = payload.duplicate(true)
				progress_by_actor[cid] = 0
				position_by_actor[cid] = payload.from.duplicate(true)
				all_starts.append(payload.duplicate(true))
			elif not starts.has(cid) or str(starts[cid].traversal_id) != str(payload.traversal_id):
				return {"ok": false, "error": "orphan traversal event"}
			if kind == "TRAVERSAL_LANDED":
				if int(row.tick) != int(starts[cid].landing_tick) or int(progress_by_actor[cid]) != int(starts[cid].landing_tick) - int(starts[cid].start_tick) or payload.landing != position_by_actor[cid]:
					return {"ok": false, "error": "landing contradicts authoritative movement"}
			elif kind == "TRAVERSAL_INTERRUPTED" and payload.get("outcome") == "terminal_airborne":
				if int(payload.terminal_tick) != int(row.tick) or int(payload.arc_progress) != int(progress_by_actor[cid]) or payload.position != position_by_actor[cid]:
					return {"ok": false, "error": "terminal contradicts authoritative movement"}
			if kind == "TRAVERSAL_LANDED" or (kind == "TRAVERSAL_INTERRUPTED" and payload.get("outcome") == "terminal_airborne"):
				starts.erase(cid)
				progress_by_actor.erase(cid)
				position_by_actor.erase(cid)
			continue
		if kind == "MOVE" and starts.has(str(row.get("actor_combatant_id", ""))) and not payload.has("traversal_id"):
			return {"ok": false, "error": "unmarked MOVE during traversal"}
		if kind == "MOVE" and (payload.has("traversal_id") or payload.get("movement_reason") == "traversal"):
			if not bool(compat.validate_experimental_traversal_move(payload).get("ok", false)):
				return {"ok": false, "error": "invalid traversal MOVE"}
			var cid := str(row.get("actor_combatant_id", ""))
			if not starts.has(cid) or str(starts[cid].traversal_id) != str(payload.traversal_id) or int(payload.arc_progress_denominator) != int(starts[cid].landing_tick) - int(starts[cid].start_tick):
				return {"ok": false, "error": "orphan traversal MOVE"}
			if payload.from != position_by_actor[cid] or int(payload.arc_progress_from) != int(progress_by_actor[cid]):
				return {"ok": false, "error": "discontinuous traversal MOVE"}
			if payload.movement_reason == "traversal" and int(row.tick) != int(starts[cid].start_tick) + int(payload.arc_progress_from):
				return {"ok": false, "error": "traversal MOVE tick mismatch"}
			position_by_actor[cid] = payload.to.duplicate(true)
			progress_by_actor[cid] = int(payload.arc_progress_to)
	if not starts.is_empty():
		return {"ok": false, "error": "completed replay leaves traversal unresolved"}
	for cp: Dictionary in checkpoints:
		for state: Dictionary in cp.get("combatant_states", []):
			if state.get("active_traversal") is Dictionary and not bool(compat.validate_experimental_traversal("TRAVERSAL_START", state.active_traversal).get("ok", false)):
				return {"ok": false, "error": "invalid active traversal checkpoint"}
			if state.get("terminal_airborne") is Dictionary and not bool(compat.validate_experimental_traversal("TRAVERSAL_INTERRUPTED", state.terminal_airborne).get("ok", false)):
				return {"ok": false, "error": "invalid terminal checkpoint"}
	var links: Array = arena_contract.get("definition", {}).get("jumpable_barriers", [])
	for start: Dictionary in all_starts:
		var found := false
		for link: Dictionary in links:
			if str(link.get("id", "")) != str(start.link_id):
				continue
			var point_a := Vector2(float(link.x1), float(link.z1))
			var point_b := Vector2(float(link.x2), float(link.z2))
			var origin := Vector2(float(start.from.x), float(start.from.z))
			var landing := Vector2(float(start.landing.x), float(start.landing.z))
			var forward: bool = origin == point_a and landing == point_b
			var reverse: bool = origin == point_b and landing == point_a and "link.bidirectional" in link.get("tags", [])
			if (forward or reverse) and ("jump.arc_height_cm.%d" % int(start.arc_height_cm)) in link.get("tags", []):
				found = true
			break
		if not found:
			return {"ok": false, "error": "traversal does not match checksum-bound arena link"}
	for checkpoint: Dictionary in checkpoints:
		var count := int(checkpoint.get("seq_after", -1))
		if count < 0 or count > events.size():
			return {"ok": false, "error": "checkpoint event position out of range"}
		if (count > 0 and int(events[count - 1].tick) > int(checkpoint.tick)) or (count < events.size() and int(events[count].tick) < int(checkpoint.tick)):
			return {"ok": false, "error": "checkpoint tick contradicts event position"}
		var expected_active := {}
		var expected_terminal := {}
		for event: Dictionary in events:
			if int(event.seq) >= count:
				break
			var cid := str(event.get("actor_combatant_id", ""))
			var kind := str(event.get("event_type", ""))
			if kind == "TRAVERSAL_START":
				expected_active[cid] = event.payload
				expected_terminal.erase(cid)
			elif kind == "TRAVERSAL_LANDED":
				expected_active.erase(cid)
			elif kind == "TRAVERSAL_INTERRUPTED" and event.payload.get("outcome") == "terminal_airborne":
				expected_active.erase(cid)
				expected_terminal[cid] = event.payload
		var state_by_actor := {}
		for state: Dictionary in checkpoint.get("combatant_states", []):
			var cid := str(state.get("combatant_id", ""))
			if not roster.has(cid) or state_by_actor.has(cid):
				return {"ok": false, "error": "checkpoint actor mismatch or duplicate"}
			state_by_actor[cid] = state
			if state.get("active_traversal") is Dictionary and not expected_active.has(cid):
				return {"ok": false, "error": "checkpoint has spurious active traversal"}
			if state.get("terminal_airborne") is Dictionary and not expected_terminal.has(cid):
				return {"ok": false, "error": "checkpoint has spurious terminal traversal"}
		for cid: String in expected_active:
			if not state_by_actor.has(cid) or not state_by_actor[cid].get("active_traversal") is Dictionary:
				return {"ok": false, "error": "checkpoint omits active traversal"}
		for cid: String in expected_terminal:
			if not state_by_actor.has(cid) or state_by_actor[cid].get("terminal_airborne") != expected_terminal[cid]:
				return {"ok": false, "error": "checkpoint omits or changes terminal traversal"}
		for state: Dictionary in checkpoint.get("combatant_states", []):
			if not state.get("active_traversal") is Dictionary:
				continue
			var active: Dictionary = state.active_traversal
			var matching_start: Dictionary = {}
			var last_move: Dictionary = {}
			for event: Dictionary in events:
				if int(event.seq) >= int(checkpoint.seq_after):
					break
				if event.get("actor_combatant_id") != state.get("combatant_id"):
					continue
				if event.get("event_type") == "TRAVERSAL_START" and event.get("payload", {}).get("traversal_id") == active.get("traversal_id"):
					matching_start = event.payload
				elif event.get("event_type") == "MOVE" and event.get("payload", {}).get("traversal_id") == active.get("traversal_id"):
					last_move = event.payload
			if matching_start.is_empty() or last_move.is_empty():
				return {"ok": false, "error": "active checkpoint has no corresponding history"}
			for field: String in ["traversal_id", "link_id", "from", "landing", "start_tick", "landing_tick", "arc_height_cm"]:
				if active.get(field) != matching_start.get(field):
					return {"ok": false, "error": "active checkpoint differs from start"}
			if int(active.get("progress", -1)) != int(last_move.get("arc_progress_to", -2)) or int(state.get("position_x_cm", 0)) != int(last_move.to.x) or int(state.get("position_z_cm", 0)) != int(last_move.to.z):
				return {"ok": false, "error": "active checkpoint disagrees with MOVE"}
	return {"ok": true}
