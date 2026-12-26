extends SceneTree
const Arena := preload("res://scenes/combat/arenas/Arena_Skirmish_V2.tscn")
const Mapper := preload("res://scripts/combat_replay/CombatAnimationMapper.gd")
var failures: Array[String] = []
var checks := 0
func check(value: bool, message: String) -> void:
 checks += 1
 if not value:
  failures.append(message)
  push_error(message)
func _initialize() -> void:
 call_deferred("_run")
func movement(cid: String, tick: int, x0: int, z0: int, x1: int, z1: int, reason := "engage") -> Dictionary:
 return {"event_type":"MOVE", "tick":tick, "time_ms":tick * 100.0, "actor_combatant_id":cid, "position_x_cm":x1, "position_z_cm":z1, "facing_deg":0, "payload":{"from":{"x":x0,"z":z0}, "to":{"x":x1,"z":z1}, "movement_reason":reason, "movement_intent":"forced" if reason == "forced_knockback" else reason}}
func _run() -> void:
 var arena: Node = Arena.instantiate()
 var surface := Control.new()
 var container := Control.new()
 root.add_child(arena)
 root.add_child(surface)
 root.add_child(container)
 var applier: Variant = load("res://scripts/combat_replay/CombatEventApplier.gd").new()
 applier.configure(surface, container, null, null, arena)
 var hero := {"combatant_id":"hero", "team_id":"a", "display_name":"Hero", "max_hp":100, "starting_hp":100, "spawn_x_cm":100, "spawn_z_cm":100}
 var boss := {"combatant_id":"boss", "team_id":"boss", "display_name":"Vault Warden", "max_hp":100, "starting_hp":100, "spawn_x_cm":1000, "spawn_z_cm":1000, "snapshot_diagnostics":{"actor_type":"raid_boss", "canonical_boss_code":"mvp_vault_warden", "content_revision":"mvp-vault-warden-r2", "presentation_boss_key":"raid_boss.vault_warden_v2"}}
 var initial := {"tick_rate":10,"arena_id":"signal_ring_v1","participants":[hero,boss]}
 var planned := {"path_waypoints":[{"x":25,"z":25}]}
 check(applier._movement_path_points(planned,Vector2.ZERO,Vector2(100,0)).size() == 3, "legacy path presentation preserved")
 applier.reset_replay(initial,{"min_x":-2400,"max_x":2400,"min_z":-1800,"max_z":1800})
 await process_frame
 check(applier._validated_segment_arena, "new arena selected frozen segment contract")
 check(applier._movement_path_points(planned,Vector2.ZERO,Vector2(100,0)).size() == 2, "new arena ignores planned waypoint")
 var h: Variant = applier._combatants_by_id["hero"].get_3d_visual()
 var b: Variant = applier._combatants_by_id["boss"].get_3d_visual()
 var rig: Variant = b._hero_visual
 var player := Mapper.new().find_animation_player(h)
 check(player != null, "hero player present")
 applier.apply_event(movement("boss",10,1000,1000,1010,1000))
 applier.apply_event(movement("hero",10,100,100,110,100))
 applier.set_replay_time(1050.0,10)
 var first_pose: float = rig._bones.thigh_l.rotation.x
 var phase_start: float = rig._action_start_ms
 check(rig._action == "move", "boss starts moving")
 check(h._current_logical_action == "move", "hero starts moving")
 check(player.speed_scale >= 0.4 and player.speed_scale <= 1.8, "hero speed bounded")
 applier.apply_event(movement("boss",11,1010,1000,1020,1000))
 applier.apply_event(movement("hero",11,110,100,120,100))
 applier.set_replay_time(1150.0,11)
 check(is_equal_approx(rig._action_start_ms, phase_start), "subsequent move preserves boss phase")
 check(absf(rig._bones.thigh_l.rotation.x - first_pose) > 0.01, "boss legs advance across ticks")
 var boss_pos: Vector2 = b.get_render_position_cm(1150.0)
 check(boss_pos.distance_to(Vector2(1015,1000)) < 0.01, "interpolation follows authoritative segment")
 var hero_time: float = player.current_animation_position
 applier.set_replay_time(1150.0,11)
 check(is_equal_approx(player.current_animation_position,hero_time), "paused replay does not advance")
 applier.apply_event(movement("boss",12,1020,1000,1040,1000))
 check(rig._step_rate > 1.0, "boss cadence responds to faster movement")
 applier.apply_event(movement("hero",12,120,100,140,100))
 check(player.speed_scale > 1.0, "hero cadence responds to faster movement")
 applier.set_replay_time(1250.0,12)
 applier.apply_event(movement("hero",13,140,100,155,100,"forced_knockback"))
 check(h._current_logical_action == "knockback", "forced move uses hit reaction")
 applier.apply_event(movement("hero",14,155,100,165,100))
 check(h._current_logical_action == "knockback", "attack/reaction lock survives a following move")
 applier.apply_event({"event_type":"STOP","tick":14,"time_ms":1400.0,"actor_combatant_id":"hero","payload":{}})
 check(h._current_logical_action == "knockback", "stop does not erase hit reaction")
 applier.set_replay_time(1800.0,18)
 check(h._current_logical_action == "idle", "reaction returns to idle when stopped")
 var clip: Animation = player.get_animation("combat/move")
 for i in range(clip.get_track_count()):
  if clip.track_get_type(i) == Animation.TYPE_POSITION_3D:
   var min_v := Vector3(INF, INF, INF)
   var max_v := Vector3(-INF, -INF, -INF)
   for k in range(clip.track_get_key_count(i)):
    var v: Vector3 = clip.track_get_key_value(i,k)
    min_v = min_v.min(v)
    max_v = max_v.max(v)
   var net: Vector3 = clip.track_get_key_value(i,clip.track_get_key_count(i)-1)-clip.track_get_key_value(i,0)
   check(net.length() < 0.0001, "walk clip has no net translated loop")
   print("[Locomotion] move translation track=", clip.track_get_path(i), " span=", max_v-min_v, " net=", net)
 print("[LocomotionReplay] checks=",checks," failures=",failures)
 arena.free()
 surface.free()
 container.free()
 quit(0 if failures.is_empty() else 1)

