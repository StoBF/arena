extends RefCounted
const Words := preload("res://scripts/combat_replay/ReplayWords.gd")
## Player-facing state labels shared by the replay HUD and selected fighter card.

static func fighter_state(snapshot: Dictionary) -> String:
	if bool(snapshot.get("is_dead", false)) or int(snapshot.get("hp", 1)) <= 0:
		return Words.text("Defeated")
	match str(snapshot.get("knockdown_phase", "")):
		"downed": return Words.text("On the ground")
		"get_up": return Words.text("Getting up")
	match str(snapshot.get("control_state", "none")):
		"stun": return Words.text("Stunned")
		"root": return Words.text("Rooted")
		"silence": return Words.text("Silenced")
	var action: String = str(snapshot.get("current_action", "")).to_lower()
	if int(snapshot.get("parry_active_until_tick", 0)) > int(snapshot.get("current_tick", 0)): return Words.text("Parrying")
	if int(snapshot.get("parry_recovery_until_tick", 0)) > int(snapshot.get("current_tick", 0)): return Words.text("Recovering")
	if float(snapshot.get("posture_current", 100)) <= 0 and int(snapshot.get("guard_lockout_until_tick", 0)) > int(snapshot.get("current_tick", 0)):
		return Words.text("Guard broken")
	if bool(snapshot.get("guard_active", false)): return Words.text("Guarding")
	if action.contains("cast"): return Words.text("Casting")
	if action.contains("attack") or action.contains("punch"): return Words.text("Attacking")

	if str(snapshot.get("state", "")) == "moving": return Words.text("Moving")
	return Words.text("Ready")

static func state_color(snapshot: Dictionary) -> Color:
	if fighter_state(snapshot) == Words.text("Defeated"): return Color("94a3b8")
	if fighter_state(snapshot) == Words.text("Guard broken"): return Color("fbbf70")
	if bool(snapshot.get("guard_active", false)): return Color("93c5fd")
	if str(snapshot.get("knockdown_phase", "")) != "": return Color("fbbf70")
	return Color("8ee1cc")

static func clock_text(seconds: float) -> String:
	var whole: int = maxi(0, int(seconds))
	return "%d:%02d" % [whole / 60, whole % 60]


static func injury_status(snapshot: Dictionary) -> String:
	var injuries: Dictionary = snapshot.get("injuries", {})
	var labels: Array[String] = []
	var names: Dictionary = preload("res://scripts/combat_replay/ReplayAnatomyContract.gd").NAMES
	for zone in snapshot.get("zone_order", ["HEAD", "TORSO", "ARMS", "LEGS"]):
		if injuries.has(zone):
			labels.append(Words.text("%s injury (%s)") % [Words.text(names.get(zone, zone)), Words.text(str(injuries[zone]).capitalize())])
	return "\n".join(labels)
