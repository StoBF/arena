# Combat V2 Arena V2 implementation plan

**Scope:** Technical design for a server-authoritative tactical arena runtime and matching Godot replay/visualization support. This document does not change current Combat V2 simulation logic and does not prescribe unrelated system redesigns.

**Primary goal:** Make Combat V2 fights feel like real tactical arena encounters: heroes spawn apart, search, perceive, path around topology, react to terrain, and produce semantic replay events that the Godot client can render deterministically.

---

## 1. Current Problems

Current Combat V2 can resolve battles and produce replay events, but the arena model is too thin to support tactical play.

- **No real arena topology:** The server mostly treats the arena as a flat coordinate space with limited obstacle semantics. There is no shared contract for map bounds, spawn regions, cover, terrain, hazards, elevation, or jumpable barriers.
- **No search/perception layer:** Combatants effectively know where relevant enemies are. There is no server-side concept of vision cones, line of sight, spotted/lost state, exploration, or uncertainty before contact.
- **Too direct movement:** Movement is primarily point-to-point positioning. Heroes do not reason about traversable space, navigation corridors, terrain cost, hazard avoidance, or maintaining tactical lanes.
- **Weak stat coupling:** Existing stats affect some combat outcomes, but arena behavior does not yet deeply use speed, agility, stamina, vision, willpower, defense, or resistances for navigation, detection, retreat decisions, jump ability, or terrain/hazard handling.
- **No pathfinding:** Heroes do not use deterministic A* or a navgraph to route around blocking geometry. This makes obstacles feel decorative or produces unrealistic movement when direct movement is blocked.
- **No terrain interactions:** Water, fire, elevation, cover, jumpable barriers, and hazards are not first-class runtime entities. Future perks like water walking, flying, drowning, fire healing, telekinesis throws, and knockback into hazards need stable environment tags to attach to.
- **Client replay only visualizes simple events:** Godot can replay positions and combat events, but it does not yet receive enough semantic information to show path intent, target acquisition/loss, terrain transitions, jumps, knockback, hazard damage, or map identity validation.

Arena V2 should fix these problems by making the server the authority for topology, navigation, perception, tactical intent, and terrain effects while keeping the client as a replay-safe visualizer.

---

## 2. Arena Definition Contract

Arena V2 needs a shared arena format used by the server simulation and Godot client. The server owns simulation truth; the client owns visuals. Both must agree on the same arena identity and geometry version.

### Canonical arena file

Store canonical server arena definitions as JSON under a dedicated data directory, for example:

`Server/data/combat_v2/arenas/{arena_id}.json`

Godot scenes should reference the same `arena_id`, `arena_version`, and `checksum`. The Godot scene may contain richer visuals, but any gameplay-relevant shape must match the canonical server arena JSON.

### Required top-level fields

```json
{
  "arena_id": "arena_skirmish_v2",
  "arena_version": 1,
  "checksum": "sha256:...",
  "units": "cm",
  "bounds": {
    "min_x": -1200,
    "max_x": 1200,
    "min_z": -900,
    "max_z": 900
  },
  "spawn_zones": [],
  "obstacles": [],
  "terrain_zones": [],
  "cover_zones": [],
  "elevation_zones": [],
  "water_zones": [],
  "hazard_zones": [],
  "jumpable_barriers": [],
  "client_metadata": {}
}
```

### Field design

| Field | Purpose |
| --- | --- |
| `arena_id` | Stable logical identity used by battle snapshots, replay manifests, server arena loader, and Godot scene registry. |
| `arena_version` | Monotonic integer version for compatibility and replay stability. A replay must load the exact version used by the server. |
| `checksum` | Hash of normalized gameplay-relevant geometry. Used to detect server/client mismatch. |
| `bounds` | Server-authoritative rectangular simulation bounds in centimeters on X/Z axes. |
| `spawn_zones` | Team or role-specific spawn polygons/rectangles with deterministic spawn slot rules. |
| `obstacles` | Blocking gameplay geometry, such as walls, pillars, rocks, or closed gates. |
| `terrain_zones` | General terrain overlays that can modify movement cost and environment tags. |
| `cover_zones` | Areas or edges that can modify line of sight, ranged hit chance, or target priority. |
| `elevation_zones` | Height bands or platforms used for high ground, low ground, fall/knockback rules, and projectile modifiers. |
| `water_zones` | Water-specific zones with depth, movement penalty, drowning flags, and future water-walking support. |
| `hazard_zones` | Fire, acid, spikes, lava, or other damage/status zones. |
| `jumpable_barriers` | Low walls, gaps, rails, or ledges that can be crossed only by qualified movement. |
| `client_metadata` | Non-authoritative visual hints, asset ids, material tags, landmark labels, and Godot scene binding info. |

### Shape primitives

MVP should support a small deterministic set of shape primitives:

