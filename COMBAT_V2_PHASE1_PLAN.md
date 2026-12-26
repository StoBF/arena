# COMBAT V2 PHASE 1 PLAN

## 1. Objective
Phase 1 delivers the **foundation layer** for Combat V2 without attempting to build the full simulator loop.

Phase 1 should deliver:
- one **canonical combat state loading path** for tactical room battles
- one **immutable battle-start snapshot format**
- one **runtime model package** for future simulation code
- one **event envelope schema** for authoritative battle events
- one **replay manifest schema** for future Godot consumption
- one **new persistence design** for Combat V2 battle records, participants, events, checkpoints, and manifests
- one **additive integration boundary** so `Server/app/routers/battle_room.py` can prepare Combat V2 battle state without replacing the current simulator yet

Phase 1 intentionally does **not** deliver:
- the full simulation loop
- movement resolution
- target selection AI
- damage / heal / control resolution logic
- client replay playback
- replacement of `Server/app/services/tactical_battle_simulation.py`
- refactors of unrelated PvP / raid / live-battle systems

Phase 1 should clearly separate:
- **authoritative battle data**: immutable snapshot, event schema, checkpoints, manifest, battle metadata
- **projections for UI/result endpoints**: existing `BattleResult.battle_log`, `tactical_recap`, rewards
- **presentation hints for replay**: cinematic tags, importance, optional camera hints; these are never authoritative gameplay state

## 2. Existing Files To Reuse

| Area | Existing file(s) | Exact class/function(s) to reuse | Reuse rule |
| --- | --- | --- | --- |
| Hero loading | `Server/app/database/models/hero.py` | `Hero`, `HeroStats`, `HeroTag`, `HeroSkill`, `HeroSkillEffect`, `SkillsCatalog` | Reuse the ORM models and relationships directly for Combat V2 loading. |
| Hero eligibility | `Server/app/services/hero_operational_state.py` | `validate_heroes_for_room_roster`, `validate_hero_for_combat_engagement` | Reuse for authoritative pre-battle legality checks. |
| Derived stats | `Server/app/core/derived_stats.py` | `compute_derived_for_hero` | Reuse as the starting point for battle-start stat derivation, then extend inside Combat V2 snapshot assembly. |
| Equipment loading | `Server/app/database/models/models.py` | `Equipment`, `Item`, `ItemInstance` | Reuse ORM models only; do not create a second equipment source of truth. |
| Equipment stat merge | `Server/app/core/item_stat_map.py` | `equipment_stat_totals`, `ITEM_BONUS_STAT_MAP` | Reuse as the canonical existing equipment bonus aggregator. |
| Skill loading | `Server/app/database/models/hero.py` | `HeroSkill.catalog_entry`, `HeroSkill.effects`, `SkillsCatalog.target_type`, `SkillsCatalog.target_team`, `SkillsCatalog.cast_type`, `SkillsCatalog.control_tier` | Reuse raw persisted skill/effect data; do not reuse the coarse `heal/buff/damage` collapse logic. |
| Skill query pattern | `Server/app/routers/battle_room.py` | eager loading pattern inside `_load_combat_hero()` using `joinedload(HeroSkill.catalog_entry)` and `selectinload(HeroSkill.effects)` | Reuse the eager-loading pattern only, not the conversion logic. |
| Perk loading | `Server/app/database/models/perk.py` | `Perk`, `HeroPerk` | Reuse as the authoritative perk source because tactical rooms already consume it. |
| Tactical directives | `Server/app/database/models/battle_room.py` | `HeroOrder`, `BattleRoom.team_a_directives`, `BattleRoom.team_b_directives` | Reuse stored order/directive state as-is. |
| Directive normalization | `Server/app/domain/tactical_planning.py` | `normalize_ally_directive` | Reuse so Combat V2 reads the same normalized directive shape as tactical planning UI. |
| Trust links | `Server/app/services/hero_pair_trust.py` | `load_trust_map_for_hero_ids` | Reuse as the canonical trust-loading function. |
| Trust math | `Server/app/domain/hero_synergy.py` | `normalize_pair`, `tier_from_points` | Reuse for deterministic trust lookup and future tier derivation. |
| Battle room orchestration | `Server/app/routers/battle_room.py` | `_simulate_and_persist`, `get_result` | Reuse the room lifecycle/orchestration shell; replace only the simulation boundary over time. |
| Battle room cleanup | `Server/app/services/tactical_room_cleanup.py` | `cleanup_room_terminal_state` | Reuse; Combat V2 should not duplicate room cleanup logic. |
| Tactical recap projection | `Server/app/domain/tactical_recap.py` | `build_tactical_recap` | Reuse later as a projection over Combat V2 events, not as authoritative battle state. |
| Tactical room realtime | `Server/app/services/tactical_room_realtime.py` | `broadcast_room`, `emit_planning_sync_for_socket`, `register_ws_client`, `unregister_ws_client` | Reuse existing planning/result WS infrastructure; Phase 1 does not add replay WS yet. |

Additional reuse constraints:
- Do **not** reuse `Server/app/services/combat.py`.
- Do **not** reuse `Server/app/services/actions.py`.
- Do **not** reuse `Server/app/services/tactical_battle_simulation.py` for Combat V2 state models.
- Do **not** reuse `Server/app/routers/battle_room.py::_load_combat_hero()` beyond its ORM eager-loading pattern.

## 3. New Modules To Create

| Proposed file path | Responsibility |
| --- | --- |
| `Server/app/services/combat_v2/__init__.py` | Package entrypoint; exports the Phase 1 public surface. |
| `Server/app/services/combat_v2/runtime_models.py` | Authoritative internal models: immutable snapshots plus mutable runtime dataclasses. This is the central type foundation for Combat V2. |
| `Server/app/services/combat_v2/skill_compiler.py` | Converts `HeroSkill + SkillsCatalog + HeroSkillEffect + perk context` into `CompiledSkill` and `CompiledEffect`. |
| `Server/app/services/combat_v2/snapshot_builder.py` | Implements `CombatSnapshotBuilder` and `build_room_battle_snapshot(room_id)`; loads room state, heroes, equipment, perks, directives, and trust into `InitialBattleState`. |
| `Server/app/services/combat_v2/persistence_service.py` | Writes and reads Combat V2 battle rows, participant snapshots, empty or future event streams, checkpoints, and replay manifests. |
| `Server/app/services/combat_v2/room_bridge.py` | Integration boundary called from `battle_room.py`; prepares Combat V2 state in shadow mode without replacing the existing simulator yet. |
| `Server/app/schemas/combat_v2_events.py` | Pydantic event envelope, event-type enum, payload typing helpers, version constants. |
| `Server/app/schemas/combat_v2_replay.py` | Pydantic `InitialBattleState`, `ReplayManifest`, `BattleSummary`, and `ReplayCheckpoint` schemas for persistence/API use. |
| `Server/app/database/models/combat_v2.py` | SQLAlchemy models for Combat V2 battles, participants, events, checkpoints, and replay manifests. |
| `Server/tests/test_combat_v2_snapshot_builder.py` | Unit/integration tests for canonical room snapshot loading and checksum stability. |
| `Server/tests/test_combat_v2_event_schema.py` | Tests for event envelope validation, versioning, and ordering assumptions. |
| `Server/tests/test_combat_v2_persistence_service.py` | Tests for writing and reading Combat V2 battle metadata, participants, checkpoints, and manifests. |
| `Server/tests/test_combat_v2_room_bridge.py` | Tests for the `battle_room.py` integration boundary in shadow/preparation mode. |

