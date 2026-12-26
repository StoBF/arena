extends RefCounted
const Words := preload("res://scripts/combat_replay/ReplayWords.gd")
## Isolated replay/battle log string formatter.
## Keeps generated English strings in one place until localization keys exist.


func format_event(event: Dictionary, combatants_by_id: Dictionary = {}) -> String:
	var event_type: String = str(event.get("event_type", event.get("type", ""))).to_upper()
	var payload: Dictionary = _payload(event)
	match event_type:
		"PARRY_START":
			return Words.text("%s prepares a parry.") % _actor_name(event, payload, combatants_by_id)
		"PARRY":
			return Words.text("%s parries the incoming attack!") % _actor_name(event, payload, combatants_by_id)
		"PARRY_FAILED":
			return Words.text("%s misses the parry and must recover.") % _actor_name(event, payload, combatants_by_id)
		"GUARD_ENTER":
			return Words.text("%s raises their guard.") % _target_name(event, payload, combatants_by_id)
		"GUARD_EXIT":
			return Words.text("%s lowers their guard.") % _target_name(event, payload, combatants_by_id)
		"BLOCK", "PERFECT_BLOCK":
			return Words.text("%s %s the hit: %d damage absorbed.") % [_target_name(event, payload, combatants_by_id), Words.text("perfectly blocks") if event_type == "PERFECT_BLOCK" else Words.text("blocks"), int(payload.get("incoming_damage", 0)) - int(payload.get("final_damage", 0))]
		"GUARD_BREAK":
			return Words.text("%s's guard breaks!") % _target_name(event, payload, combatants_by_id)
		"ATTACK_CANCELLED":
			if payload.get("reason") == "parried":
				return Words.text("%s's attack is deflected.") % _actor_name(event, payload, combatants_by_id)
			return Words.text("%s's attack is interrupted.") % _actor_name(event, payload, combatants_by_id)
		"KNOCKDOWN":
			return Words.text("%s knocked %s down.") % [_actor_name(event, payload, combatants_by_id), _target_name(event, payload, combatants_by_id)]
		"GET_UP_START":
			return Words.text("%s is getting up.") % _target_name(event, payload, combatants_by_id)
		"GET_UP_COMPLETE":
			return Words.text("%s is back on their feet.") % _target_name(event, payload, combatants_by_id)
		"WALL_IMPACT":
			return Words.text("%s hit the arena edge or an obstacle.") % _target_name(event, payload, combatants_by_id)
		"ATTACK_START", "BASIC_ATTACK_START":
			return Words.text("%s prepares to attack %s.") % [_actor_name(event, payload, combatants_by_id), _target_name(event, payload, combatants_by_id)]
		"ATTACK":
			return Words.text("%s attacked %s.") % [_actor_name(event, payload, combatants_by_id), _target_name(event, payload, combatants_by_id)]
		"DAMAGE":
			return _format_damage(event, payload, combatants_by_id)
		"HAZARD_DAMAGE":
			return _format_hazard_damage(event, payload, combatants_by_id)
		"MISS":
			return Words.text("%s missed %s.") % [_actor_name(event, payload, combatants_by_id), _target_name(event, payload, combatants_by_id)]
		"DODGE":
			return Words.text("%s dodged %s.") % [_target_name(event, payload, combatants_by_id), _actor_name(event, payload, combatants_by_id)]
		"HEAL":
			return Words.text("%s restored %d HP.") % [_target_name(event, payload, combatants_by_id), _int_value(payload, ["amount", "heal_amount", "final_heal"], 0)]
		"SKILL_CAST_START":
			return Words.text("%s started casting %s.") % [_actor_name(event, payload, combatants_by_id), _skill_name(payload)]
		"SKILL_CAST_COMMIT":
			return Words.text("%s released %s.") % [_actor_name(event, payload, combatants_by_id), _skill_name(payload)]
		"SKILL_CAST_END":
			return Words.text("%s finished %s.") % [_actor_name(event, payload, combatants_by_id), _skill_name(payload)]
		"SKILL_INTERRUPTED":
			return Words.text("%s was interrupted while casting %s.") % [_actor_name(event, payload, combatants_by_id), _skill_name(payload)]
		"PROJECTILE_SPAWNED":
			return Words.text("%s launched %s.") % [_actor_name(event, payload, combatants_by_id), _skill_name(payload, "projectile")]
		"PROJECTILE_IMPACT":
			return Words.text("%s impacted.") % _skill_name(payload, "Projectile")
		"PROJECTILE_BLOCKED":
			return Words.text("%s was blocked.") % _skill_name(payload, "Projectile")
		"DEATH":
			var killer: String = _actor_name(event, payload, combatants_by_id)
			var defeated: String = _target_name(event, payload, combatants_by_id)
			return Words.text("%s was defeated by %s.") % [defeated, killer] if killer != "Unknown" else Words.text("%s was defeated.") % defeated
		"KILL":
			return Words.text("%s defeated %s.") % [_actor_name(event, payload, combatants_by_id), _target_name(event, payload, combatants_by_id)]
		"BATTLE_ENDED":
			if payload.get("final_state_available") == false:
				return Words.text("Battle cancelled: technical error. Final state unavailable; showing verified history only.")
			return Words.text("Battle ended. Winner: %s. Reason: %s.") % [
				str(payload.get("winner_team", event.get("winner_team", "unknown"))),
				str(payload.get("end_reason", event.get("end_reason", "unknown"))),
			]
		_:
			return ""