- `rect`: axis-aligned rectangle, fastest for pathing and tests.
- `circle`: radial zones for pools, fires, and area hazards.
- `polygon`: ordered points for irregular obstacles or terrain zones.
- `segment`: line barrier with thickness for walls, fences, and jumpable barriers.

Every gameplay shape should include:

```json
{
  "id": "pillar_center_01",
  "shape": "rect",
  "tags": ["blocking", "stone"],
  "metadata": {}
}
```

### Spawn zones

Spawn zones should be deterministic and team-aware:

```json
{
  "id": "team_a_west_spawn",
  "team": "A",
  "shape": "rect",
  "min_x": -1100,
  "max_x": -850,
  "min_z": -300,
  "max_z": 300,
  "facing_deg": 90,
  "slot_order": "center_out"
}
```

Rules:

- Team A and Team B spawn on opposite sides for the first arena.
- Spawn placement is derived from team, roster order, and `slot_order`; no client-side randomness.
- Spawn points must be passable and outside hazard zones unless the arena explicitly marks them as valid hazard starts.
- Spawn facing is server-authored and emitted in initial state or `ARENA_LOADED`.

### Server and Godot arena identity

The battle snapshot/replay manifest must include:

- `arena_id`
- `arena_version`
- `arena_checksum`

Godot must resolve `arena_id` to a local scene and verify that scene metadata declares the same `arena_version` and `arena_checksum`. If the client scene checksum differs, Godot should still replay semantic server events if possible, but it should show a debug-visible mismatch state and avoid claiming the replay is authoritative.

---

## 3. Server Arena Runtime

Arena V2 should be implemented as a layered runtime under Combat V2, without changing unrelated combat systems.

Proposed package:

`Server/app/services/combat_v2/arena/`

### Modules

| Module | Responsibility |
| --- | --- |
| `arena_schema.py` | Pydantic/dataclass schema for arena JSON, normalized shape definitions, checksum inputs, validation errors. |
| `arena_loader.py` | Load arena JSON by `arena_id`, validate version/checksum, cache immutable definitions, expose test helpers for fixture arenas. |
| `arena_runtime.py` | Runtime query facade for bounds, passability, spawn placement, region lookup, line-of-sight sampling, and environment tags. |
| `terrain_runtime.py` | Terrain zone evaluation: movement cost modifiers, enter/exit detection, stamina modifiers, water/fire/elevation tags. |
| `obstacle_runtime.py` | Blocking obstacle and jumpable barrier queries, segment intersection, path grid/navgraph occupancy, projectile blocker metadata. |

### Runtime objects

`ArenaDefinition` should be immutable after load. `ArenaRuntime` can precompute derived structures:

- normalized shape list
- obstacle spatial index
- terrain spatial index
- hazard spatial index
- navigation grid or graph
- line-of-sight blocker cache
- deterministic spawn slots

Use integer centimeters and deterministic math where possible. Floating point may be used for geometry helpers if all tie-breaks and rounding rules are explicit and covered by tests.

### Passability checks

`ArenaRuntime.is_passable(point, movement_profile)` should return a structured result, not only a boolean:

```python
PassabilityResult(
    passable=True,
    blocked_by=None,
    requires_tags=[],
    terrain_tags=["ground"],
    movement_cost_multiplier=1.0,
)
```

Passability must consider:

- arena bounds
- blocking obstacles
- unit radius clearance
- jumpable barriers
- movement mode tags such as `grounded`, `flying`, `water_walking`, `fire_immune`
- terrain restrictions such as deep water or lava

### Movement cost

`TerrainRuntime.movement_cost_at(point, movement_profile)` should combine zone effects deterministically:

- Base ground cost: `1.0`
- Water MVP: higher cost unless `water_walking` or `flying`
- Fire/hazard MVP: passable but undesirable, unless immune or healing
- High ground slope/steps: small cost modifier if used
- Cover zones: no cost change by default

When multiple zones overlap, use an explicit priority and combination rule:

1. Hard movement prohibitions.
2. Required movement tags.
3. Multiplicative cost modifiers clamped to a configured min/max.
4. Hazard risk score for AI path preference.

### Terrain enter/exit detection

Each combatant runtime should track current terrain memberships by zone id. On each authoritative movement update:

1. Query terrain/hazard/water/elevation memberships at previous and new positions.
2. Compute deterministic set difference.
3. Emit semantic enter/exit events only when membership changes.
4. Apply immediate enter effects before movement completion effects only if defined by the zone.

This keeps replay stable and avoids frame-dependent client-side trigger logic.

### Hazard ticks

Hazards should tick server-side only. A hazard zone needs:

```json
{
  "id": "fire_pool_01",
  "hazard_type": "fire",
  "tick_interval": 5,
  "damage": 8,
  "damage_type": "fire",
  "tags": ["fire", "hazard", "area_damage"]
}
```