Existing files that will need additive updates once Phase 1 is implemented:
- `Server/app/database/models/__init__.py`
- `Server/app/routers/battle_room.py`
- optionally `Server/app/schemas/__init__.py` if the project exposes schema modules centrally

## 4. CombatSnapshotBuilder Design

### Exact input sources
`CombatSnapshotBuilder.build_room_battle_snapshot(room_id)` should load from:
- `Server/app/database/models/battle_room.py::BattleRoom`
- `Server/app/database/models/battle_room.py::HeroOrder`
- `Server/app/domain/tactical_planning.py::normalize_ally_directive`
- `Server/app/services/hero_operational_state.py::validate_heroes_for_room_roster`
- `Server/app/database/models/hero.py::Hero`
- `Server/app/database/models/hero.py::HeroStats`
- `Server/app/database/models/hero.py::HeroTag`
- `Server/app/database/models/hero.py::HeroSkill`
- `Server/app/database/models/hero.py::HeroSkillEffect`
- `Server/app/database/models/hero.py::SkillsCatalog`
- `Server/app/database/models/models.py::Equipment`
- `Server/app/database/models/models.py::Item`
- `Server/app/database/models/models.py::ItemInstance`
- `Server/app/core/item_stat_map.py::equipment_stat_totals`
- `Server/app/database/models/perk.py::HeroPerk`
- `Server/app/database/models/perk.py::Perk`
- `Server/app/services/hero_pair_trust.py::load_trust_map_for_hero_ids`
- `Server/app/core/derived_stats.py::compute_derived_for_hero`

### Exact output structure
The builder should return one immutable `InitialBattleState` containing:
- battle metadata:
  - `battle_uuid`
  - `room_id`
  - `mode`
  - `arena_id`
  - `tick_rate`
  - `sim_version`
  - `event_schema_version`
  - `replay_schema_version`
- deterministic identity:
  - `snapshot_checksum`
  - `seed_fingerprint`
- normalized team context:
  - `team_a_user_ids`
  - `team_b_user_ids`
  - `team_directives`
- ordered `participants: list[CombatantSnapshot]`
- optional `build_warnings: list[str]` for shadow-mode compatibility during rollout

### Exact merge order
The merge order should be fixed and never inferred ad hoc:
1. Load `BattleRoom`.
2. Validate room mode, roster completeness, and room status.
3. Load and normalize `HeroOrder` rows.
4. Normalize `team_a_directives` and `team_b_directives`.
5. Load hero ORM rows with eager relationships:
   - `stats`
   - `tags`
   - `skills.catalog_entry`
   - `skills.effects`
   - `equipment_items.item`
   - `equipment_items.item_instance`
   - `perks.perk`
6. Run `validate_heroes_for_room_roster`.
7. Compute equipment totals with `equipment_stat_totals`.
8. Merge perk passive modifiers on top of equipment-adjusted stats.
9. Compute derived stats from the merged pre-battle stat block.
10. Compile skills/effects into `CompiledSkill` / `CompiledEffect`.
11. Load trust map for all roster hero ids and fan out per combatant.
12. Assign deterministic spawn slots and `combatant_id` values.
13. Build immutable `CombatantSnapshot` rows in roster order.
14. Build `InitialBattleState`.
15. Canonicalize and hash the immutable payload to produce `snapshot_checksum`.
16. Derive `seed_fingerprint` from stable seed material.

### Validation rules
Hard-fail rules:
- room must exist
- room must be in `planning` or `simulating` preparation path, depending on call site
- roster sizes must match `BattleRoom.mode`
- no duplicate hero ids across both teams
- every hero must have one `HeroStats` row
- every roster hero must pass `validate_heroes_for_room_roster`
- every `HeroSkill` with a non-null catalog reference must resolve to `SkillsCatalog`
- every compiled participant must have a valid spawn slot

Soft-normalization rules for Phase 1 shadow mode:
- if a hero has no active perks, compile an empty perk modifier map
- if a hero has no skills, compile an empty skill list and rely on future default basic-attack rules
- if a `HeroSkill` exists but has no `HeroSkillEffect` rows, keep a build warning and mark the skill as compiled with `effects=[]`; do not invent damage/heal behavior in Phase 1

### Immutable fields
These must be immutable after the builder returns:
- all `CombatantSnapshot` fields
- all `CompiledSkill` fields
- all `CompiledEffect` fields
- room/team directives embedded in `InitialBattleState`
- trust values embedded in `InitialBattleState`
- spawn positions and slot order
- `battle_uuid`
- `snapshot_checksum`
- `seed_fingerprint`
- version fields

Mutable state belongs only in future `CombatantRuntime` and later checkpoint/event rows.

### Checksum generation strategy
Use canonical JSON serialization with:
- sorted keys
- compact separators
- all participant lists sorted by deterministic combat roster order
- no wall-clock timestamps
- no DB primary keys from new Combat V2 tables

Checksum input must include:
- `room_id`
- `mode`
- `arena_id`
- `tick_rate`
- `sim_version`
- normalized directives
- ordered participant snapshots

Recommended algorithm:
- `sha256(canonical_json_bytes).hexdigest()`

Recommended seed fingerprint:
- `sha256(f"{sim_version}:{room_id}:{snapshot_checksum}".encode()).hexdigest()[:16]`

The checksum is authoritative build identity.
The seed fingerprint is deterministic RNG identity.