func _format_damage(event: Dictionary, payload: Dictionary, combatants_by_id: Dictionary) -> String:
	var amount: int = _int_value(payload, ["final_damage", "amount", "damage"], 0)
	var actor: String = _actor_name(event, payload, combatants_by_id)
	var target: String = _target_name(event, payload, combatants_by_id)
	var skill: String = _skill_name(payload, "")
	var crit: bool = bool(payload.get("is_crit", payload.get("crit", false)))
	var mitigation: int = _int_value(payload, ["mitigated_damage", "mitigation", "blocked_damage"], 0)
	var parts: Array[String] = []
	parts.append(Words.text("%s dealt %d damage to %s") % [actor, amount, target])
	if skill != "":
		parts[0] = Words.text("%s hit %s with %s for %d damage") % [actor, target, skill, amount]
	if crit:
		parts.append("CRIT")
	if mitigation > 0:
		parts.append(Words.text("mitigated %d") % mitigation)
	return "%s." % " | ".join(parts)


func _format_hazard_damage(event: Dictionary, payload: Dictionary, combatants_by_id: Dictionary) -> String:
	var amount: int = _int_value(payload, ["final_damage", "amount", "damage"], 0)
	var target: String = _target_name(event, payload, combatants_by_id)
	var zone: String = str(payload.get("zone_id", payload.get("hazard_type", "hazard")))
	return Words.text("%s took %d hazard damage from %s.") % [target, amount, zone]


func _actor_name(event: Dictionary, payload: Dictionary, combatants_by_id: Dictionary) -> String:
	var actor_id: String = str(event.get("actor_combatant_id", payload.get("actor_combatant_id", payload.get("actor_id", "")))).strip_edges()
	return _combatant_name(actor_id, combatants_by_id)


func _target_name(event: Dictionary, payload: Dictionary, combatants_by_id: Dictionary) -> String:
	var target_id: String = str(event.get("target_combatant_id", payload.get("target_combatant_id", payload.get("target_id", payload.get("combatant_id", ""))))).strip_edges()
	if target_id == "":
		var targets: Variant = event.get("target_ids", event.get("target_ids_json", []))
		if targets is Array and not targets.is_empty():
			target_id = str(targets[0])
	return _combatant_name(target_id, combatants_by_id)


func _combatant_name(combatant_id: String, combatants_by_id: Dictionary) -> String:
	if combatant_id != "" and combatants_by_id.has(combatant_id):
		var snapshot: Dictionary = combatants_by_id.get(combatant_id, {}) as Dictionary
		var display_name: String = str(snapshot.get("display_name", "")).strip_edges()
		if display_name != "":
			return display_name
	if combatant_id != "":
		return combatant_id
	return "Unknown"


func _skill_name(payload: Dictionary, fallback: String = "Skill") -> String:
	for key: String in ["skill_name", "skill_display_name", "display_name", "skill_code", "skill_id", "source_skill_id"]:
		var value: String = str(payload.get(key, "")).strip_edges()
		if value != "":
			return value.replace("_", " ").capitalize()
	return fallback


func _payload(event: Dictionary) -> Dictionary:
	var payload_variant: Variant = event.get("payload", {})
	if payload_variant is Dictionary:
		return payload_variant as Dictionary
	return {}


func _int_value(source: Dictionary, keys: Array[String], fallback: int) -> int:
	for key: String in keys:
		if source.has(key):
			return int(source.get(key, fallback))
	return fallback