Rules:

- Hazard timing is based on combat ticks, not wall-clock time.
- A combatant inside the zone at a hazard tick receives a deterministic hazard resolution.
- Resistance/immunity/healing transforms happen in server damage/effect resolution.
- Replay emits `HAZARD_DAMAGE` or future healing/status events with zone id and damage metadata.

### Environment tags

All arena features should expose tags. Examples:

- `blocking`
- `cover.light`, `cover.heavy`
- `terrain.ground`
- `terrain.water.shallow`
- `terrain.water.deep`
- `hazard.fire`
- `hazard.acid`
- `elevation.high`
- `barrier.jumpable`
- `projectile_blocking`
- `vision_blocking`

Skills and perks should depend on tags, not hardcoded zone ids. For example, water walking should allow movement through `terrain.water.*`; fire healing should transform effects from `hazard.fire`.

---

## 4. Pathfinding

Arena V2 should use deterministic pathfinding owned by the server.

### Navigation representation

MVP recommendation: deterministic square grid over arena bounds.

- Cell size: start with `50 cm` or `100 cm`, tune after prototype tests.
- Coordinates: integer grid indices mapped to cell centers in cm.
- Occupancy: blocked if unit radius clearance intersects blocking geometry.
- Terrain cost: sampled at cell center, optionally expanded by neighbor edge checks.
- Movement: 8-way movement with deterministic diagonal cost, or 4-way if simpler for initial tests.

Future option: navgraph or navmesh generated from arena geometry. The schema should not depend on grid internals.

### A* pathfinding

`ArenaRuntime.find_path(start, goal, movement_profile, path_options)` should:

- snap start and goal to nearest passable cells
- reject or reroute through blocked cells
- use A* with deterministic heuristic
- include movement cost and hazard risk cost
- return waypoints in world cm
- return diagnostics for replay/debug logs when no path is found

Suggested cost:

`edge_cost = distance_cost * terrain_multiplier + hazard_risk_penalty + tactical_bias_penalty`

The tactical layer can set path options like:

- `avoid_hazards=True`
- `allow_jump=True`
- `prefer_cover=True`
- `max_extra_path_ratio=1.8`

### Obstacle avoidance

Grid occupancy should inflate blocking obstacles by combatant radius. This prevents paths that visually clip through walls or pillars.

At movement execution time, the server should still validate each segment or next step:

- If the next waypoint became invalid due to dynamic effects, recompute path.
- If static validation fails, emit a server diagnostic in tests and choose a fallback behavior.
- The Godot client should never correct path authority; it only interpolates server positions.

### Path caching

Path caching is optional for MVP but useful if many combatants repeatedly path to nearby targets.

Cache key should include:

- `arena_id`
- `arena_version`
- start cell
- goal cell
- movement profile tags relevant to passability
- path options relevant to costs

Avoid caching exact target combatant positions unless quantized to grid cells. Clear cache when dynamic blockers are introduced in future phases.

### Deterministic tie-breaks

A* must define stable ordering:

- Neighbor order fixed, for example N, E, S, W, NE, SE, SW, NW.
- Open-set priority tuple: `(f_cost, h_cost, risk_cost, grid_z, grid_x, insertion_index)`.
- Cost values represented as integers where practical.
- Path smoothing uses deterministic rules or is disabled in MVP.

This ensures replay and repeated simulations produce identical paths from identical snapshots.

### Fallback if path not found

Fallback behavior must be tactical and deterministic:

1. Try nearest passable point around requested goal within increasing rings.
2. Try path to last known target position if direct goal is invalid.
3. Try path to a deterministic search waypoint or regroup point.
4. Hold position and face desired target/waypoint if no legal movement exists.
5. Emit no fake movement; optionally emit a low-importance path failure diagnostic in debug/test builds.

---

## 5. Perception / Search

Perception should replace global omniscience with deterministic server-side contact state.

### Vision radius

Each combatant gets a runtime vision radius derived from snapshot stats:

`vision_radius_cm = base_role_radius + vision * vision_scale + modifiers`

MVP values should be conservative and testable. Vision radius should be clamped to avoid extreme values from future equipment/perks.

### Field of view

MVP can start with 360-degree awareness if implementation risk needs to stay low, but the contract should support field of view:

- `fov_deg`: default 180 for forward cone, 360 for special senses.
- facing comes from current movement or target orientation.
- close-range awareness can use a small 360-degree radius to prevent absurd blind spots.

Recommended first playable version:

- Use radius + line of sight for target spotting.
- Add forward cone once facing is stable and model correction is validated.

### Line of sight

`ArenaRuntime.has_line_of_sight(observer, target, perception_profile)` should:

- test segment between eye/sample points in X/Z space
- consider `vision_blocking` obstacles
- optionally reduce confidence through cover zones in later phases
- ignore purely decorative client metadata
- use deterministic geometry intersection and explicit rounding