### Pseudocode
```python
async def build_room_battle_snapshot(room_id: int) -> InitialBattleState:
    room = await _load_room(room_id)
    _validate_room_ready_for_snapshot(room)

    team_directives = {
        "a": normalize_ally_directive(dict(room.team_a_directives or {})),
        "b": normalize_ally_directive(dict(room.team_b_directives or {})),
    }

    order_rows = await _load_room_orders(room_id)
    orders_by_hero_id = {row.hero_id: row for row in order_rows}

    ordered_hero_ids_a = [int(x) for x in (room.team_a_hero_ids or [])]
    ordered_hero_ids_b = [int(x) for x in (room.team_b_hero_ids or [])]
    ordered_hero_ids = ordered_hero_ids_a + ordered_hero_ids_b

    hero_rows = await _load_heroes_with_relationships(ordered_hero_ids)
    heroes_by_id = {hero.id: hero for hero in hero_rows}

    ordered_heroes = [heroes_by_id[hid] for hid in ordered_hero_ids]
    await validate_heroes_for_room_roster(self.session, ordered_heroes)

    trust_map = await load_trust_map_for_hero_ids(self.session, ordered_hero_ids)
    build_warnings: list[str] = []
    participants: list[CombatantSnapshot] = []

    for team_id, hero_ids in (("a", ordered_hero_ids_a), ("b", ordered_hero_ids_b)):
        for slot_index, hero_id in enumerate(hero_ids):
            hero = heroes_by_id[hero_id]
            stats = hero.stats
            order = orders_by_hero_id.get(hero_id)

            equipment_bonus = equipment_stat_totals(hero.equipment_items or [])
            perk_bonus = _collect_perk_bonus(hero.perks or [], build_warnings)
            merged_stat_bonus = _merge_bonus_maps(equipment_bonus, perk_bonus)

            derived = compute_derived_for_hero(hero, merged_stat_bonus)
            compiled_skills = compile_hero_skills(
                hero=hero,
                build_warnings=build_warnings,
            )

            spawn = _spawn_for_mode_and_slot(
                mode=room.mode,
                team_id=team_id,
                slot_index=slot_index,
            )

            participant = CombatantSnapshot(
                combatant_id=_combatant_id(team_id, slot_index, hero.id),
                hero_id=hero.id,
                user_id=hero.owner_id,
                team_id=team_id,
                slot_index=slot_index,
                display_name=hero.name,
                primary_role=str(hero.primary_role.value if hero.primary_role else ""),
                secondary_role=str(hero.secondary_role.value if hero.secondary_role else "") or None,
                health_base=int(stats.health),
                stamina_base=int(stats.stamina),
                defense_base=int(stats.defense),
                vision_base=int(stats.vision),
                speed_base=int(stats.speed),
                agility_base=int(stats.agility),
                luck_base=int(stats.luck),
                willpower_base=int(stats.willpower),
                equipment_bonus=equipment_bonus,
                perk_bonus=perk_bonus,
                max_hp=int(derived.max_hp),
                accuracy=int(derived.accuracy),
                evasion=int(derived.evasion),
                critical_chance_pct=float(derived.critical_chance),
                critical_resistance_pct=float(derived.critical_resistance),
                armor_efficiency=float(derived.armor_efficiency),
                trauma_resistance_pct=float(derived.trauma_resistance),
                recovery_speed=float(derived.recovery_speed),
                attack_power=_compute_attack_power(stats, merged_stat_bonus),
                move_speed_cm_per_tick=_compute_move_speed(stats, merged_stat_bonus),
                basic_attack_range_cm=_default_basic_range_for_role(hero.primary_role),
                basic_attack_interval_ticks=_default_attack_interval_for_role(hero.primary_role),
                preferred_range_cm=_default_preferred_range_for_role(hero.primary_role),
                occupancy_radius_cm=60,
                spawn_x_cm=spawn.x_cm,
                spawn_z_cm=spawn.z_cm,
                spawn_facing_deg=spawn.facing_deg,
                order_stance=order.stance.value if order else "attack",
                order_primary_action=order.primary_action if order else "basic_attack",
                order_primary_target=order.primary_target if order else None,
                order_fallback_rule=order.fallback_rule if order else None,
                order_reactive_trigger=order.reactive_trigger if order else None,
                team_directive=team_directives[team_id],
                trust_by_ally_id=_trust_map_for_participant(hero.id, trust_map, hero_ids),
                tag_codes=[t.tag_code for t in (hero.tags or [])],
                passive_modifiers=_compile_passives(equipment_bonus, perk_bonus),
                skills=compiled_skills,
            )
            participants.append(participant)

    initial_state = InitialBattleState(
        schema_version=1,
        battle_uuid=str(uuid4()),
        room_id=room.id,
        mode=room.mode.value,
        arena_id=_arena_id_for_mode(room.mode),
        tick_rate=10,
        sim_version="combat_v2_phase1",
        event_schema_version=1,
        replay_schema_version=1,
        snapshot_checksum="",
        seed_fingerprint="",
        team_a_user_ids=[int(x) for x in (room.team_a_ids or [])],
        team_b_user_ids=[int(x) for x in (room.team_b_ids or [])],
        team_directives=team_directives,
        participants=participants,
        build_warnings=build_warnings,
    )

    checksum = _snapshot_checksum(initial_state)
    seed_fingerprint = _seed_fingerprint(room.id, checksum, initial_state.sim_version)
    return initial_state.model_copy(
        update={
            "snapshot_checksum": checksum,
            "seed_fingerprint": seed_fingerprint,
        }
    )
```

## 5. Runtime Model Definitions

### Model split
- Use **Pydantic v2 `BaseModel` with `frozen=True`** for immutable serializable artifacts:
  - `CombatantSnapshot`
  - `CompiledSkill`
  - `CompiledEffect`
  - `BattleEvent`
  - `ReplayManifest`
  - `BattleSummary`
  - `InitialBattleState`
  - `ReplayCheckpoint`
- Use **`@dataclass(slots=True)`** for hot mutable runtime state:
  - `CombatantRuntime`
  - `ActiveEffectRuntime`
  - `ActionIntent`

### CombatantSnapshot
Suggested location:
- `Server/app/services/combat_v2/runtime_models.py`

