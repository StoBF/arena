extends SceneTree
## Frozen real simulation input/result recorded before navigation work.
const Arena := preload("res://scenes/combat/arenas/Arena_Skirmish_V2.tscn")
func _initialize() -> void:
 call_deferred("_run")
func _run() -> void:
 var raw: Variant = JSON.parse_string(FileAccess.get_file_as_string("res://../artifacts/closed-test/raid/balance/team-1-seed-11.json"))
 if not raw is Dictionary:
  push_error("fixture missing")
  quit(1)
  return
 var surface := Control.new()
 var container := Control.new()
 var arena: Node = Arena.instantiate()
 root.add_child(surface)
 root.add_child(container)
 root.add_child(arena)
 var applier: Variant = load("res://scripts/combat_replay/CombatEventApplier.gd").new()
 applier.configure(surface,container,null,null,arena)
 applier.reset_replay(raw.input,{})
 await process_frame
 var moves := 0
 for event: Dictionary in raw.result.events:
  var ms: float = float(event.get("time_ms",0))
  var tick: int = int(event.get("tick",0))
  applier.set_replay_time(ms,tick)
  applier.apply_event(event)
  if str(event.get("event_type","")) == "MOVE":
   moves += 1
 var errors: Array[String] = []
 for state: Dictionary in raw.result.final_combatant_states:
  var cid: String = str(state.combatant_id)
  if not applier._combatants_by_id.has(cid):
   errors.append("missing actor")
   continue
  var actor: Variant = applier._combatants_by_id[cid]
  if actor.position_cm != Vector2(state.position_x_cm,state.position_z_cm):
   errors.append("position")
  if actor.hp != int(state.hp):
   errors.append("hp")
 print("[FrozenR1Replay] events=", raw.result.events.size(), " moves=",moves," actors=",raw.result.final_combatant_states.size()," failures=",errors)
 surface.free()
 container.free()
 arena.free()
 quit(0 if errors.is_empty() and moves > 0 else 1)