For larger units, use center-to-center LOS in MVP. Future improvement can sample multiple target points for partial cover.

### Target spotted/lost

Each team or combatant should maintain known enemy state:

```python
KnownTargetState(
    target_id="...",
    visible=True,
    last_seen_position=(x, z),
    first_spotted_tick=123,
    last_visible_tick=130,
    spotted_by=["ally_1"],
)
```

Rules:

- `TARGET_SPOTTED` emits when visibility changes from unknown/not visible to visible.
- `TARGET_LOST` emits after deterministic loss conditions, not merely one failed sample if grace is configured.
- Last known position remains available for search/pathing.
- Sharing vision between allies should be explicit. MVP can use team-shared spotted state to simplify tactics.

### Deterministic search waypoints

Before contact, heroes should not run directly at hidden enemies. Each arena should define or derive search waypoints:

- center lane
- left flank
- right flank
- high ground
- cover approach
- water/hazard avoidance route

The runtime should choose waypoints deterministically based on:

- team id
- combatant roster order
- role
- battle seed if randomness is already deterministic and replay-safe

Example:

- Vanguard: center approach waypoint.
- Ranged striker: cover or high-ground waypoint.
- Support: regroup point behind vanguard.
- Flanker: side waypoint.

### Exploration behavior before contact

Before any target is spotted:

- Move from spawn to assigned search waypoint.
- Face likely threat direction.
- Regroup if allies are too far apart.
- Avoid known hazards even without enemy contact.
- Do not cast targeted skills without visible or known valid targets.

Once contact is made, tactical movement can switch to approach, maintain range, kite, retreat, or protect ally.

---

## 6. Tactical Movement AI

Tactical AI should be a thin deterministic decision layer above perception and pathfinding. It should select intents; the arena runtime executes legal movement.

### Intent model

Each tick or decision interval, a combatant can produce:

```python
MovementIntent(
    intent_type="maintain_range",
    target_combatant_id="enemy_1",
    desired_range_cm=650,
    path_options={"avoid_hazards": True, "prefer_cover": True},
)
```

The movement runtime translates intent into path assignment or waypoint progress.

### Approach

Use when a visible or last-known target is outside effective range.

- Melee heroes path to an engagement ring around the target.
- Ranged heroes path to preferred range, not target center.
- Avoid hazards unless crossing risk is justified by target priority.
- Recompute if target moves significantly or LOS is lost.

### Maintain range

Use when the hero can attack from current distance but should keep spacing.

- Move laterally or backward if too close.
- Step forward if too far.
- Prefer cells with LOS to target.
- Prefer cover/high ground when configured.
- Avoid micro-jitter by adding hysteresis bands around preferred range.

### Retreat

Use when low HP, outnumbered, under hazard pressure, or threatened by melee.

- Path away from immediate threat toward a safe waypoint.
- Do not retreat into known fire/water hazard unless no better path exists.
- Prefer allies/regroup points if available.
- Emit normal movement/path events, not a special retreat event unless later needed for UI.

### Kite

Use mostly for ranged heroes against melee threats.

- Maintain weapon range while preserving LOS.
- Move along safe cells that increase or preserve distance.
- Avoid backing into bounds or obstacles.
- Repath if direct line of fire is blocked.
- Attack cadence remains server-authoritative; movement should not grant client-side extra attacks.

### Regroup

Use before contact, after target loss, or when allies spread too far.

- Select deterministic team regroup anchor.
- Support heroes favor ally centroid.
- Low HP heroes favor protected positions behind allies.
- Avoid grouping inside hazard zones.

### Avoid hazards

Use both as a path cost and immediate safety behavior.

- If currently inside a damaging hazard, choose nearest safe passable cell unless another higher priority action overrides it.
- Fire-immune heroes may ignore fire hazard cost.
- Fire-healing heroes may prefer fire zones only when healing is beneficial and not tactically suicidal.

### Use cover

MVP cover can be advisory, not a full cover-shooter system.

- Ranged heroes prefer cover cells with LOS to target.
- Low HP heroes prefer cover cells that break enemy LOS.
- Cover can modify hit chance later, but first phase should at least support cover-aware movement scoring.

### Protect ally

Use for tank/support behavior.

- Move toward threatened ally.
- Interpose near ally if melee enemy is approaching.
- Prefer positions that block direct approach paths or hold choke points.
- Future skills can consume the same intent to shield, taunt, or body-block.

---

## 7. Stat Coupling

Arena V2 should make stats visible through movement, perception, pacing, and environment handling. Formulas should be centralized and tested, not scattered inside AI modules.