| Field | Type | Why it exists |
| --- | --- | --- |
| `combatant_id` | `str` | Stable battle-scoped identifier for deterministic ordering and event references. |
| `hero_id` | `int` | Links back to canonical hero identity. |
| `user_id` | `int` | Needed for team/user projections and rewards later. |
| `team_id` | `Literal["a", "b"]` | Authoritative team assignment. |
| `slot_index` | `int` | Stable roster/spawn ordering. |
| `display_name` | `str` | Client replay/UI label without another hero lookup. |
| `primary_role` | `str` | Runtime behavior seed. |
| `secondary_role` | `str \| None` | Future targeting/AI specialization. |
| `health_base` | `int` | Canonical source stat. |
| `stamina_base` | `int` | Canonical source stat. |
| `defense_base` | `int` | Canonical source stat. |
| `vision_base` | `int` | Canonical source stat. |
| `speed_base` | `int` | Canonical source stat. |
| `agility_base` | `int` | Canonical source stat. |
| `luck_base` | `int` | Canonical source stat. |
| `willpower_base` | `int` | Canonical source stat. |
| `equipment_bonus` | `dict[str, int]` | Canonical additive equipment layer for replay/debugging. |
| `perk_bonus` | `dict[str, float]` | Canonical additive perk layer for replay/debugging. |
| `max_hp` | `int` | Runtime starting/max HP. |
| `accuracy` | `int` | Future hit calculation input. |
| `evasion` | `int` | Future dodge calculation input. |
| `critical_chance_pct` | `float` | Future crit calculation input. |
| `critical_resistance_pct` | `float` | Future crit resistance input. |
| `armor_efficiency` | `float` | Future mitigation input. |
| `trauma_resistance_pct` | `float` | Future control/trauma resistance input. |
| `recovery_speed` | `float` | Future stamina/regen pacing input. |
| `attack_power` | `int` | Precomputed combat snapshot rating. |
| `move_speed_cm_per_tick` | `int` | Deterministic movement speed. |
| `basic_attack_range_cm` | `int` | Default basic-attack range. |
| `basic_attack_interval_ticks` | `int` | Default basic-attack cadence. |
| `preferred_range_cm` | `int` | AI and positioning target. |
| `occupancy_radius_cm` | `int` | Simplified collision/contact radius. |
| `spawn_x_cm` | `int` | Deterministic start position. |
| `spawn_z_cm` | `int` | Deterministic start position. |
| `spawn_facing_deg` | `int` | Deterministic start facing. |
| `order_stance` | `str` | Hero-specific planning state from `HeroOrder`. |
| `order_primary_action` | `str` | Hero-specific planning state from `HeroOrder`. |
| `order_primary_target` | `str \| None` | Hero-specific planning state from `HeroOrder`. |
| `order_fallback_rule` | `str \| None` | Hero-specific planning state from `HeroOrder`. |
| `order_reactive_trigger` | `str \| None` | Hero-specific planning state from `HeroOrder`. |
| `team_directive` | `dict[str, Any]` | Team-level planning bias normalized via `normalize_ally_directive()`. |
| `trust_by_ally_id` | `dict[str, int]` | Pre-resolved trust values keyed by ally combatant id. |
| `tag_codes` | `list[str]` | Future temperament/behavior hints. |
| `passive_modifiers` | `dict[str, float]` | Final passive modifier map after equipment/perks. |
| `skills` | `list[CompiledSkill]` | Compiled runtime skill list in deterministic slot order. |

### CombatantRuntime
Suggested location:
- `Server/app/services/combat_v2/runtime_models.py`

| Field | Type | Why it exists |
| --- | --- | --- |
| `snapshot` | `CombatantSnapshot` | Gives runtime code access to immutable battle-start data. |
| `hp` | `int` | Mutable HP state. |
| `stamina` | `int` | Mutable stamina/resource state. |
| `position_x_cm` | `int` | Mutable authoritative position. |
| `position_z_cm` | `int` | Mutable authoritative position. |
| `facing_deg` | `int` | Runtime facing for events and replay. |
| `state` | `str` | High-level combat state like `ACTIVE`, `MOVING`, `CASTING`, `DEAD`. |
| `current_target_id` | `str \| None` | Current focus target. |
| `desired_x_cm` | `int \| None` | Move-intent destination. |
| `desired_z_cm` | `int \| None` | Move-intent destination. |
| `cooldowns_until_tick` | `dict[int, int]` | Skill instance id -> ready tick. |
| `global_cooldown_until_tick` | `int` | Shared GCD control. |
| `current_cast_skill_id` | `int \| None` | Skill currently being cast. |
| `cast_started_tick` | `int \| None` | Cast start timing. |
| `cast_commit_tick` | `int \| None` | Cast commit timing. |
| `cast_end_tick` | `int \| None` | Cast end timing. |
| `cast_target_ids` | `list[str]` | Bound target set for current cast. |
| `active_effects` | `list[ActiveEffectRuntime]` | Runtime effect instances. |
| `control_state` | `str` | Current hard/soft control marker. |
| `control_ends_at_tick` | `int \| None` | Control expiry timing. |
| `last_attacker_id` | `str \| None` | Future threat/retaliation logic. |
| `last_target_id` | `str \| None` | Future target stability and event tracing. |
| `next_decision_tick` | `int` | AI/thinking cadence. |
| `next_basic_attack_tick` | `int` | Basic attack cadence. |
| `damage_dealt` | `int` | Summary projection input. |
| `damage_taken` | `int` | Summary projection input. |
| `healing_done` | `int` | Summary projection input. |
| `kills` | `int` | Summary projection input. |
| `deaths` | `int` | Summary projection input. |

### CompiledSkill
Suggested location:
- `Server/app/services/combat_v2/runtime_models.py`

| Field | Type | Why it exists |
| --- | --- | --- |
| `skill_instance_id` | `int` | Stable runtime key from `HeroSkill.id`. |
| `catalog_skill_id` | `int` | Stable catalog reference. |
| `skill_code` | `str` | Logic and replay lookup key. |
| `name` | `str` | Client/UI-friendly label. |
| `family` | `str` | Runtime branch selection: damage/heal/buff/control/etc. |
| `slot_index` | `int` | Stable deterministic ordering. |
| `source_type` | `str` | Tracks generation/origin semantics. |
| `target_type` | `str` | Single/self/ally/enemy/future AoE logic. |
| `target_team` | `str` | Ally/enemy/any filtering. |
| `cast_type` | `str` | Instant/cast/channel semantics. |
| `cast_time_ticks` | `int` | Deterministic cast timing. |
| `cooldown_ticks` | `int` | Deterministic cooldown timing. |
| `stamina_cost` | `int` | Deterministic resource cost. |
| `range_cm` | `int` | Runtime range check. |
| `radius_cm` | `int` | Future AoE support; persisted now for forward compatibility. |
| `requires_vision` | `bool` | Future line-of-sight/vision gate. |
| `interruptible` | `bool` | Future interrupt resolution. |
| `redirectable` | `bool` | Future redirect resolution. |
| `control_tier` | `int \| None` | Future control-resist calculations. |
| `base_power` | `int` | Future damage/heal magnitude seed. |
| `effects` | `list[CompiledEffect]` | Resolved effect list in deterministic order. |
| `metadata` | `dict[str, Any]` | Preserves catalog/runtime extras without hardcoding every future field. |

### CompiledEffect
Suggested location:
- `Server/app/services/combat_v2/runtime_models.py`

| Field | Type | Why it exists |
| --- | --- | --- |
| `effect_row_id` | `int \| None` | Tracks original `HeroSkillEffect` row for debugging and event provenance. |
| `effect_type` | `str` | Runtime effect behavior key. |
| `effect_target` | `str` | Self/primary-target/ally-target semantics. |
| `magnitude` | `float` | Numeric payload for resolution later. |
| `duration_ticks` | `int` | Deterministic duration. |
| `tick_interval_ticks` | `int \| None` | Periodic effect cadence. |
| `max_stacks` | `int` | Future stacking control. |
| `stack_policy` | `str` | Refresh/stack/replace logic. |
| `payload` | `dict[str, Any]` | Future-safe structured extras such as stat keys or subtypes. |

### ActiveEffectRuntime
Suggested location:
- `Server/app/services/combat_v2/runtime_models.py`

