extends RefCounted
## Compact post-fight notes: only committed, versioned events from the
## reader-authorized replay. Never turn an attempt into a successful defense.
const Words := preload("res://scripts/arena/ArenaText.gd")
const REASONS := ["press", "exploit_opening", "screen_ally", "cover_threat", "adapt_guard", "parry_window", "evade_pressure", "change_angle", "resume_pressure"]
const COMMITTED := ["ATTACK_START", "GUARD_ENTER", "PARRY_START", "STAMINA_SPENT", "MOVE"]

static func collect(inputs: Dictionary) -> Array:
	var people := {}
	var manifest: Dictionary = inputs.get("manifest", {})
	var initial: Dictionary = manifest.get("initial_state", {})
	for person in initial.get("participants", []):
		if person is Dictionary:
			var id := str(person.get("combatant_id", ""))
			people[id] = str(person.get("display_name", id))
	var events: Variant = inputs.get("events", [])
	if events is Dictionary:
		events = events.get("events", [])
	if not events is Array:
		return []
	var chosen := {}
	for event in events:
		if not event is Dictionary or not event.get("payload") is Dictionary:
			continue
		var annotation: Variant = event.payload.get("arena_tactic")
		if not annotation is Dictionary or annotation.get("version") != "arena_tactics_v1":
			continue
		var kind := str(event.get("event_type", "")).to_upper()
		if kind not in COMMITTED or (kind == "STAMINA_SPENT" and event.payload.get("reason") != "dodge_attempt"):
			continue
		var reason := str(annotation.get("reason", ""))
		var actor := str(event.get("actor_combatant_id", ""))
		if reason in REASONS and not chosen.has(reason) and not actor.is_empty() and int(event.get("tick",-1)) >= 0:
			chosen[reason] = {"tick": int(event.tick), "actor": str(people.get(actor, actor)).left(32), "reason": reason}
		if chosen.size() == REASONS.size():
			break
	var notes := []
	# Keep rare adaptations and assistance visible even after many early attacks.
	for reason in ["screen_ally", "cover_threat", "adapt_guard", "change_angle", "exploit_opening", "parry_window", "evade_pressure", "resume_pressure", "press"]:
		if chosen.has(reason):
			notes.append(chosen[reason])
		if notes.size() == 3:
			break
	notes.sort_custom(func(a: Dictionary, b: Dictionary) -> bool: return a.tick < b.tick)
	return notes

static func describe(notes: Array) -> String:
	var lines := PackedStringArray()
	for note in notes:
		if note is Dictionary and note.get("reason") in REASONS:
			lines.append("t%d · %s — %s" % [note.tick, note.actor, Words.text("arena_moment_" + note.reason)])
	return "\n".join(lines)