| Stat or derived value | Arena/combat effect |
| --- | --- |
| `speed` | Primary contributor to move speed and maximum path progress per tick. Can reduce traversal time over normal ground. |
| `agility` | Contributes to turn speed, acceleration smoothing, dodge, jump success/height, and kiting responsiveness. |
| `stamina` | Fuels sprinting, jumping, swimming, hazard escape, and prolonged kiting. Low stamina can reduce speed or increase recovery delays. |
| `vision` | Increases vision radius, target acquisition reliability, and potentially projectile/skill targeting confidence. |
| `defense` | Contributes to damage mitigation and knockback resistance; may reduce forced movement distance. |
| `willpower` | Contributes to hazard panic resistance, maintain-regroup discipline, fear/control resistance, and drowning/fire endurance in future rules. |
| `luck` | Should not drive navigation randomness directly. Can influence rare proc systems later through deterministic rolls. |
| `accuracy` | Affects hit chance and possibly ranged obstruction/cover penalties. |
| `evasion` | Affects dodge and potentially opportunity to avoid incoming projectiles or telegraphed hazards. |
| `armor_efficiency` | Defense mitigation against damage after hit resolution. |
| role/range fields | Preferred distance, attack interval baseline, search waypoint preference, and tactical intent priority. |

### Move speed

Use existing `move_speed_cm_per_tick` as the starting source of truth. Arena V2 should apply terrain/runtime modifiers:

`effective_move_cm = base_move_speed_cm_per_tick * terrain_multiplier * status_multiplier * stamina_multiplier`

Clamp and round deterministically.

### Turn speed

Turn speed should affect facing and field of view, not instantly rotate models for free.

- Higher agility increases degrees turned per tick.
- Server emits facing in movement/combat events.
- Client interpolates facing but does not decide authority.

### Attack interval

Attack interval can remain mostly role-derived during initial arena work, but Arena V2 should plan for:

- agility/speed reducing attack interval within caps
- stamina exhaustion increasing interval
- terrain penalties affecting attack pacing only when explicitly designed

Do not silently rebalance existing attacks during early arena phases.

### Hit chance and dodge

Maintain deterministic server hit resolution. Arena V2 can add:

- cover penalty to attacker accuracy
- high-ground bonus
- target movement/evasion modifier
- LOS/obstruction requirement before ranged attacks

All additions should be event-visible through payload flags or debug fields where needed.

### Defense mitigation

Defense remains damage mitigation but should also be available for:

- knockback resistance
- shove/throw collision damage reduction
- hazard impact mitigation if damage type allows it

### Projectile speed

Future projectile runtime should derive projectile speed from skill definition plus attacker stats/perks. Replay should emit projectile semantic events or presentation hints, while hit timing remains server-authoritative.

### Jump ability

Jumpable barrier crossing should depend on:

- agility
- stamina
- movement tags
- barrier difficulty
- status effects

MVP can implement deterministic allow/deny thresholds before adding failure rolls.

### Stamina cost

Arena actions that should eventually consume stamina:

- sprinting
- jumping
- swimming/deep water movement
- resisting knockback
- rapid kiting
- climbing/elevation transitions

MVP can record planned stamina hooks without enabling broad stamina depletion until balance is ready.

### Vision

Vision should affect:

- sight radius
- field-of-view width or perception confidence
- target lost grace period
- ability to detect hidden/flanking enemies

### Resistance to terrain/hazards

Resistance should be tag-based:

- `fire_resistance`
- `fire_immune`
- `fire_healing`
- `water_walking`
- `drowning_resistance`
- `flying`
- `knockback_resistance`

Runtime movement and hazard resolution should query capabilities from combatant tags/modifiers instead of hardcoding hero classes.

---

## 8. Environment Interactions

Environment interactions should be delivered in layers. MVP should create the runtime contracts needed for future skills/perks without implementing every fantasy interaction immediately.

### MVP

| Feature | Server behavior | Replay/client behavior |
| --- | --- | --- |
| Blocking obstacles | Prevent movement and line of sight if tagged `vision_blocking`; pathfinding routes around them. | Render visual obstacle nodes; debug overlay can show blocked grid cells. |
| Water zones | Apply movement cost and water tags. Deep water can be marked future-only for drowning. | Show water visual placeholder and terrain enter/exit events. |
| Fire/hazard zones | Apply server hazard ticks and AI avoidance cost. | Show hazard placeholder, hazard damage events, and optional warning/debug zone. |
| Jumpable obstacles | Allow crossing only through explicit barrier logic and movement tags/stats. | Show jump start/land events with simple arc interpolation. |
| High ground | Tag elevation zones and expose high/low relation for future hit/vision modifiers. | Show raised platform/visual marker; replay positions remain X/Z plus optional height metadata. |

### Future