| Field | Type | Why it exists |
| --- | --- | --- |
| `effect_instance_id` | `str` | Unique runtime effect id for checkpoints/events. |
| `source_combatant_id` | `str` | Provenance of the active effect. |
| `target_combatant_id` | `str` | Effect owner/recipient. |
| `source_skill_instance_id` | `int \| None` | Links the effect to the source skill. |
| `effect_type` | `str` | Runtime behavior key. |
| `effect_target` | `str` | Preserves original target semantics. |
| `magnitude` | `float` | Runtime effect strength. |
| `stack_count` | `int` | Stack-aware runtime behavior. |
| `applied_at_tick` | `int` | Start timing for replay and expiry logic. |
| `expires_at_tick` | `int` | Deterministic expiry. |
| `next_tick_at` | `int \| None` | Periodic effect tick scheduling. |
| `payload` | `dict[str, Any]` | Future-safe extra runtime effect data. |

### ActionIntent
Suggested location:
- `Server/app/services/combat_v2/runtime_models.py`

| Field | Type | Why it exists |
| --- | --- | --- |
| `combatant_id` | `str` | Actor issuing the intent. |
| `issued_at_tick` | `int` | Deterministic decision timestamp. |
| `intent_type` | `str` | Move/attack/cast/retreat/hold intent classification. |
| `target_ids` | `list[str]` | Bound targets for the action. |
| `skill_instance_id` | `int \| None` | Skill reference when the action is a skill cast. |
| `destination_x_cm` | `int \| None` | Movement destination X. |
| `destination_z_cm` | `int \| None` | Movement destination Z. |
| `priority_score` | `int` | Tie-break and debug output for future AI. |
| `reason_tags` | `list[str]` | Human/debug explanation of intent selection. |
| `metadata` | `dict[str, Any]` | Future-safe extra intent data. |

### BattleEvent
Suggested location:
- `Server/app/schemas/combat_v2_events.py`

| Field | Type | Why it exists |
| --- | --- | --- |
| `schema_version` | `int` | Event envelope version. |
| `battle_uuid` | `str` | Battle-scoped event ownership. |
| `seq` | `int` | Global append-only event order within the battle. |
| `tick` | `int` | Simulation tick of the event. |
| `time_ms` | `int` | Replay-friendly wall-clock representation derived from tick rate. |
| `phase` | `str` | Tactical phase marker like `engagement`, `fatigue`. |
| `event_type` | `CombatV2EventType` | Stable event discriminator. |
| `actor_combatant_id` | `str \| None` | Source actor, nullable for room/lifecycle events. |
| `target_ids` | `list[str]` | Primary and secondary targets. |
| `position_x_cm` | `int \| None` | Event anchor X for replay/camera. |
| `position_z_cm` | `int \| None` | Event anchor Z for replay/camera. |
| `facing_deg` | `int \| None` | Facing hint for replay. |
| `importance` | `int` | Presentation ranking; non-authoritative. |
| `cinematic_tags` | `list[str]` | Replay hint tags; non-authoritative. |
| `presentation_hints` | `dict[str, Any]` | Optional non-authoritative replay hints. |
| `payload` | `dict[str, Any]` | Event-type-specific data. |

### ReplayManifest
Suggested location:
- `Server/app/schemas/combat_v2_replay.py`

| Field | Type | Why it exists |
| --- | --- | --- |
| `schema_version` | `int` | Replay manifest version. |
| `battle_uuid` | `str` | Primary replay identifier. |
| `room_id` | `int \| None` | Link back to tactical room when applicable. |
| `mode` | `str` | Replay mode context. |
| `arena_id` | `str` | Client map selection. |
| `sim_version` | `str` | Simulator version fingerprint. |
| `event_schema_version` | `int` | Event schema compatibility marker. |
| `tick_rate` | `int` | Client timing reconstruction input. |
| `seed_fingerprint` | `str` | Deterministic replay identity marker. |
| `snapshot_checksum` | `str` | Exact initial-state integrity marker. |
| `initial_state` | `InitialBattleState` | Authoritative battle-start payload. |
| `summary` | `BattleSummary` | Lightweight replay/result summary. |
| `event_count` | `int` | Event-stream completeness marker. |
| `checkpoint_ticks` | `list[int]` | Available checkpoint positions. |
| `presentation_defaults` | `dict[str, Any]` | Non-authoritative replay defaults for camera/UI. |

### BattleSummary
Suggested location:
- `Server/app/schemas/combat_v2_replay.py`

| Field | Type | Why it exists |
| --- | --- | --- |
| `schema_version` | `int` | Summary schema version. |
| `battle_uuid` | `str` | Battle identity. |
| `status` | `str` | `prepared`, `completed`, or `cancelled` for Phase 1/Phase 2 continuity. |
| `winner_team` | `str \| None` | Final winning side when known. |
| `total_ticks` | `int` | Final runtime length; `0` in Phase 1 prepared state. |
| `total_events` | `int` | Count of persisted events. |
| `team_a_survivor_ids` | `list[str]` | Future projection-friendly survivor list. |
| `team_b_survivor_ids` | `list[str]` | Future projection-friendly survivor list. |
| `top_damage_combatant_id` | `str \| None` | Future summary projection. |
| `notes` | `list[str]` | Human/debug notes such as shadow-mode build warnings. |

### InitialBattleState
Suggested location:
- `Server/app/schemas/combat_v2_replay.py`

| Field | Type | Why it exists |
| --- | --- | --- |
| `schema_version` | `int` | Initial-state schema version. |
| `battle_uuid` | `str` | Stable battle identity. |
| `room_id` | `int \| None` | Link back to tactical room. |
| `mode` | `str` | Required for spawn rules and client replay context. |
| `arena_id` | `str` | Required for replay scene/map lookup. |
| `tick_rate` | `int` | Required for deterministic replay timing. |
| `sim_version` | `str` | Version pin for future runtime logic. |
| `event_schema_version` | `int` | Couples initial state to event compatibility. |
| `replay_schema_version` | `int` | Couples initial state to replay compatibility. |
| `snapshot_checksum` | `str` | Immutable initial-state integrity marker. |
| `seed_fingerprint` | `str` | Deterministic replay identity marker. |
| `team_a_user_ids` | `list[int]` | Team ownership for projections and later reward routing. |
| `team_b_user_ids` | `list[int]` | Team ownership for projections and later reward routing. |
| `team_directives` | `dict[str, dict[str, Any]]` | Frozen normalized directive state. |
| `participants` | `list[CombatantSnapshot]` | Complete immutable participant list. |
| `build_warnings` | `list[str]` | Shadow-mode compatibility diagnostics in Phase 1. |

### ReplayCheckpoint
Suggested location:
- `Server/app/schemas/combat_v2_replay.py`

| Field | Type | Why it exists |
| --- | --- | --- |
| `schema_version` | `int` | Checkpoint schema version. |
| `battle_uuid` | `str` | Battle identity. |
| `tick` | `int` | Checkpoint tick. |
| `seq_after` | `int` | Last included event sequence at checkpoint creation time. |
| `combatant_states` | `list[dict[str, Any]]` | Minimal runtime state per combatant for deterministic resume/replay seek. |
| `arena_state` | `dict[str, Any]` | Arena/global runtime state needed for future resume support. |
| `metadata` | `dict[str, Any]` | Future-safe extra checkpoint metadata. |

`combatant_states` should eventually store, per combatant:
- `combatant_id`
- `hp`
- `stamina`
- `position_x_cm`
- `position_z_cm`
- `facing_deg`
- `state`
- `current_target_id`
- `current_cast_skill_id`
- `cast_commit_tick`
- `control_state`
- `control_ends_at_tick`
- `cooldowns_until_tick`
- `active_effect_ids`

## 6. Event Schema Design

### Event envelope
The event envelope should be strict and global across all Combat V2 battles:

```json
{
  "schema_version": 1,
  "battle_uuid": "uuid",
  "seq": 142,
  "tick": 28,
  "time_ms": 2800,
  "phase": "engagement",
  "event_type": "DAMAGE",
  "actor_combatant_id": "a-0-hero-12",
  "target_ids": ["b-0-hero-41"],
  "position_x_cm": 140,
  "position_z_cm": -820,
  "facing_deg": 270,
  "importance": 70,
  "cinematic_tags": ["crit", "focus_target"],
  "presentation_hints": {
    "focus_ids": ["a-0-hero-12", "b-0-hero-41"]
  },
  "payload": {
    "skill_instance_id": 551,
    "amount": 128,
    "is_crit": true,
    "remaining_hp": 412
  }
}
```

### Common required fields
- `schema_version`
- `battle_uuid`
- `seq`
- `tick`
- `time_ms`
- `phase`
- `event_type`
- `target_ids`
- `importance`
- `payload`

Conditionally nullable but still present in the model:
- `actor_combatant_id`
- `position_x_cm`
- `position_z_cm`
- `facing_deg`
- `presentation_hints`

### Event type enum proposal
Suggested enum name:
- `CombatV2EventType`

Suggested values:
- `BATTLE_PREPARED`
- `BATTLE_STARTED`
- `PHASE_CHANGED`
- `SPAWN`
- `TARGET_LOCKED`
- `TARGET_LOST`
- `MOVE`
- `STOP`
- `BASIC_ATTACK_START`
- `ATTACK`
- `MISS`
- `DODGE`
- `SKILL_CAST_START`
- `SKILL_CAST_COMMIT`
- `SKILL_CAST_END`
- `SKILL_INTERRUPTED`
- `SKILL_FAILED`
- `DAMAGE`
- `HEAL`
- `STAMINA_SPENT`
- `STAMINA_RESTORED`
- `COOLDOWN_STARTED`
- `COOLDOWN_READY`
- `BUFF_APPLIED`
- `BUFF_REFRESHED`
- `BUFF_EXPIRED`
- `DEBUFF_APPLIED`
- `DEBUFF_REFRESHED`
- `DEBUFF_EXPIRED`
- `CONTROL_APPLIED`
- `CONTROL_REFRESHED`
- `CONTROL_EXPIRED`
- `DEATH`
- `KILL`
- `CHECKPOINT_WRITTEN`
- `BATTLE_ENDED`

### Payload schema examples
`MOVE`
```json
{
  "from_x_cm": 0,
  "from_z_cm": -1800,
  "to_x_cm": 0,
  "to_z_cm": -1460,
  "move_mode": "advance"
}
```

`SKILL_CAST_START`
```json
{
  "skill_instance_id": 88,
  "skill_code": "chain_bind",
  "cast_time_ticks": 6
}
```

`DAMAGE`
```json
{
  "skill_instance_id": 88,
  "amount": 94,
  "damage_school": "physical",
  "is_crit": false,
  "remaining_hp": 221
}
```

`BUFF_APPLIED`
```json
{
  "effect_type": "attack_up",
  "effect_instance_id": "fx-123",
  "duration_ticks": 20,
  "stack_count": 1
}
```

`DEATH`
```json
{
  "killer_combatant_id": "a-0-hero-12",
  "remaining_team_alive": 2
}
```

### Ordering guarantees
Ordering must be deterministic:
- `seq` is unique per battle and strictly increasing
- events are never rewritten or re-sequenced after persistence
- within the same tick, ordering is by:
  1. lifecycle events (`BATTLE_STARTED`, `PHASE_CHANGED`)
  2. targeting events (`TARGET_LOCKED`, `TARGET_LOST`)
  3. cast-start events
  4. movement events
  5. attack / cast-commit events
  6. resolution events (`MISS`, `DODGE`, `DAMAGE`, `HEAL`)
  7. effect apply/refresh/expire events
  8. terminal events (`DEATH`, `KILL`, `BATTLE_ENDED`)
- ties inside the same stage use deterministic `combatant_id` ascending order

### Versioning strategy
Keep three separate version markers:
- `sim_version`
- `event_schema_version`
- `replay_schema_version`

Phase 1 recommended constants:
- `sim_version = "combat_v2_phase1"`
- `event_schema_version = 1`
- `replay_schema_version = 1`

Compatibility rule:
- a replay consumer must reject a manifest if it cannot handle either the replay schema version or the event schema version

## 7. Persistence Layer Design

### New SQLAlchemy model file
Create:
- `Server/app/database/models/combat_v2.py`

### Table/model proposals

#### `combat_v2_battles` / `CombatV2Battle`
Purpose:
- one authoritative row per prepared or completed Combat V2 battle

Suggested relational columns:
- `id: BigInteger PK`
- `battle_uuid: String(36), unique, indexed`
- `room_id: Integer, nullable, indexed`
- `mode: String(32), indexed`
- `arena_id: String(64)`
- `status: String(16), indexed`
- `sim_version: String(32)`
- `event_schema_version: Integer`
- `replay_schema_version: Integer`
- `tick_rate: Integer`
- `seed_fingerprint: String(64)`
- `snapshot_checksum: String(64), indexed`
- `winner_team: String(8), nullable`
- `total_ticks: Integer, default 0`
- `total_events: Integer, default 0`
- `created_at: DateTime`
- `started_at: DateTime, nullable`
- `finished_at: DateTime, nullable`

Suggested JSON/JSONB columns:
- `summary_json: JSONB`

Relationships:
- one-to-many `participants`
- one-to-many `events`
- one-to-many `checkpoints`
- one-to-one `manifest`

#### `combat_v2_battle_participants` / `CombatV2BattleParticipant`
Purpose:
- battle-scoped participant identity plus denormalized immutable snapshot storage