| Feature | Required contract |
| --- | --- |
| Flying | Movement profile ignores ground blockers/terrain cost unless obstacle has `blocks_flying`; may alter LOS and elevation. |
| Water walking | Movement profile treats water as ground and avoids drowning state. |
| Drowning | Deep water membership starts `DROWN_STARTED`; server ticks drowning after grace period; `DROWN_ENDED` on exit or immunity. |
| Fire healing | Fire hazard resolution converts damage into healing or buff if combatant has `fire_healing`. |
| Telekinesis throw into hazard | Forced movement path checks collision and final zone membership; hazard effects trigger from authoritative landing. |
| Projectile collision with obstacles | Projectile traces query `projectile_blocking` geometry before applying hit. |

Future interactions should reuse:

- environment tags
- passability checks
- line/segment intersection
- terrain membership
- semantic replay events

---

## 9. Replay Events

Arena V2 events must be semantic, compact, deterministic, and replay-safe. The client should render what happened, not recalculate gameplay decisions.

### Event additions

| Event | Purpose | Key payload fields |
| --- | --- | --- |
| `ARENA_LOADED` | Declares arena identity and version used by the server. | `arena_id`, `arena_version`, `arena_checksum`, `bounds`, optional `spawn_points`. |
| `PATH_ASSIGNED` | Combatant received a new authoritative path. | `path_id`, `waypoints`, `intent_type`, `target_id`, `reason`, `cost_debug` optional. |
| `WAYPOINT_REACHED` | Combatant reached a path waypoint. | `path_id`, `waypoint_index`, `position`. |
| `TARGET_SPOTTED` | Target became visible/known. | `target_id`, `spotted_by`, `position`, `los_clear`, `vision_source`. |
| `TARGET_LOST` | Target visibility was lost. | `target_id`, `last_seen_position`, `lost_by`, `reason`. |
| `TERRAIN_ENTERED` | Combatant entered terrain/water/elevation/cover/hazard zone. | `zone_id`, `zone_type`, `tags`, `position`. |
| `TERRAIN_EXITED` | Combatant exited a zone. | `zone_id`, `zone_type`, `tags`, `position`. |
| `JUMP_STARTED` | Combatant started crossing a jumpable barrier. | `barrier_id`, `from_position`, `to_position`, `duration_ticks`. |
| `JUMP_LANDED` | Combatant completed jump movement. | `barrier_id`, `position`, `success`, `landing_tags`. |
| `KNOCKBACK_STARTED` | Forced movement began. | `source_id`, `from_position`, `planned_to_position`, `cause`, `distance_cm`. |
| `KNOCKBACK_ENDED` | Forced movement ended after collision or full travel. | `source_id`, `position`, `collision_id`, `terrain_tags`. |
| `HAZARD_DAMAGE` | Hazard dealt damage. | `zone_id`, `hazard_type`, `damage`, `damage_type`, `resisted`, `position`. |
| `DROWN_STARTED` | Combatant entered drowning state. | `zone_id`, `water_depth`, `grace_ticks`. |
| `DROWN_ENDED` | Drowning state ended. | `zone_id`, `reason`, `duration_ticks`. |

### Event rules

- Events describe committed server state, not client predictions.
- Position fields use server units and existing replay coordinate conventions.
- `PATH_ASSIGNED` waypoints can be omitted or truncated in non-debug replay modes only if the client does not need them for visualization. For deterministic visual debugging, include full path.
- Terrain events are emitted on zone membership changes, not every tick.
- Hazard events are emitted only when damage/healing/status actually resolves.
- Target spotted/lost should be team-visible in payload if the AI uses team-shared perception.
- Existing combat events should continue to work. Arena V2 events extend the stream rather than replacing the replay contract.

---

## 10. Godot Client Implementation

Godot remains a replay client. It should visualize the authoritative arena and event stream without deciding combat outcomes.

### Editable arena scene

Create an editable Godot arena scene for each `arena_id`, for example:

`client/scenes/combat/arenas/arena_skirmish_v2.tscn`

Scene should contain:

- root node with exported `arena_id`
- exported `arena_version`
- exported `arena_checksum`
- visual floor/bounds
- spawn marker nodes
- obstacle nodes
- terrain zone visual/debug nodes
- camera anchors
- optional debug overlay nodes

### Arena id mapping

Add a client-side registry:

```gdscript
{
  "arena_skirmish_v2": "res://scenes/combat/arenas/arena_skirmish_v2.tscn"
}
```

Replay loading flow:

1. Read `arena_id`, `arena_version`, and `arena_checksum` from manifest or `ARENA_LOADED`.
2. Load mapped scene.
3. Validate scene metadata against replay metadata.
4. Spawn hero visuals at server positions.
5. Apply replay events.

### Spawn markers

Spawn markers should be authoring aids and validation references:

- `Spawn_A_01`, `Spawn_A_02`, etc.
- `Spawn_B_01`, `Spawn_B_02`, etc.
- Facing arrows or forward vectors.

The server remains authoritative for actual spawn positions. Godot markers help artists line up visuals with server JSON.