Suggested relational columns:
- `id: BigInteger PK`
- `battle_id: BigInteger FK -> combat_v2_battles.id, indexed`
- `combatant_id: String(64)`
- `hero_id: Integer, indexed`
- `user_id: Integer, indexed`
- `team_id: String(1), indexed`
- `slot_index: Integer`
- `display_name: String(120)`
- `primary_role: String(32)`
- `secondary_role: String(32), nullable`
- `spawn_x_cm: Integer`
- `spawn_z_cm: Integer`
- `spawn_facing_deg: Integer`
- `created_at: DateTime`

Suggested JSON/JSONB columns:
- `snapshot_json: JSONB`

Indexes / constraints:
- unique `(battle_id, combatant_id)`
- index `(battle_id, team_id, slot_index)`
- index `(battle_id, hero_id)`

#### `combat_v2_battle_events` / `CombatV2BattleEvent`
Purpose:
- append-only authoritative event stream

Suggested relational columns:
- `id: BigInteger PK`
- `battle_id: BigInteger FK -> combat_v2_battles.id, indexed`
- `seq: BigInteger`
- `tick: Integer, indexed`
- `time_ms: Integer`
- `phase: String(24)`
- `event_type: String(40), indexed`
- `actor_combatant_id: String(64), nullable, indexed`
- `primary_target_combatant_id: String(64), nullable, indexed`
- `position_x_cm: Integer, nullable`
- `position_z_cm: Integer, nullable`
- `facing_deg: Integer, nullable`
- `importance: Integer, default 0`
- `created_at: DateTime`

Suggested JSON/JSONB columns:
- `target_ids_json: JSONB`
- `cinematic_tags_json: JSONB`
- `presentation_hints_json: JSONB`
- `payload_json: JSONB`

Indexes / constraints:
- unique `(battle_id, seq)`
- index `(battle_id, tick, seq)`
- index `(battle_id, event_type, tick)`

#### `combat_v2_battle_checkpoints` / `CombatV2BattleCheckpoint`
Purpose:
- deterministic resume / replay seek checkpoints

Suggested relational columns:
- `id: BigInteger PK`
- `battle_id: BigInteger FK -> combat_v2_battles.id, indexed`
- `tick: Integer`
- `seq_after: BigInteger`
- `created_at: DateTime`

Suggested JSON/JSONB columns:
- `combatant_states_json: JSONB`
- `arena_state_json: JSONB`
- `metadata_json: JSONB`

Indexes / constraints:
- unique `(battle_id, tick)`
- index `(battle_id, seq_after)`

#### `combat_v2_replay_manifests` / `CombatV2ReplayManifest`
Purpose:
- battle-scoped replay manifest and initial-state payload for later API delivery

Suggested relational columns:
- `id: BigInteger PK`
- `battle_id: BigInteger FK -> combat_v2_battles.id, unique`
- `battle_uuid: String(36), indexed`
- `room_id: Integer, nullable, indexed`
- `schema_version: Integer`
- `created_at: DateTime`
- `updated_at: DateTime`

Suggested JSON/JSONB columns:
- `initial_state_json: JSONB`
- `manifest_json: JSONB`
- `presentation_defaults_json: JSONB`

### Relationships
- `CombatV2Battle` 1 -> N `CombatV2BattleParticipant`
- `CombatV2Battle` 1 -> N `CombatV2BattleEvent`
- `CombatV2Battle` 1 -> N `CombatV2BattleCheckpoint`
- `CombatV2Battle` 1 -> 1 `CombatV2ReplayManifest`

### What should be relational columns
Use relational columns for:
- identifiers and foreign keys
- battle status/version fields
- room linkage
- mode/arena/tick rate
- winner team
- participant identity
- participant team/slot
- event `seq`, `tick`, `event_type`, actor/primary target ids
- checkpoint tick

### What should be JSON/JSONB payload
Use JSONB for:
- participant snapshot payload
- event `target_ids`
- event `payload`
- event `presentation_hints`
- event `cinematic_tags`
- checkpoint runtime state
- initial battle state
- replay manifest
- summary projection JSON

### Authoritative vs projection vs presentation storage
- **Authoritative Combat V2 data**
  - `combat_v2_battles`
  - `combat_v2_battle_participants.snapshot_json`
  - `combat_v2_battle_events`
  - `combat_v2_battle_checkpoints`
  - `combat_v2_replay_manifests.initial_state_json`
- **Projection data**
  - existing `battle_results`
  - existing `tactical_recap`
  - existing reward JSON
- **Presentation-only replay hints**
  - `cinematic_tags_json`
  - `presentation_hints_json`
  - `presentation_defaults_json`

Presentation JSON must never be required to recompute authoritative battle state.

## 8. battle_room.py Integration Boundary

### Service name
Create:
- `Server/app/services/combat_v2/room_bridge.py`

Primary class:
- `CombatV2RoomBridge`

### Method signature
Phase 1 method:

```python
class CombatV2RoomBridge:
    def __init__(self, session: AsyncSession): ...

    async def prepare_room_battle(
        self,
        room_id: int,
        *,
        arena_id: str = "arena_skirmish_v2",
        tick_rate: int = 10,
    ) -> ReplayManifest:
        ...
```

### Input contract
`prepare_room_battle()` assumes:
- `room_id` exists
- room roster is complete
- directives and hero orders have already been persisted
- the room is about to enter, or has just entered, simulation
- the caller wants Combat V2 to **prepare and persist authoritative initial state**, not run the new simulator loop yet

### Output contract
The method returns one `ReplayManifest` whose `summary.status` is `prepared`.

The returned object must contain:
- `battle_uuid`
- `initial_state`
- `summary`
- `event_count = 0`
- `checkpoint_ticks = []`

The method must also persist:
- one `CombatV2Battle` row
- one `CombatV2ReplayManifest` row
- N `CombatV2BattleParticipant` rows

### Exact call site in `battle_room.py`
Phase 1 integration point:
- call from `Server/app/routers/battle_room.py::_simulate_and_persist(room_id)`
- place the call **after** room status is switched to `simulating` and **before** the current `TacticalBattleSimulationEngine` executes

Planned pattern:
```python
try:
    manifest = await CombatV2RoomBridge(db).prepare_room_battle(room_id)
    logger.info("combat_v2.prepared room_id=%s battle_uuid=%s", room_id, manifest.battle_uuid)
except Exception:
    logger.exception("combat_v2.prepare_failed room_id=%s", room_id)
    # Phase 1 shadow-mode rule: do not block the current tactical simulator
```

### What `battle_room.py` still owns
For Phase 1 and until Phase 2 flips authority:
- room lifecycle transitions
- ready checks and auto-start behavior
- betting lock / settle
- current `TacticalBattleSimulationEngine` execution
- reward distribution
- trust application
- `BattleResult` writes
- `tactical_recap` generation
- tactical room WebSocket broadcasts
- `GET /battle/room/{id}/result` contract

### What Combat V2 owns
In Phase 1:
- canonical room snapshot building
- battle UUID creation
- version markers
- snapshot checksum
- seed fingerprint
- persistence of immutable battle-start state
- persistence service contracts for future events/checkpoints/manifests