### Obstacle visual nodes

Obstacles should have stable ids matching server JSON where feasible:

- `Obstacle_pillar_center_01`
- `Obstacle_wall_north_01`

Godot obstacle visuals can be richer than server geometry, but their gameplay id and approximate shape should match the server definition. Debug mode should be able to show the server gameplay bounds separately from art meshes.

### Terrain zones

Terrain zones should be represented by lightweight visual/debug nodes:

- water plane or material placeholder
- fire/hazard decal or particle placeholder
- cover/elevation debug tint
- collision disabled for replay unless needed by camera/selection

Client zone visuals should not apply damage, slow movement, or decide enter/exit. Those come from replay events.

### Water/fire visual placeholders

MVP visuals can be simple:

- Water: translucent blue plane with edge markers.
- Fire/hazard: red/orange decal or low-cost particle loop.
- High ground: raised mesh or platform material.
- Jumpable barrier: low wall/rail with optional debug label.

These placeholders should be stable enough to validate replay positions before final art.

### Server position interpolation

Godot should interpolate between authoritative server positions:

- Use event time/tick as source.
- Smooth movement between `MOVE`, `PATH_ASSIGNED`, and waypoint events.
- Do not extrapolate gameplay state beyond available events except visual-only interpolation.
- Snap or correct if accumulated error exceeds a small threshold.
- Preserve current replay pause/seek behavior if present.

### Path visualization debug mode

Debug mode should show:

- current assigned path polyline
- next waypoint
- reached waypoints
- blocked grid cells if included in debug metadata
- spotted target links
- last known target position
- terrain enter/exit markers

This should be toggleable and disabled by default for normal replay.

### Model facing correction

Arena V2 depends on facing for line of sight and presentation. Godot should:

- apply server `facing_deg`
- correct model forward-axis mismatch in a single adapter layer
- avoid per-model ad hoc rotations in event code
- interpolate turn motion visually without changing server timing

### Camera behavior

First playable camera goals:

- frame both teams during pre-contact search
- follow active combat cluster after contact
- zoom out when combatants spread out
- keep hazard/terrain context visible during important interactions
- avoid clipping into high ground/obstacles

Camera should consume replay state and event importance. It should not infer hidden targets before `TARGET_SPOTTED`.

---

## 11. Implementation Phases

Each phase should be shippable and testable without redesigning unrelated systems.

### 1. Arena schema + prototype arena JSON/scene

- Add `arena_schema.py`.
- Add one canonical arena JSON with bounds, opposite spawn zones, one blocking obstacle, one water zone, one fire zone, one high-ground zone, and one jumpable barrier.
- Add or stub matching Godot arena scene metadata.
- Add checksum generation/validation.

### 2. Server arena loader/runtime

- Add `arena_loader.py`, `arena_runtime.py`, `terrain_runtime.py`, and `obstacle_runtime.py`.
- Load by `arena_id` from battle initial state.
- Validate bounds/spawns/passability.
- Expose passability, terrain membership, environment tags, and spawn placement queries.
- Emit or prepare `ARENA_LOADED`.

### 3. Pathfinding around blocking obstacles

- Add deterministic grid generation.
- Implement A* with stable tie-breaks.
- Route movement toward goals through waypoints.
- Keep current combat decisions mostly intact, but replace direct arena movement with path-aware movement where scoped.
- Add debug replay metadata for paths.

### 4. Perception/search

- Add vision radius and LOS checks.
- Add spotted/lost state.
- Add deterministic search waypoints before first contact.
- Prevent targeted attacks/casts against unseen targets unless rules explicitly allow last-known targeting.

### 5. Stat-driven movement/pacing

- Centralize movement profile creation from combatant snapshot stats.
- Apply terrain-aware move speed.
- Add facing/turn speed model if needed for FOV.
- Keep attack interval changes behind explicit tests and balance review.

### 6. Terrain zones and hazards

- Add terrain enter/exit tracking.
- Add water movement cost.
- Add fire/hazard ticks and `HAZARD_DAMAGE`.
- Add AI hazard avoidance cost.

### 7. Tactical retreat/kite/regroup

- Add movement intent scoring.
- Implement approach, maintain range, retreat, kite, regroup, avoid hazard, use cover, and protect ally behaviors incrementally.
- Add hysteresis to avoid jitter.
- Add role-specific priorities.

### 8. Godot arena visualization integration

- Load arena scene by `arena_id`.
- Validate version/checksum.
- Render spawn markers, obstacles, water/fire/high-ground placeholders.
- Add path debug visualization.
- Improve server position interpolation and facing correction.
- Add camera behavior for search/contact/combat clusters.

---

## 12. Tests

Tests should be added phase by phase. Determinism and replay compatibility are the most important risks.

### Phase 1 tests: schema + prototype arena