In later phases:
- the authoritative simulator loop
- authoritative event emission
- authoritative checkpoint writing
- authoritative replay manifest completion

## 9. Risks and Compatibility Notes

### Migration risks
- New tables must be additive and not alter existing `battle_results` flow.
- `Server/app/database/models/__init__.py` must import the new model module or SQLAlchemy metadata will not see it.
- PostgreSQL JSONB is the correct storage target for events/manifests, but test environments may still use generic `JSON`; the implementation must account for that cleanly.

### Temporary coexistence with `tactical_battle_simulation.py`
- Phase 1 must coexist with `Server/app/services/tactical_battle_simulation.py`.
- Combat V2 runs in **prepare/shadow mode only**.
- The current room simulator remains the only battle outcome authority until Phase 2.
- This avoids breaking `BattleResult`, `tactical_recap`, rewards, and current client expectations too early.

### Avoid breaking current result endpoints too early
- Do not change `Server/app/routers/battle_room.py::get_result()` in Phase 1.
- Do not repoint `BattleResult.battle_log` to Combat V2 events yet.
- Do not expose replay-manifest APIs yet.
- Do not modify Godot client contracts in Phase 1.

### Rollout recommendation
- Guard the `CombatV2RoomBridge.prepare_room_battle()` call behind a feature flag or, at minimum, a best-effort try/except boundary.
- Phase 1 should be safe to deploy even if Combat V2 preparation fails; current tactical room simulation should still complete.

## 10. Implementation Order
1. Create `Server/app/services/combat_v2/__init__.py`.
2. Implement `Server/app/services/combat_v2/runtime_models.py`.
3. Implement `Server/app/schemas/combat_v2_events.py`.
4. Implement `Server/app/schemas/combat_v2_replay.py`.
5. Implement `Server/app/database/models/combat_v2.py`.
6. Update `Server/app/database/models/__init__.py` to register Combat V2 tables.
7. Implement `Server/app/services/combat_v2/skill_compiler.py`.
8. Implement `Server/app/services/combat_v2/snapshot_builder.py`.
9. Add tests for snapshot stability and schema serialization.
10. Implement `Server/app/services/combat_v2/persistence_service.py`.
11. Add persistence tests for battle/participant/manifest writes.
12. Implement `Server/app/services/combat_v2/room_bridge.py`.
13. Add room-bridge tests.
14. Wire the Phase 1 shadow/preparation call into `Server/app/routers/battle_room.py::_simulate_and_persist`.
15. Verify that existing tactical room result flow still behaves identically when Combat V2 preparation succeeds or fails.

## 11. Codex Implementation Checklist
- [ ] Create `Server/app/services/combat_v2/__init__.py`.
- [ ] Create `Server/app/services/combat_v2/runtime_models.py`.
- [ ] Define immutable `CombatantSnapshot`.
- [ ] Define immutable `CompiledSkill`.
- [ ] Define immutable `CompiledEffect`.
- [ ] Define mutable `CombatantRuntime`.
- [ ] Define mutable `ActiveEffectRuntime`.
- [ ] Define mutable `ActionIntent`.
- [ ] Create `Server/app/schemas/combat_v2_events.py`.
- [ ] Define `CombatV2EventType`.
- [ ] Define `BattleEvent`.
- [ ] Define event schema version constant.
- [ ] Create `Server/app/schemas/combat_v2_replay.py`.
- [ ] Define `InitialBattleState`.
- [ ] Define `BattleSummary`.
- [ ] Define `ReplayCheckpoint`.
- [ ] Define `ReplayManifest`.
- [ ] Define replay schema version constant.
- [ ] Create `Server/app/database/models/combat_v2.py`.
- [ ] Define `CombatV2Battle`.
- [ ] Define `CombatV2BattleParticipant`.
- [ ] Define `CombatV2BattleEvent`.
- [ ] Define `CombatV2BattleCheckpoint`.
- [ ] Define `CombatV2ReplayManifest`.
- [ ] Update `Server/app/database/models/__init__.py`.
- [ ] Create `Server/app/services/combat_v2/skill_compiler.py`.
- [ ] Implement skill compilation from `HeroSkill + SkillsCatalog + HeroSkillEffect`.
- [ ] Create `Server/app/services/combat_v2/snapshot_builder.py`.
- [ ] Implement canonical eager-loading query for room heroes and relationships.
- [ ] Implement equipment merge using `equipment_stat_totals`.
- [ ] Implement perk merge from `HeroPerk` + `Perk`.
- [ ] Implement directive normalization using `normalize_ally_directive`.
- [ ] Implement trust loading using `load_trust_map_for_hero_ids`.
- [ ] Implement deterministic spawn assignment.
- [ ] Implement snapshot checksum and seed fingerprint generation.
- [ ] Add `Server/tests/test_combat_v2_snapshot_builder.py`.
- [ ] Add `Server/tests/test_combat_v2_event_schema.py`.
- [ ] Create `Server/app/services/combat_v2/persistence_service.py`.
- [ ] Implement create-battle / create-participants / create-manifest writes.
- [ ] Add `Server/tests/test_combat_v2_persistence_service.py`.
- [ ] Create `Server/app/services/combat_v2/room_bridge.py`.
- [ ] Implement `prepare_room_battle(room_id, arena_id="arena_skirmish_v2", tick_rate=10)`.
- [ ] Add `Server/tests/test_combat_v2_room_bridge.py`.
- [ ] Add additive shadow-mode call in `Server/app/routers/battle_room.py::_simulate_and_persist`.
- [ ] Confirm no client contract changes are introduced.
- [ ] Confirm `BattleResult` and `get_result()` output remain unchanged.

# FINAL RECOMMENDATION
1. What exact file should be implemented first?
   - `Server/app/services/combat_v2/runtime_models.py`

2. What exact dependency graph should Phase 1 follow?
   - `Server/app/services/combat_v2/runtime_models.py`
   - `Server/app/schemas/combat_v2_events.py`
   - `Server/app/schemas/combat_v2_replay.py`
   - `Server/app/database/models/combat_v2.py`
   - `Server/app/services/combat_v2/skill_compiler.py`
   - `Server/app/services/combat_v2/snapshot_builder.py`
   - `Server/app/services/combat_v2/persistence_service.py`
   - `Server/app/services/combat_v2/room_bridge.py`
   - additive call site in `Server/app/routers/battle_room.py`

3. What can be safely stubbed for now?
   - actual simulator loop
   - event emission logic beyond schema/model definitions
   - checkpoint writing beyond empty structure support
   - completed-battle summary metrics
   - replay HTTP endpoints
   - any Godot-facing replay controller code

4. What should absolutely not be postponed because later work depends on it?
   - the immutable `CombatantSnapshot` model
   - the canonical `CombatSnapshotBuilder`
   - the checksum and seed fingerprint rules
   - the event envelope/versioning scheme
   - the Combat V2 persistence model keys and relationships