- Valid arena JSON loads into schema.
- Missing required fields fail with clear validation errors.
- Invalid shape definitions fail validation.
- Checksum is stable for normalized geometry.
- Client-only metadata does not affect gameplay checksum unless explicitly included.
- Spawn zones are inside bounds and non-overlapping if required.

### Phase 2 tests: loader/runtime

- Arena loader resolves known `arena_id`.
- Unknown `arena_id` fails clearly.
- Version/checksum mismatch is detectable.
- Passability returns blocked for obstacle interiors.
- Passability returns false outside bounds.
- Terrain membership returns expected water/fire/elevation zones.
- Spawn placement is deterministic for identical rosters.

### Phase 3 tests: pathfinding

- A* finds a route around a blocking obstacle.
- A* never returns waypoints inside blocked cells.
- Same start/goal produces identical path across repeated runs.
- Tie-break fixtures produce stable route choice.
- Path not found fallback chooses nearest valid fallback or hold behavior.
- Hazard cost changes path preference without making passable cells blocked.

### Phase 4 tests: perception/search

- Target outside vision radius is not spotted.
- Target inside radius but behind LOS blocker is not spotted.
- Target inside radius with clear LOS emits `TARGET_SPOTTED`.
- Target loss emits after configured deterministic grace.
- Last-known position persists after loss.
- Pre-contact heroes move to deterministic search waypoints instead of enemy exact positions.

### Phase 5 tests: stat-driven movement/pacing

- Higher speed produces greater legal progress per tick on same terrain.
- Water slows non-water-walking combatants.
- Agility-derived turn speed changes facing deterministically if FOV is enabled.
- Vision stat changes spotting threshold.
- Movement speed modifiers are clamped and rounded consistently.

### Phase 6 tests: terrain zones and hazards

- Entering water emits `TERRAIN_ENTERED`.
- Leaving water emits `TERRAIN_EXITED`.
- Standing in fire applies hazard damage on expected ticks.
- Fire-immune combatant avoids damage when capability exists.
- Hazard damage payload contains zone id, damage type, and position.
- AI path cost avoids fire when a safe route is available.

### Phase 7 tests: tactical movement

- Melee hero approaches visible ranged target.
- Ranged hero maintains preferred range.
- Ranged hero kites when melee threat closes.
- Low HP hero retreats toward safe/regroup waypoint.
- Support/tank moves toward threatened ally when protect behavior is active.
- Movement intent hysteresis prevents oscillation near range thresholds.

### Phase 8 tests: Godot visualization

- Replay loads correct arena scene for `arena_id`.
- Scene metadata mismatch is reported visibly in debug/log output.
- Spawned heroes appear at server positions and facing.
- Path debug mode draws server waypoints.
- Terrain enter/exit events trigger visual state changes only, not gameplay.
- Movement interpolation follows server positions without large drift.
- Camera frames pre-contact search and post-contact fight cluster.

### Cross-phase regression tests

- Same battle snapshot and seed produce identical event signatures.
- Replay manifest includes arena identity fields.
- Existing non-Arena V2 replay tests continue to pass until explicitly migrated.
- Arena V2 events preserve monotonic sequence, tick, and time ordering.
- Combat result determinism holds after pathing/perception additions.

---

## 13. Acceptance Criteria

A good first playable Arena V2 fight should demonstrate tactical arena behavior without requiring final art or every future perk.

Required first-playable outcome:

- Heroes spawn apart on opposite sides of the arena.
- Heroes search before contact using deterministic waypoints instead of running directly at hidden enemies.
- A hero spots an enemy only when vision and line of sight allow it.
- The replay emits `TARGET_SPOTTED` and later `TARGET_LOST` when applicable.
- At least one hero paths around a blocking obstacle instead of moving through it.
- A ranged hero tries to fire from distance and maintain preferred range.
- A melee hero closes distance through valid pathing.
- A low HP hero retreats toward a safer position instead of continuing direct pursuit.
- Fire and water zones affect behavior: water changes movement cost and fire is avoided or causes hazard damage.
- Jumpable barrier support exists in the contract and emits `JUMP_STARTED`/`JUMP_LANDED` once enabled.
- Replay shows correct authoritative positions, facing, terrain transitions, path debug data, and hazard damage.
- Godot loads the matching arena scene by `arena_id` and validates `arena_version`/`checksum`.
- The client never determines gameplay outcomes; it renders server-authoritative semantic events.

---

## Concise Summary

Arena V2 should introduce a shared arena contract, immutable server arena definitions, deterministic runtime queries, A* pathfinding, perception/search state, tactical movement intents, stat-driven movement/perception hooks, terrain/hazard interactions, and semantic replay events. The server remains authoritative for every gameplay decision, while Godot loads the matching arena scene by identity and renders positions, paths, facing, terrain transitions, and hazards from the replay stream.
