# BATTLE SIMULATION AUDIT REPORT

## 1. Executive Summary
- Current state: this repository has a **partial combat foundation**, not a blank slate and not a unified battle platform.
- What already exists:
  - A rich hero domain on the backend with persistent stats, role metadata, skill catalog rows, per-hero skill instances, normalized skill effect rows, perk links, body-part state, tactical history, and operational-state validation.
  - Multiple server-side combat implementations: `Server/app/services/combat.py`, `Server/app/services/actions.py`, `Server/app/services/tactical_battle_simulation.py`, `Server/app/services/battle_sim.py`, `Server/app/services/live_battle/*`, and `Server/app/services/raid_boss/battle_service.py`.
  - A live tactical room flow already wired into FastAPI through `Server/app/routers/battle_room.py`, with planning, governance, trust, betting, result persistence, recap generation, and WebSocket room events.
  - A separate spatial/tick-based live battle runtime in `Server/app/services/live_battle/*` plus replay-oriented persistence models in `Server/app/database/models/live_battle.py`.
- What is missing:
  - A single authoritative combat subsystem that loads canonical combatant state from the hero/equipment/skill domain and applies one consistent formula set.
  - A canonical skill execution model that preserves the richness of `SkillsCatalog`, `HeroSkill`, and `HeroSkillEffect` instead of collapsing them into coarse categories.
  - A durable, versioned, machine-readable event stream that can fully reconstruct battles for cinematic client playback.
  - A client-side replay consumer for tactical battle logs or live-battle snapshots.
- High-level conclusion:
  - The project is **closer to “partial combat foundation”**.
  - The strongest reusable assets are the hero domain, tactical room orchestration, and the `live_battle` spatial runtime/event model.
  - The biggest blocker is **fragmentation**: multiple combat stacks, conflicting formulas, parallel room systems, and drifting backend/client contracts.

## 2. Repository Map

### Backend

| Path | Why it matters for battle simulation |
| --- | --- |
| `Server/app/main.py` | Registers the active FastAPI routers; this is the source of truth for which combat systems are actually reachable at runtime. |
| `Server/app/routers/battle.py` | Owns legacy duel/team/raid endpoints, matchmaking queue endpoints, and deprecated legacy betting/prediction endpoints. |
| `Server/app/routers/battle_room.py` | Canonical tactical room API: room lifecycle, rostering, planning, directives, readiness, WebSocket events, simulation trigger, result fetch. |
| `Server/app/routers/battle_rooms.py` | Parallel older room/chat API backed by `BattleRoomLobby`; still registered, but separate from the tactical room flow. |
| `Server/app/routers/live_battle.py` | Separate real-time 5v5 battle API with REST control and per-tick snapshot WebSocket streaming. |
| `Server/app/routers/pvp.py` | Immediate PvP match endpoint backed by `PvpService` and `actions.py`. |
| `Server/app/routers/raid.py` | Older raid/PvE API backed by `RaidService`; non-spatial and separate from raid-boss v2. |
| `Server/app/routers/raid_boss.py` | Current raid-boss v2 API surface: spawns, rooms, locks, battle start, results, coalitions, rankings, loot previews. |
| `Server/app/routers/pve.py` | Explicitly marked dead code and not registered in `main.py`; useful only as an audit clue. |
| `Server/app/routers/betting.py` | Canonical betting API used by tactical rooms through `match_type="tactical_room"`. |
| `Server/app/routers/hero.py` | Exposes the hero read model consumed by clients and derived tactical metadata. |
| `Server/app/routers/equipment.py` | Exposes equipment state changes that affect combat stats and loadout locking. |
| `Server/app/routers/events.py` | Generic event scheduler API; relevant because it is an existing event subsystem, but not a combat replay system. |
| `Server/app/services/hero.py` | Core hero read/delete/restore/heal/generation service and `build_hero_read_payload()` read model assembly. |
| `Server/app/services/hero_generation.py` | Generates base stats, coefficients, roles, tags, and per-hero skill rows; current source of skill scaling math. |
| `Server/app/services/hero_operational_state.py` | Canonical availability checks for queueing, tactical rooms, auctions, deletion, and loadout changes. |
| `Server/app/services/hero_healing_service.py` | Body-part healing flow; relevant because body-part injuries exist in the model but are not integrated into combat execution. |
| `Server/app/services/resurrection_service.py` | Handles dead-hero resurrection and shows how death state returns a hero to the roster. |
| `Server/app/services/equipment.py` | Applies or removes equipped items and enforces combat-related loadout locks. |
| `Server/app/services/battle_queue_matchmaking.py` | Converts queue entries into tactical rooms; important for active PvP room orchestration. |
| `Server/app/services/tactical_room_cleanup.py` | Releases heroes and clears planning state on terminal or stale rooms. |
| `Server/app/services/tactical_room_realtime.py` | In-process tactical room WebSocket registry and event broadcaster. |
| `Server/app/services/hero_pair_trust.py` | Loads and applies ally trust values after tactical battles. |
| `Server/app/services/tactical_market_profile_service.py` | Derives tactical reputation/market metrics from completed tactical battle history. |
| `Server/app/services/hero_tactical_biography_service.py` | Builds narrative history from tactical results and trust. |
| `Server/app/services/combat.py` | Legacy/simple combat engine for duel/team/raid endpoints. |
| `Server/app/services/actions.py` | Deterministic action-based combat used by PvP and old raid flows. |
| `Server/app/services/pvp.py` | Immediate PvP service that persists `PvPMatch` and `PvPBattleLog`. |
| `Server/app/services/raid.py` | Older PvE/raid service built on `actions.py`. |
| `Server/app/services/pve.py` | Legacy PvE service; paired with an unregistered router. |
| `Server/app/services/tactical_battle_simulation.py` | Active tactical room simulator currently invoked by `battle_room.py`. |
| `Server/app/services/battle_sim.py` | More advanced tactical simulator with directives, discipline, reactive triggers, and tactical markers, but not the active room path. |
| `Server/app/services/betting_service.py` | Canonical market creation, lock, settle, and odds logic for tactical rooms. |
| `Server/app/services/events.py` | Generic scheduled event service; relevant as an existing but non-combat event pipeline. |
| `Server/app/services/live_battle/runtime.py` | Defines the live spatial runtime entities, snapshots, events, and tick state. |
| `Server/app/services/live_battle/arena.py` | Spatial helpers: arena bounds, spawn placement, navigation, preferred range movement, obstacle avoidance. |
| `Server/app/services/live_battle/hero_ai.py` | Runtime AI for target selection, retreat, skill choice, and preferred-range movement. |
| `Server/app/services/live_battle/skill_resolver.py` | Live spatial skill/damage/control/effect resolver and event emitter. |
| `Server/app/services/live_battle/simulator.py` | 10-tick-per-second live battle loop with in-memory battle registry and snapshot broadcasting. |
| `Server/app/services/raid_boss/catalog.py` | Boss phase/ability/drop data catalog for raid-boss v2. |
| `Server/app/services/raid_boss/spawn_service.py` | Schedules and opens raid boss spawns, plus access ranking support. |
| `Server/app/services/raid_boss/room_service.py` | Raid room creation/join/lock/coalition service. |
| `Server/app/services/raid_boss/battle_service.py` | Tick-based raid boss battle execution and persistence. |
| `Server/app/services/raid_boss/reward_service.py` | Raid-boss reward roll and persistence service. |
| `Server/app/core/derived_stats.py` | Single current source for read-model derived hero stats. |
| `Server/app/core/item_stat_map.py` | Maps equipment bonus columns into hero stat names for derived stat computation. |
| `Server/app/core/events.py` | In-process pub/sub helper; useful contrast against a durable replay/event stream. |
| `Server/app/database/models/hero.py` | Core hero, stats, skills, effects, body-part, combat-stat, title, and history persistence models. |
| `Server/app/database/models/perk.py` | Perk and `HeroPerk` tables used by the tactical room loader despite older comments saying perks were removed. |
| `Server/app/database/models/battle.py` | Queue and legacy battle bet tables. |
| `Server/app/database/models/battle_room.py` | Active tactical room, planning orders, results, trust, chat, and room resource tables. |
| `Server/app/database/models/battle_room_lobby.py` | Older room lobby/chat tables used by the parallel `/battle/rooms` stack. |
| `Server/app/database/models/live_battle.py` | Best existing replay-oriented relational schema: sessions, event logs, per-hero results. |
| `Server/app/database/models/pve.py` | Old PvE mob, arena, and battle log models. |
| `Server/app/database/models/raid_v2.py` | Current raid-boss v2 persistence: templates, spawns, phases, rooms, contributions, logs, rewards, history. |
| `Server/app/database/models/raid_boss.py` | Old raid-boss persistence module; useful for migration history and boundary drift. |
| `Server/app/database/models/models.py` | Legacy item, equipment, PvP, leaderboard, and related persistence models. |
| `Server/app/database/models/game_systems.py` | Betting market tables and match-type comments that now drift from actual tactical room usage. |
| `Server/app/database/models/event.py` | Generic scheduled event definitions and instances; not a combat replay store. |
| `Server/app/schemas/hero.py` | Canonical hero DTOs including derived stats, skill details, and gameplay availability. |
| `Server/app/schemas/pvp.py` | PvP response DTOs; useful for detecting schema/model drift. |
| `Server/app/schemas/raid.py` | Raid/PvE DTOs; useful for detecting schema/model drift. |
| `Server/app/schemas/equipment.py` | Equipment contract used by clients and APIs. |
| `Server/app/schemas/events.py` | Generic event DTOs. |
| `Server/app/schemas/tactical_market_profile.py` | Tactical market profile DTO derived from battle history. |
| `Server/app/schemas/hero_tactical_biography.py` | Tactical biography DTO derived from battle history. |
| `Server/migrations/versions/0003_live_battle_tables.py` | Creates the live-battle session/event/result tables. |
| `Server/migrations/versions/0012_battle_room_roster_and_planning.py` | Adds tactical room rosters and planning timeout storage. |
| `Server/migrations/versions/0013_team_planning_chat_messages.py` | Adds tactical planning chat persistence. |
| `Server/migrations/versions/0015_battle_result_tactical_recap.py` | Adds tactical recap JSON to `battle_results`. |
| `Server/migrations/versions/0016_battle_room_governance.py` | Adds tactical captain/proposal/governance fields. |
| `Server/migrations/versions/0021_tactical_room_mode_canonical_values.py` | Normalizes tactical room mode values. |
| `Server/migrations/versions/0022_postgresql_tactical_stack_enums.py` | Canonicalizes tactical room enums in PostgreSQL. |
| `Server/migrations/versions/0023_hero_perks_link_table.py` | Reintroduces persistent hero-perk linkage. |
| `Server/tests/test_battle_api_integrity.py` | Covers queueing and still contains stale legacy betting assumptions. |
| `Server/tests/test_betting_legacy_endpoints_deprecated.py` | Confirms `/battle/bet` and `/battle/predict` are now deprecated with `410`. |
| `Server/tests/test_betting_tactical_room.py` | Confirms tactical room betting integration and participant restrictions. |
| `Server/tests/test_battle_sim_planning.py` | Confirms `BattleSimulator` deterministic and marker behavior. |
| `Server/tests/test_tactical_planning_ws_contract.py` | Guards tactical room WebSocket event envelope keys. |
| `Server/tests/test_tactical_planning_outcome.py` | Confirms viewer outcome mapping for tactical rooms. |
| `Server/tests/test_tactical_recap.py` | Confirms recap payload generation and marker-backed structured event preservation. |
| `Server/tests/test_tactical_recap_emotion.py` | Exercises recap emotional/highlight behavior from structured tactical markers. |
| `Server/tests/test_tactical_governance.py` | Confirms captain/proposal governance logic. |
| `Server/tests/test_tactical_market_profile.py` | Confirms battle-history-based market profile derivation. |
| `Server/tests/test_hero_v2.py` | Covers v2 hero schema/read-model behavior and some combat helper assumptions. |
| `Server/tests/test_hero_synergy.py` | Confirms trust math and its `BattleSimulator` hooks. |
| `Server/tests/test_hero_tactical_biography.py` | Confirms biography generation from tactical history. |
| `Server/tests/test_hero_operational_engagement.py` | Confirms hero eligibility enforcement for combat engagement. |
| `Server/tests/test_hero_operational_state_integrity.py` | Confirms queue/auction/tactical room state invariants. |
| `Server/tests/test_hero_lifecycle_predicates.py` | Confirms active/deleted roster predicates. |
| `Server/tests/test_hero_delete_lock_query.py` | Confirms deletion lock behavior. |
| `Server/tests/test_equipment_service.py` | Confirms equipment changes and combat-adjacent loadout behavior. |
| `Server/tests/test_item_operational_state_integrity.py` | Confirms queue/room locking around equipment item changes. |

### Shared / Domain

| Path | Why it matters for battle simulation |
| --- | --- |
| `Server/app/domain/hero_lifecycle.py` | Canonical roster predicates used by hero read/delete flows. |
| `Server/app/domain/hero_synergy.py` | Defines trust-tier math reused by the tactical simulator and trust persistence. |
| `Server/app/domain/tactical_planning.py` | Canonical planning payload builder, viewer-team logic, directive normalization, and event names. |
| `Server/app/domain/tactical_governance.py` | Captain selection, directive proposal rules, and ready-list invalidation. |
| `Server/app/domain/tactical_marker_categories.py` | Stable tactical marker category vocabulary used by recap and simulators. |
| `Server/app/domain/tactical_recap.py` | Converts tactical battle logs and markers into structured debrief payloads. |
| `Server/app/domain/tactical_market_profile.py` | Derives hero tactical reputation metrics from completed battle history. |
| `Server/app/domain/hero_tactical_biography.py` | Derives narrative hero history from battle rollups and recaps. |

### Client

| Path | Why it matters for battle simulation |
| --- | --- |
| `client/core/ApiRoutes.gd` | Defines the current client’s known tactical room and WebSocket route constants. |
| `client/autoload/NetworkManager.gd` | Generic HTTP client wrapper used by the battle UI. |
| `client/scenes/arena/ArenaScene.gd` | Only battle/arena GDScript found by repo search; reveals the client’s current tactical room expectations. |
| `client/scenes/arena/ArenaScene.tscn` | Existing arena scene asset; shows there is UI shell for matchmaking/result display but not replay playback. |

## 3. Hero Combat Readiness

### Actual hero data model
- The authoritative combat-relevant hero persistence is in `Server/app/database/models/hero.py`.
- `Hero` stores identity, role, owner, lifecycle, death state, coefficients, and some combat-adjacent counters.
- `HeroStats` stores the current primary stat block:
  - `health`
  - `stamina`
  - `defense`
  - `vision`
  - `speed`
  - `agility`
  - `luck`
  - `willpower`
- `SkillsCatalog` stores reusable skill definitions with:
  - `skill_family`
  - `target_type`
  - `target_team`
  - `cast_type`
  - `stamina_cost_base`
  - `cooldown_base`
  - `duration_base`
  - `power_base`
  - `radius_base`
  - `requires_vision`
  - `is_redirectable`
  - `is_interruptible`
  - `is_stealable`
  - `is_upgradable`
  - `has_kill_trigger`
  - `control_tier`
  - `metadata_json`
- `HeroSkill` stores hero-owned scaled skill instances.
- `HeroSkillEffect` stores normalized effect rows per hero skill.
- `HeroCombatStats` stores lifetime counters like `total_kills`, `boss_kills`, `arena_wins`, `battles`, `damage_dealt`, `damage_taken`, `last_battle_at`.
- `HeroBodyPart` and `HeroCondition` show the model already supports injury state, but current combat engines do not consume those values.

### Combat-relevant hero fields found

| Symbol | Fields relevant to battle | Notes |
| --- | --- | --- |
| `Hero` | `primary_role`, `secondary_role`, `current_hp`, `max_hp_override`, `condition`, `is_dead`, `dead_at`, `is_permadead`, `resurrection_count` | These are the main current combat availability and HP-state fields. |
| `HeroStats` | `health`, `stamina`, `defense`, `vision`, `speed`, `agility`, `luck`, `willpower` | This is the main stat block used by current combat loaders. |
| `SkillsCatalog` | targeting/casting/cooldown/duration/power/radius/control flags | Rich enough to describe battle-ready abilities, but not executed consistently across systems. |
| `HeroSkill` | per-hero `power_value`, `duration_value`, `cooldown_value`, `stamina_cost_value`, `radius_value`, `source_type`, `slot_index`, `is_signature` | These are current scaled runtime-friendly values. |
| `HeroSkillEffect` | `effect_type`, `effect_target`, `effect_value`, `effect_scaling_json` | This is the best existing normalized effect layer. |
| `HeroPerk` / `Perk` | `level`, `modifiers`, `payload_json` | Tactical room loader already applies these as passive modifiers. |
| `HeroBodyPart` | part HP/armor/status | Persisted, healed, and resurrected, but not used by combat engines. |
| `HeroCombatStats` | aggregate counters | Persisted, but I found no active battle flow updating these counters after hero generation. |

### Facts about current hero battle availability
- `Server/app/services/hero_operational_state.py::validate_hero_for_combat_engagement()` blocks heroes that are:
  - soft-deleted
  - on auction
  - dead
  - permanently dead
  - already in queue
  - already assigned to another tactical room
- `Server/app/services/equipment.py` calls `validate_hero_for_loadout_change()`, so equipped state is locked while queued or assigned to tactical battle.
- `Server/app/services/hero.py::restore_hero()` explicitly removes stale `BattleQueueEntry` rows.
- `Server/app/schemas/hero.py::HeroOut.available_for_gameplay` only returns `False` for deleted, auctioned, or dead heroes. `HeroOut.is_healing` is a placeholder that always returns `False`, so timed healing does not currently change gameplay availability in the read model.
- `Server/app/services/resurrection_service.py` revives heroes into `HeroCondition.SEVERELY_INJURED`, but combat eligibility checks in `hero_operational_state.py` do not currently block based on injury severity.

### Missing or ambiguous fields for a future cinematic simulator
- Absent as canonical hero-domain fields:
  - attack range as a first-class stat
  - movement speed separate from initiative/action frequency
  - attack speed / swing cadence
  - hitbox / collision radius
  - explicit mana/energy pool separate from `stamina`
  - line-of-sight modifiers
  - perception/initiative as persisted combat-start snapshot fields
  - resistance types beyond generic willpower/control heuristics
  - crowd-control immunity windows
  - projectile/travel-time metadata
  - formation or preferred spawn placement metadata
- Ambiguous:
  - `HeroBodyPart` clearly exists, but no battle engine uses body-part HP/armor/status in damage or targeting.
  - `HeroCombatStats` exists, but current battle paths do not appear to keep it authoritative.
  - `Hero.perks` exists and `0023_hero_perks_link_table.py` persists it, but the header in `hero.py` still says `hero_perks` was removed. The data model and comments disagree.

## 4. Stats and Formula Audit

### Primary stats and derived stats found

| Source | Symbol / function | Formula or behavior | Notes |
| --- | --- | --- | --- |
| `Server/app/database/models/hero.py` | `HeroStats` | Base stats: `health`, `stamina`, `defense`, `vision`, `speed`, `agility`, `luck`, `willpower` | Primary stat block. |
| `Server/app/core/derived_stats.py` | `compute_derived_for_hero()` | `max_hp = hp + defense*2 + willpower*3 + generation_level*5` | Read-model only. |
| `Server/app/core/derived_stats.py` | `compute_derived_for_hero()` | `initiative = speed*3 + agility*2 + vision + generation_level` | Read-model only. |
| `Server/app/core/derived_stats.py` | `compute_derived_for_hero()` | `accuracy = vision*3 + agility + luck*0.5 + generation_level*0.5` | Read-model only. |
| `Server/app/core/derived_stats.py` | `compute_derived_for_hero()` | `evasion = agility*3 + speed + luck*0.5 + generation_level*0.5` | Read-model only. |
| `Server/app/core/derived_stats.py` | `compute_derived_for_hero()` | `critical_chance = min(luck*1.5 + vision*0.8 + agility*0.3 + generation_level*0.1, 75.0)` | Read-model only. |
| `Server/app/core/derived_stats.py` | `compute_derived_for_hero()` | `critical_resistance = min(willpower*1.2 + defense*0.8 + luck*0.3 + generation_level*0.1, 75.0)` | Read-model only. |
| `Server/app/core/derived_stats.py` | `compute_derived_for_hero()` | `armor_efficiency = 1 - exp(-0.005 * (defense*3 + health*0.05 + willpower*0.5))` | Read-model only. |
| `Server/app/core/derived_stats.py` | `compute_derived_for_hero()` | `recovery_speed = stamina*0.3 + willpower*0.4 + health*0.01 + generation_level*0.1` | Read-model only. |
| `Server/app/core/derived_stats.py` | `compute_derived_for_hero()` | `trauma_resistance = min(willpower*2.0 + defense*1.5 + health*0.02 + generation_level*0.2, 95.0)` | Read-model only. |
| `Server/app/services/hero_generation.py` | `_create_hero_skill()` | `power_value = power_base * generation power scale` | Scales combat skill output at generation time. |
| `Server/app/services/hero_generation.py` | `_create_hero_skill()` | `duration_value = duration_base * (1 + (gen_level - 1) * 0.10)` | Generation-time scaling. |
| `Server/app/services/hero_generation.py` | `_create_hero_skill()` | `cooldown_value = max(0.5, cooldown_base * (1 - (gen_level - 1) * 0.03))` | Generation-time scaling. |
| `Server/app/services/hero_generation.py` | `_create_hero_skill()` | `stamina_cost_value = stamina_cost_base * cost scale` | Generation-time scaling. |
| `Server/app/services/hero_generation.py` | `_create_hero_skill()` | `radius_value = radius_base * (1 + (gen_level - 1) * 0.05)` | Generated, but rarely used in combat execution. |
| `Server/app/services/combat.py` | `_calculate_damage()` | `attack_power = stamina*1.2 + willpower*0.3`; damage is `max(1, attack_power - defense*0.7)` | Legacy/simple duel-team-raid combat. |
| `Server/app/services/combat.py` | `_calculate_damage()` | `crit if rng.random() < luck_atk/100`; `miss if rng.random() < luck_def/150`; crit doubles damage | Human-readable log only. |
| `Server/app/services/actions.py` | `_derive_combat_stats()` | `attack_power = stamina*1.2 + willpower*0.3 + weapon_mod`; `defense_power = defense*1.2 + armor_mod`; `max_hp = max(50, int(health))` | Used by PvP and old raid/PvE. |
| `Server/app/services/actions.py` | `_dodge_chance()` | `0.02 + agility*0.0025 + dodge_bonus`, clamped to `0.02..0.45` | PvP/raid-only formula set. |
| `Server/app/services/actions.py` | `_compute_damage()` | `raw_damage = attack_power - defense_power + randint(-3, 6)`; min 1 | PvP/raid-only formula set. |
| `Server/app/services/actions.py` | `_turn_order_key()` | `speed + agility*0.1 + rng.random()*0.001` | Deterministic seed, but still random tie-breaker. |
| `Server/app/services/tactical_battle_simulation.py` | `_actor_delay()` | `max(0.2, 1.5 / speed)` | Active tactical room engine action cadence. |
| `Server/app/services/tactical_battle_simulation.py` | `_compute_damage()` | `attack*attack_mod + skill_power - (defense*defense_mod*0.5)` with min 1 | Active tactical room engine damage formula. |
| `Server/app/services/tactical_battle_simulation.py` | buff branch in `_act()` | `buff_ratio = max(0.01, skill.power / 100.0)` and `attack_mod = min(2.5, attack_mod + buff_ratio)` | Buffs only modify attack in this engine. |
| `Server/app/services/battle_sim.py` | `derive_discipline()` | `6 + (willpower + agility)//4 + max(0, defense)//6`, clamped `4..18` | Advanced tactical simulator only. |
| `Server/app/services/battle_sim.py` | `CombatHero.plan_adherence_probability()` | `0.28 + 0.035*discipline + 0.03*willpower`, clamped `0.18..0.92` | Advanced tactical simulator only. |
| `Server/app/services/battle_sim.py` | `_phase_stress_multiplier()` | `1.0` for rounds `1..4`, `1.12` for `5..8`, `1.28` for `9+` | Advanced tactical simulator only. |
| `Server/app/services/battle_sim.py` | `_phase_damage_multiplier()` | `1.05` for rounds `1..4`, `1.0` for `5..8`, `0.88` for `9+` | Advanced tactical simulator only. |
| `Server/app/services/battle_sim.py` | damage block in `BattleSimulator.run()` | damage uses `hero.strength * stance_multiplier * phase_damage_multiplier * fatigue_factor * jitter - target.defense//2` | Advanced tactical simulator only. |
| `Server/app/services/live_battle/skill_resolver.py` | `apply_damage()` | mitigation factor is `defense / (defense + 40.0)` | Spatial live battle formula set. |
| `Server/app/services/live_battle/skill_resolver.py` | `apply_damage()` | crit chance is `min(0.05 + attacker.luck*0.01, 0.35)` and crit multiplier is `1.5x` | Spatial live battle formula set. |
| `Server/app/services/live_battle/skill_resolver.py` | `_check_vitals()` | death save is `min(luck*0.05 + willpower*0.03, 0.40)` | Spatial live battle only. |
| `Server/app/services/live_battle/skill_resolver.py` | `_check_kill_trigger()` | absorb chance is `min(0.05 + luck*0.02 + max(0, willpower delta)*0.01, 0.40)` | Spatial live battle only. |
| `Server/app/services/live_battle/skill_resolver.py` | `_apply_control()` | control resist uses `willpower*0.08` against `control_tier*0.20` threshold | Spatial live battle only. |
| `Server/app/services/raid_boss/battle_service.py` | `run_battle()` | boss armor is `base_armor * armor_mult`, plus learned resistances `+ resist_bonus*0.5`, capped at `0.80` | Raid-boss-only formula set. |
| `Server/app/services/raid_boss/battle_service.py` | `run_battle()` | hero damage is `hero.damage * (1 + hero.level*0.02) * (1 - effective_armor)` | Raid-boss-only formula set. |
| `Server/app/services/raid_boss/battle_service.py` | `run_battle()` | boss damage is `base_damage * damage_mult * level_mult * (1 - hero.armor)` | Raid-boss-only formula set. |

### Formula duplication and contradictions
- There is **no single server-authoritative combat formula module**.
- Contradictions by subsystem:
  - `combat.py` uses miss and crit chances directly from luck, with no dodge stat and no derived stats.
  - `actions.py` adds equipment-derived weapon/armor modifiers and dodge chance from agility/luck.
  - `tactical_battle_simulation.py` ignores luck, vision, agility, and derived stats entirely for damage.
  - `battle_sim.py` adds discipline, stance, fatigue, stress, temperament, trust, and directives.
  - `live_battle/skill_resolver.py` uses continuous mitigation, crit, death-save, control resist, and runtime status effects.
  - `raid_boss/battle_service.py` has its own armor, level scaling, learned resistance, and boss-speed formulas.
- `Server/app/core/derived_stats.py` is authoritative only for the **hero read model**, not for battle resolution.
- Equipment is also inconsistent:
  - `actions.py` pulls specific equipment modifiers into combat stats.
  - `combat.py` loads equipment but uses only base stat fields already merged into fighter dicts.
  - `tactical_battle_simulation.py` does not merge equipment explicitly; `_load_combat_hero()` uses `HeroStats` values directly.
  - `live_battle` receives prebuilt raw hero payloads instead of loading equipment from the DB.

### Whether formulas are authoritative on the server
- Yes, all currently reachable combat outcomes are resolved on the server.
- No, there is **not one authoritative formula set** across all server combat modes.
- Important exception:
  - `Server/app/routers/live_battle.py::create_battle()` accepts raw hero payloads instead of loading canonical state from backend persistence, so the live battle stack is server-executed but not fully server-authoritative over roster/stat sourcing.

## 5. Skills System Audit

### Storage architecture
- The richest existing skill schema is in `Server/app/database/models/hero.py`:
  - `SkillsCatalog` defines base metadata.
  - `HeroSkill` defines hero-owned scaled runtime values.
  - `HeroSkillEffect` defines normalized effects per hero skill.
- `Server/app/services/hero_generation.py` creates `HeroSkill` rows by scaling catalog base values.
- Important fact:
  - I found no creation of `HeroSkillEffect` rows inside `hero_generation.py`; `generate_hero()` persists `HeroSkill` rows, but not matching effect rows. That means effect availability depends on separate data seeding or post-generation setup.

### How skills are currently resolved by active subsystems

| Subsystem | How skills are handled | Readiness |
| --- | --- | --- |
| `Server/app/services/combat.py` | No skill system. Basic attacks only. | Not battle-ready for skill-driven combat. |
| `Server/app/services/actions.py` | No hero skill execution. Basic action attacks only. | Not battle-ready for skills. |
| `Server/app/services/tactical_battle_simulation.py` via `battle_room.py::_load_combat_hero()` | Loads `HeroSkill` and `HeroSkillEffect`, but collapses them to `heal`, `buff`, or `damage` by inspecting effect types. | Partial only. |
| `Server/app/services/battle_sim.py` | Has richer tactical logic, reactivity, and markers, but it is not wired to the persisted skill tables in the active room flow. | Parallel prototype / partial. |
| `Server/app/services/live_battle/*` | Accepts runtime skill dicts with `family`, `cast_time`, `cooldown`, `power`, `range`, `stamina_cost`, `interruptible`, `redirectable`. Resolver supports multiple families and runtime effects. | Most execution-capable, but not DB-authoritative. |
| `Server/app/services/raid_boss/battle_service.py` | Boss phases and abilities are data-driven from raid templates, but hero skill execution is not sourced from the hero skill domain. | Raid-specific only. |

### Exact behavior in the active tactical room flow
- `Server/app/routers/battle_room.py::_load_combat_hero()` does the following:
  - Loads `HeroSkill` rows plus `HeroSkill.effects`.
  - Computes `effect_types` from `HeroSkillEffect.effect_type`.
  - Chooses skill type:
    - `"heal"` if any effect type contains `"heal"`
    - `"buff"` if any effect type contains `"buff"`
    - `"damage"` otherwise
  - Takes maximum `effect_value` as fallback `effect_power`.
  - Copies catalog target type into `SimSkill.target_type`.
- `Server/app/services/tactical_battle_simulation.py` then only branches on `Skill.type`:
  - `heal`
  - `buff`
  - `damage`
- `Skill.target_type` is stored in the `Skill` dataclass but is not used inside `tactical_battle_simulation.py`.
- Result:
  - the database schema can describe far more than the active tactical simulator can execute.

### Capability audit against future simulator requirements

| Capability | Current persistence support | Current active tactical room support | `live_battle` support | Audit conclusion |
| --- | --- | --- | --- | --- |
| Targeted abilities | Yes: `SkillsCatalog.target_type`, `target_team` | Partial: active room still chooses one target and ignores most targeting nuance | Yes, single-target runtime casts | Partial overall |
| AoE | Partial: `radius_base`, `radius_value` exist | No active AoE logic found | No runtime multi-target resolution found in `skill_resolver.py` | Absent in execution |
| Buffs/debuffs | Yes in schema | Buff yes, debuff no in active tactical room | Yes in `skill_resolver.py` | Partial |
| Crowd control | Yes in schema via `control_tier`, effect types, interruptible/redirectable flags | No real CC execution in active tactical room | Yes: control application and controlled state | Partial |
| Cooldowns | Yes in schema | Yes in active tactical room | Yes in live battle | Present |
| Interrupts | Flag exists in catalog | No active tactical room interrupt path | `attempt_interrupt()` exists, but I found no call site | Present in schema, effectively unwired |
| Redirects | Flag exists in catalog | No active tactical room redirect path | `CAST_REDIRECTED` event path exists, but I found no assignment to `redirected_target_id` | Present in schema, effectively unwired |
| Chain effects / multi-step effects | No general-purpose effect graph found | No | No general chain executor found | Absent |
| Data-driven skill execution objects | Partial: catalog + hero skill + effect rows exist | Active room reduces them to 3 coarse types | Live battle expects external runtime dicts, not DB rows | Not unified |

### Bottom line
- The repository already has a **good storage schema for skills**, but it does **not** have a single battle-ready execution layer that consumes that schema faithfully.
- The active tactical room engine is too lossy for a cinematic simulator.
- The live battle runtime is mechanically richer, but it still needs a canonical loader from `SkillsCatalog` / `HeroSkill` / `HeroSkillEffect`.

## 6. Equipment and Modifier Audit

### How equipment is modeled
- `Server/app/database/models/models.py::Item` still uses legacy bonus columns:
  - `bonus_strength`
  - `bonus_agility`
  - `bonus_intelligence`
  - `bonus_endurance`
  - `bonus_speed`
  - `bonus_health`
  - `bonus_defense`
  - `bonus_luck`
- `Server/app/database/models/models.py::Equipment` links hero, item, item instance, and slot.
- `Server/app/core/item_stat_map.py::ITEM_BONUS_STAT_MAP` maps those item columns into hero stat keys:
  - `bonus_strength -> stamina`
  - `bonus_intelligence -> willpower`
  - `bonus_agility -> agility`
  - `bonus_endurance -> stamina`
  - `bonus_speed -> speed`
  - `bonus_health -> health`
  - `bonus_defense -> defense`
  - `bonus_luck -> luck`

### How equipment affects final combat state today
- `Server/app/services/hero.py::build_hero_read_payload()` calls `compute_derived_for_hero(hero, equipment_bonuses)` so the hero read model exposes derived stats including equipment bonuses.
- `Server/app/services/actions.py` folds equipment into `weapon_mod`, `armor_mod`, and agility/luck-derived dodge behavior.
- `Server/app/services/combat.py` loads heroes through `_load_fighter()`, which includes equipment in the fighter dict, but the combat formula remains simple and not explicitly tied to the derived stat module.
- `Server/app/routers/battle_room.py::_load_combat_hero()` does **not** merge equipment via `item_stat_map.py` or `compute_derived_for_hero()`. It reads `HeroStats` directly for:
  - `attack = stamina`
  - `defense = defense`
  - `speed = speed`
  - `max_hp` from `hero.max_hp_override` or `HeroStats.health`
- `Server/app/services/live_battle/simulator.py::create()` expects preassembled raw stat payloads instead of loading equipment from DB state.

### Whether equipment stats are dynamic or denormalized
- Equipment effects are computed dynamically where they are used.
- There is no denormalized “combat snapshot” table or canonical “battle-ready final stat block” persisted per hero.
- Because different systems merge equipment differently, equipment is **not authoritatively normalized for combat**.

### Artifact / special-effect readiness
- No general artifact or proc system was found in the core item/equipment domain.
- `Perk` is the only existing passive-modifier system close to artifact behavior.
- `live_battle/skill_resolver.py` has kill-trigger and cooldown-reset behavior, but it is runtime logic, not item-driven artifact logic from the equipment domain.

### Missing links for future battle simulation
- A single canonical combatant snapshot assembler is missing.
- Equipment currently does not feed into:
  - active tactical room combat
  - live battle loader
  - canonical skill range / cast / resistance tuning
- Item stat vocabulary is too narrow for a future simulator:
  - no direct `vision`
  - no direct crit chance
  - no resistance stats
  - no range or movement modifiers
  - no hitbox/contact modifiers

## 7. Existing Battle/PvP/PvE Audit

### Combat stack comparison

| Path | Runtime reachability | Classification | What it currently does |
| --- | --- | --- | --- |
| `Server/app/services/combat.py` + `Server/app/routers/battle.py` duel/team/raid | Registered in `main.py` | Partial legacy | Server-resolved basic combat with speed turn order, luck crit/miss, human-readable battle log strings. |
| `Server/app/services/actions.py` + `Server/app/services/pvp.py` + `Server/app/routers/pvp.py` | Registered in `main.py` | Partial production flow | Immediate deterministic PvP battle with structured JSON event list and persisted `PvPBattleLog`. |
| `Server/app/services/raid.py` + `Server/app/routers/raid.py` | Registered in `main.py` | Partial legacy | Old PvE/raid flow built on `actions.py`; no spatial logic, no unified hero skill domain. |
| `Server/app/services/tactical_battle_simulation.py` + `Server/app/routers/battle_room.py` | Registered in `main.py` | Partial production flow | Current tactical room planning-to-result simulator with structured logs, minimal markers, perks, betting, trust, recap. |
| `Server/app/services/battle_sim.py` | Not called by active router path | Placeholder/parallel prototype | More advanced tactical simulator with directives, discipline, reactive triggers, and richer markers. |
| `Server/app/services/live_battle/*` + `Server/app/routers/live_battle.py` | Registered in `main.py` | Partial prototype | Spatial 10-tick live battle with snapshots/events, but raw payload roster input and in-memory runtime. |
| `Server/app/services/raid_boss/battle_service.py` + `Server/app/routers/raid_boss.py` | Registered in `main.py` | Partial production subsystem | Dedicated raid-boss battle loop with phases, mutations, contributions, summary, and reward pipeline. |
| `Server/app/routers/pve.py` + `Server/app/services/pve.py` | Router not registered | Dead code | Explicitly deprecated PvE path. |
| `Server/app/services/battle_room_service.py` + `Server/app/routers/battle_rooms.py` | Registered in `main.py` | Legacy parallel subsystem | Older room/join/chat flow using `BattleRoomLobby`, not the active tactical planner. |

### Battle-related endpoints and what they do
- `Server/app/routers/battle.py`
  - `POST /battle/duel`
  - `POST /battle/team`
  - `POST /battle/raid`
  - `POST /battle/queue/submit`
  - `GET /battle/queue`
  - `POST /battle/bet`
  - `GET /battle/predict`
- Current state:
  - duel/team/raid are live and use `CombatService`
  - queue submit is live and uses `try_match_battle_queue()`
  - bet/predict immediately return `410 Gone`
- `Server/app/routers/pvp.py`
  - `POST /pvp/match`
  - `GET /pvp/leaderboard`
- `Server/app/routers/raid.py`
  - `GET /raid/bosses`
  - `POST /raid/start`
  - `GET /raid/battle/{instance_id}`
  - `GET /raid/rewards/{instance_id}`
- `Server/app/routers/battle_room.py`
  - room creation/join/leave
  - canonical planning read `GET /battle/room/{id}/planning`
  - roster set `POST /battle/room/{id}/heroes`
  - order submit `POST /battle/room/{id}/order`
  - directive apply/propose/accept/reject
  - ready/unready
  - result fetch `GET /battle/room/{id}/result`
  - WebSocket `WS /battle/room/ws/{room_id}`
- `Server/app/routers/battle_rooms.py`
  - older room list/create/join/get/leave/chat/ws under `/battle/rooms`
- `Server/app/routers/live_battle.py`
  - create/start/status/stop/list plus `WS /live-battles/ws/{battle_id}`
- `Server/app/routers/raid_boss.py`
  - active spawns, calendar, details, room creation/join/ready/lock/start/result, coalition APIs, access ranking, seed/spawn utilities

### Concrete observations by subsystem
- `battle_queue_matchmaking.py`
  - This is active and important.
  - It turns the two oldest queue entries into a tactical `BattleRoom` in `planning` state.
  - It does not use `SELECT ... FOR UPDATE`, so concurrent matchmakers across processes could race on the same oldest rows.
- `battle_room.py`
  - This is the current integrated tactical PvP flow.
  - It persists results in `BattleResult`.
  - It creates/locks/settles tactical-room betting markets.
  - It applies trust after battle and broadcasts completion events.
- `battle_room_service.py` / `battle_rooms.py`
  - These still exist and are registered.
  - They use a different room schema (`BattleRoomLobby`, `BattleRoomParticipant`, `BattleRoomChatMessage`) and do not connect to the tactical simulator.
  - This is a strong sign of parallel legacy architecture.
- `battle_sim.py`
  - Tests show it is deterministic and richer than the active tactical simulator.
  - `battle_room.py` does not call it.
  - It should be treated as a reusable prototype, not current production authority.
- `live_battle.py`
  - Best current event/snapshot runtime.
  - Not authoritative over hero loading because create requests supply raw hero payloads.
  - All state is in memory until battle end.
- `raid_boss/battle_service.py`
  - Strongly structured and production-oriented within the raid-boss subsystem.
  - Separate formulas and entities mean it is not immediately reusable as the general PvP combat core.

## 8. Spatial/Arena Simulation Readiness

### What spatial support already exists
- The only real spatial battle code is in `Server/app/services/live_battle/*`.
- `Server/app/services/live_battle/arena.py` provides:
  - arena bounds via `ARENA_HALF_X = 25.0` and `ARENA_HALF_Z = 25.0`
  - `ARENA_OBSTACLES` with four rectangular obstacles
  - `spawn_positions_team_a()`
  - `spawn_positions_team_b()`
  - `desired_engagement_pos()`
  - `kite_position()`
  - `retreat_position()`
  - `navigate()`
  - `clamp_to_arena()`
  - `facing_angle()`
- `Server/app/services/live_battle/runtime.py` has:
  - `Vec2`
  - runtime positions on heroes
  - movement state
  - snapshots containing hero positions and events
- `Server/app/services/live_battle/hero_ai.py` uses:
  - distance-to-target checks
  - vision range
  - preferred range
  - retreat thresholds
  - target scoring by distance/vulnerability/role

### What the active tactical room flow supports
- `Server/app/routers/battle_room.py::_load_combat_hero()` assigns initial `x`/`z` positions:
  - team A starts at `x = -6.0`
  - team B starts at `x = 6.0`
  - `z = slot_index * 1.8`, mirrored for team B
- `Server/app/services/tactical_battle_simulation.py` emits:
  - initial positions
  - `source_pos`
  - `target_pos`
- But the engine does **not** update positions for movement, pathing, contact, collision, line of sight, or engagement distance.
- Conclusion:
  - the active tactical room log contains **position-flavored metadata**, not real spatial simulation.

### Explicit support audit

| Capability | Active tactical room | `live_battle` | Audit result |
| --- | --- | --- | --- |
| Coordinates | Minimal static start positions only | Yes | Partial overall |
| Vectors | No | Yes via `Vec2` | Present only in live battle |
| Movement speed | No separate movement system | Yes via runtime speed/pref-range movement | Present only in live battle |
| Pathing | No | Simple straight-line navigation with obstacle steering | Partial |
| Range checks | No real range gating | Yes in AI skill choice and preferred range | Partial |
| Collision/contact | Absent | Obstacle avoidance only; I found no hitbox/contact resolution layer | Partial at best |
| Formation/spawn placement | Manual slot positions | Yes spawn functions per team | Partial |
| Line of sight | Absent | Vision radius logic exists; no full LOS occlusion system found | Partial |

### Clear absences
- No general-purpose pathfinding system.
- No full collision/contact/hitbox system.
- No formation authoring system for tactical room battles.
- No server-authoritative spatial simulation in the currently active `battle_room.py` tactical flow.

## 9. Event Log / Replay Readiness

### Existing structured logs and events

| Subsystem | Storage / stream | Shape | Replay readiness |
| --- | --- | --- | --- |
| `combat.py` | in-memory return only | Human-readable strings in `battle_log` | Poor |
| `actions.py` / `PvPBattleLog.events` | persisted JSON | Structured per-action dicts with actor/target/value/context/timestamp | Better, but no spatial state |
| `battle_room.py` / `BattleResult.battle_log` | persisted JSON | Structured tactical room timeline rows with action names, actor/target ids, HP, and static positions | Partial |
| `tactical_recap.py` / `BattleResult.tactical_recap` | persisted JSON | Debrief projection with `timeline`, `phase_recaps`, `structured_events` if markers exist | Not a frame replay |
| `tactical_room_realtime.py` | WebSocket messages | Planning lifecycle envelopes (`planning_started`, `planning_sync`, `order_updated`, `battle_complete`, etc.) | Planning only, not battle replay |
| `live_battle/runtime.py` + `live_battle.py` WS | per-tick snapshot JSON | `BattleSnapshot` with hero snapshots and per-tick events | Strongest replay candidate |
| `LiveBattleEventLog` | persisted relational rows | `tick`, `event_type`, `source_hero_id`, `target_hero_id`, `position_x`, `position_z`, `payload` | Good shape, but only key events are saved |
| `RaidBattleLog.timeline` | persisted JSON | Tick-like timeline rows plus summary | Raid-boss-specific |
| `core/events.py` | in-memory pub/sub | subscriber callbacks only | Not durable |
| `battle_room.py::_tactical_log()` | server logs | single-line lifecycle log messages | Server-internal only |

### Distinguishing event types
- Server-internal logs:
  - `battle_room.py::_tactical_log()`
  - regular logger lines in services
  - startup cleanup logs in `main.py`
- Player-facing logs:
  - `BattleResult.battle_log`
  - `PvPBattleLog.events`
  - `RaidBattleLog.timeline`
  - tactical recaps
- Machine-readable event streams:
  - tactical room planning WebSocket payloads from `tactical_room_realtime.py`
  - `live_battle/runtime.py::BattleEvent` and `BattleSnapshot`
  - `LiveBattleEventLog` relational rows

### Current replay readiness assessment
- Best current foundation for cinematic replay:
  - `Server/app/services/live_battle/runtime.py`
  - `Server/app/services/live_battle/simulator.py`
  - `Server/app/database/models/live_battle.py`
- Why:
  - per-tick snapshots
  - explicit runtime coordinates
  - typed events
  - relational event log schema with positions and payload
- Major limitations:
  - `live_battle.py::_persist_result()` only stores “important” event types, not the full battle event stream.
  - the runtime is in-memory only until the battle ends.
  - the hero roster/stat source is request payload, not canonical DB load.

### What would need to exist for client-side reconstruction
- A versioned event schema with:
  - battle id
  - sequence number
  - tick or time
  - actor/target ids
  - event type
  - position and facing
  - stat deltas or before/after values
  - semantic tags for camera importance
- Start-of-battle snapshot persistence:
  - full combatant state
  - spawn positions
  - map metadata
  - skill loadout metadata
- Durable full event persistence:
  - not only summary or important events
- Stable entity ids and team metadata usable by the client without ad hoc inference
- Optional periodic state snapshots for recovery/debugging, not necessarily every frame

## 10. Client Contract Audit

### What the Godot client currently contains
- Repo search found only one battle/arena scene:
  - `client/scenes/arena/ArenaScene.gd`
  - `client/scenes/arena/ArenaScene.tscn`
- `client/core/ApiRoutes.gd` exposes tactical room REST routes:
  - `/battle/room/`
  - `/battle/room/create`
  - `/battle/room/pending-for-me`
  - `/battle/room/%d`
  - `/battle/room/%d/join`
  - `/battle/room/%d/leave`
  - `/battle/room/%d/heroes`
  - `/battle/room/%d/ready`
  - `/battle/room/%d/unready`
  - `/battle/room/%d/result`
- No live battle REST constants were found.
- No tactical room WebSocket route constant was found.
- No replay or battle snapshot consumer was found.

### Concrete backend/client mismatches
- `client/scenes/arena/ArenaScene.gd::_check_match_result()` does:
  - `GET /battle/room/%d/result`
  - then expects `res.get("result", {})`
- `Server/app/routers/battle_room.py::get_result()` returns top-level keys:
  - `room_id`
  - `room_status`
  - `winner_team`
  - `battle_log`
  - `rewards`
  - `finished_at`
  - `viewer_team`
  - `viewer_outcome`
  - `tactical_recap`
- Therefore the current client expects a nested `"result"` object that the backend does not return.
- `ArenaScene.gd::_show_result_screen()` expects `winner_id`.
- `battle_room.py::get_result()` returns `winner_team`.
- `ArenaScene.gd::_render_heroes_in_list()` assumes hero fields like `level`, `hp`, `attack`, `defense`.
- The canonical hero DTO in `Server/app/schemas/hero.py` exposes:
  - `current_hp`
  - `stats`
  - `derived_stats`
  - roles/skills/tactical profile
  - not a flat `attack` field
- `ArenaScene.gd` uses REST polling for result checks instead of the tactical room WebSocket already exposed by the backend.
- `ApiRoutes.gd` has generic WebSocket constants but no tactical room WS route and no live battle WS route.

### Reusable client foundations
- There is a basic arena UI shell for:
  - listing rooms
  - joining/creating
  - setting ready
  - showing a simple result screen
- There is no evidence of:
  - replay playback UI
  - cinematic camera system for battles
  - event-stream consumer for machine-readable battle logs
  - live spatial battle scene

### Client-readiness conclusion
- The current Godot client is **not ready** to consume a cinematic replay contract.
- It is also not fully aligned with the current tactical room result JSON.
- Reusable UI foundations are limited to room/match shell flows, not actual battle playback.

## 11. Database and Persistence Audit

### Battle-related persistence structures found

| Model / table | Path | Purpose | Replay suitability |
| --- | --- | --- | --- |
| `BattleQueueEntry` / `battle_queue` | `Server/app/database/models/battle.py` | Matchmaking queue | Orchestration only |
| `BattleBet` / `battle_bets` | `Server/app/database/models/battle.py` | Legacy queue betting | Not replay-related |
| `BattleRoom` / `battle_rooms` | `Server/app/database/models/battle_room.py` | Active tactical room lifecycle and planning state | Good for battle session shell |
| `HeroOrder` / `hero_orders` | `Server/app/database/models/battle_room.py` | Tactical pre-battle orders | Good for pre-battle intent |
| `BattleResult` / `battle_results` | `Server/app/database/models/battle_room.py` | Winner, battle log JSON, tactical recap JSON, rewards | Good for summary/debrief, not enough for cinematic replay alone |
| `HeroPairTrust` | `Server/app/database/models/battle_room.py` | Persistent ally bond state | Auxiliary simulator input |
| `TeamPlanningChatMessage` | `Server/app/database/models/battle_room.py` | Planning chat persistence | Planning only |
| `PvPMatch` / `PvPBattleLog` | `Server/app/database/models/models.py` | Immediate PvP match and event list | Basic action replay, non-spatial |
| `RaidArenaInstance` / `PvEBattleLog` | `Server/app/database/models/pve.py` | Old PvE arena and JSON event list | Legacy only |
| `LiveBattleSession` | `Server/app/database/models/live_battle.py` | Live battle summary/session row | Strong session shell |
| `LiveBattleEventLog` | `Server/app/database/models/live_battle.py` | Event rows with tick/positions/payload | Best current replay table |
| `LiveBattleHeroResult` | `Server/app/database/models/live_battle.py` | Per-hero results | Useful projection |
| `RaidBattleLog` | `Server/app/database/models/raid_v2.py` | Raid boss timeline and summary | Raid-specific replay summary |
| `RaidContribution` | `Server/app/database/models/raid_v2.py` | Contribution analytics | Projection only |
| `EventDefinition` / `EventInstance` | `Server/app/database/models/event.py` | Generic scheduled events | Not combat replay |

### Storage readiness
- Battle snapshots:
  - Tactical room flow: absent as a first-class persisted start snapshot.
  - Live battle flow: snapshots exist in memory, but I found no per-tick snapshot persistence table.
- Event streams:
  - Tactical room: stored as JSON arrays in `BattleResult.battle_log`.
  - PvP/PvE: stored as JSON arrays.
  - Live battle: best relational structure exists, but only selected events are persisted.
- Final battle summaries:
  - Present in `BattleResult`, `LiveBattleSession`, `RaidBattleLog.summary`, `PvPBattleLog.outcome`.
- Replay metadata:
  - Partially present in `LiveBattleSession.map_id`, `team_a_user_ids`, `team_b_user_ids`.
  - Not unified across all battle types.

### Indexes and performance observations
- `LiveBattleEventLog` has explicit indexes:
  - `ix_lbel_tick`
  - `ix_lbel_event_type`
- JSON log columns like:
  - `BattleResult.battle_log`
  - `BattleResult.tactical_recap`
  - `PvPBattleLog.events`
  - `PvEBattleLog.events`
  - `RaidBattleLog.timeline`
  are not structured for efficient relational querying.
- `BattleRoom.team_a_hero_ids` and `team_b_hero_ids` are JSON arrays, which are convenient for MVP room state but weak for heavy combat analytics or concurrency-sensitive roster queries.

### Schema gaps
- No canonical `battle_sessions` table shared by all combat modes.
- No append-only event table for tactical room battles.
- No persisted authoritative combat-start snapshot model.
- No checkpoint/snapshot storage for restart-safe battle recovery.
- No unified schema versioning for event payloads across PvP, tactical room, live battle, and raid boss.

### Recommendation on relational vs JSONB storage
- Recommendation only, not implementation:
  - Use **relational tables** for battle/session metadata, participants, outcomes, projections, and query-heavy analytics.
  - Use **JSONB or typed payload blobs** for append-only semantic event data.
  - Use **both**, not one or the other:
    - relational for indexing and joins
    - JSONB payloads for flexible event evolution and replay details

## 12. Determinism and Simulation Risks

### Sources of non-determinism
- `Server/app/services/combat.py`
  - Uses randomness without a visible externally persisted seed.
- `Server/app/services/actions.py`
  - Seeds battle RNG deterministically, but adds `datetime.utcnow().isoformat()` timestamps to events. Outcome determinism is better than event-byte determinism.
- `Server/app/services/tactical_battle_simulation.py`
  - Seeds `random.Random()` from `room_id * 7919 + 17`, so it is deterministic if inputs are identical.
  - Inputs are loaded live from DB state, so replay depends on exact pre-battle persisted state and stable roster ordering.
- `Server/app/services/battle_sim.py`
  - Tests confirm deterministic output for same `room_id`, but it is not the active production room engine.
- `Server/app/services/live_battle/skill_resolver.py`
  - Uses module-level `random.random()`, `random.choice()`, and `random.uniform()` directly.
  - I found no seeded RNG service passed through runtime state.
- `Server/app/services/raid_boss/battle_service.py`
  - Uses `random.random()` and `random.choice()` directly.

### Timing and floating-point risks
- `Server/app/services/live_battle/simulator.py`
  - Uses real-time `time.monotonic()` and `asyncio.sleep()` around a 10 Hz loop.
  - Movement, cooldowns, and stamina ticks operate on floating-point `dt`.
  - Under load, real wall-clock jitter can affect behavior unless carefully clamped.
- `Server/app/services/live_battle/skill_resolver.py`
  - Stores continuous HP/stamina and floating-point effect durations.
- `Server/app/services/tactical_battle_simulation.py`
  - Uses floating-point HP, cooldown, time cursor, and action delay.

### Restart / distributed-system risks
- `Server/app/services/live_battle/simulator.py`
  - `battle_registry` is a global in-memory registry.
  - If the server restarts mid-battle, runtime state is lost.
- `Server/app/services/tactical_room_realtime.py`
  - `_room_ws_clients` is process-local in-memory WebSocket state.
  - This does not scale across multiple app instances without an external broker.
- `Server/app/services/tactical_room_cleanup.py`
  - Startup cleanup in `main.py` can cancel stale `planning` or `simulating` rooms based on time threshold.
  - That is reasonable for cleanup, but it also means there is no resume/recover path for interrupted simulations.

### Race-condition risks grounded in code
- `Server/app/services/battle_queue_matchmaking.py::try_match_battle_queue()`
  - Reads two oldest queue rows, then deletes them, with no row locking.
  - In a multi-worker deployment, concurrent matchmakers could race.
- `Server/app/routers/live_battle.py`
  - Admin create/start/stop endpoints operate against in-memory registry; cross-process consistency is not guaranteed.
- Tactical room side effects after battle:
  - `battle_room.py::_simulate_and_persist()` persists battle result, then separately settles betting and applies trust.
  - A failure in those follow-up steps does not roll back the battle result, so projections can drift temporarily.

### Replay consistency risks
- Tactical room result logs are not a full simulation state trace.
- PvP events include wall-clock timestamps.
- Live battle only persists selected “important” events, not the full runtime event log.
- Client contracts already drift from current tactical room result shape, so replay consumers would currently be fragile.

## 13. Performance and Scalability Risks

### CPU / simulation risks
- There are multiple simulators with different complexity and no unified batching or worker model.
- `live_battle` runs a 10 Hz in-memory loop per active battle; scaling many concurrent battles in a single app process will contend for CPU and event broadcasting.
- `raid_boss/battle_service.py` can run up to `MAX_TICKS = 3000` per battle and keeps a growing `timeline` in memory before truncating the persisted log.

### Database risks
- Tactical room results, PvP logs, PvE logs, and raid logs are stored as large JSON arrays.
- Repeated reads of full JSON battle logs for debrief/history can become expensive.
- JSON roster fields on `BattleRoom` are convenient but not ideal for high-volume combat analytics.

### WebSocket throughput risks
- `tactical_room_realtime.py` broadcasts by iterating local WebSocket objects in process memory.
- `live_battle/simulator.py` broadcasts a full `BattleSnapshot` every tick.
- Full per-tick snapshots can become heavy if:
  - hero count grows
  - event count per tick grows
  - more spectators are added

### Replay storage size risks
- Full cinematic replay will require more data than current tactical room `battle_log` JSON.
- `LiveBattleEventLog` is the right shape for compact semantic events, but today only stores a filtered subset.
- Storing every snapshot frame relationally would be expensive; the current schema has no selective checkpoint strategy.

### Tick strategy risks
- The project currently mixes:
  - turn-based/simple action order
  - step-based action timing
  - phase-based tactical reasoning
  - tick-based live battle
- Without a single canonical simulator style, future scaling and debugging will remain difficult.

## 14. Reusable Components

### Strongly reusable
- `Server/app/database/models/hero.py`
  - Reuse the hero, skill, and effect schema as the persistent source of truth for battle participants.
- `Server/app/core/derived_stats.py`
  - Reuse as a read-model and pre-battle snapshot helper, not as the final universal combat formula layer.
- `Server/app/services/hero_operational_state.py`
  - Reuse unchanged as the battle-entry gatekeeper.
- `Server/app/services/equipment.py` plus `Server/app/core/item_stat_map.py`
  - Reuse for authoritative pre-battle loadout resolution after expanding the stat vocabulary.
- `Server/app/routers/battle_room.py`
  - Reuse the planning/governance/room orchestration layer.
  - Replace or refactor the simulator invocation boundary, not the entire room flow.
- `Server/app/domain/tactical_planning.py`
  - Reuse event names, viewer-team logic, and directive normalization.
- `Server/app/domain/tactical_governance.py`
  - Reuse captain/proposal semantics.
- `Server/app/domain/hero_synergy.py` and `Server/app/services/hero_pair_trust.py`
  - Reuse as optional ally-coordination modifiers in future simulator layers.
- `Server/app/domain/tactical_marker_categories.py`
  - Reuse as stable semantic tags for recap and replay importance scoring.
- `Server/app/domain/tactical_recap.py`
  - Reuse as a projection layer built on top of a richer event stream, not as the event stream itself.

### Reusable with significant adaptation
- `Server/app/services/tactical_battle_simulation.py`
  - Reuse only as a reference for current payload shapes and result persistence expectations.
  - The combat logic itself is too simple for the target system.
- `Server/app/services/battle_sim.py`
  - Reuse discipline/directive/reactive/marker ideas.
  - It is a strong source of tactical semantics and debrief signals.
- `Server/app/services/live_battle/*`
  - Reuse arena/runtime/event/snapshot concepts heavily.
  - Add canonical DB-backed combatant loading, seeded RNG, and durable event persistence.
- `Server/app/database/models/live_battle.py`
  - Reuse as the starting point for a general replay/event persistence schema.
- `Server/app/services/raid_boss/battle_service.py`
  - Reuse phase/template ideas for boss encounters, not as the general PvP simulator core.
- `Server/app/services/tactical_market_profile_service.py` and `hero_tactical_biography_service.py`
  - Reuse as downstream analytics/projection consumers of completed battle events.

## 15. Missing Components
- A canonical combatant snapshot assembler from:
  - `Hero`
  - `HeroStats`
  - equipment
  - perks
  - `HeroSkill`
  - `HeroSkillEffect`
- A single authoritative combat rules module shared by all PvP tactical flows.
- A battle-ready skill execution pipeline that preserves:
  - target semantics
  - AoE/radius semantics
  - buff/debuff stacking
  - control states
  - interrupts
  - redirects
  - kill triggers
  - status effect durations
- A durable event stream schema with versioning and stable semantics.
- Persisted authoritative battle-start snapshots.
- Replay checkpoints or state snapshots for recovery/debugging.
- Canonical movement/contact/occupancy model for spatial combat.
- Deterministic RNG service with persisted battle seed.
- A background execution / worker boundary for restart-safe simulations if battles are not resolved inline.
- A client playback contract and replay scene.
- A camera-director layer driven by semantic events instead of server-authored animation commands.

## 16. Recommended Next Architecture

### Recommended domain boundaries
- `combat_domain`
  - canonical combatant snapshot
  - stats/formulas
  - status effects
  - skills/effect resolution
- `combat_runtime`
  - authoritative simulator loop
  - arena state
  - movement/contact/range
  - seeded RNG
- `combat_events`
  - versioned semantic event schema
  - append-only persistence
  - replay manifest
- `combat_projections`
  - final summary
  - tactical recap
  - market profile
  - hero biography
- `combat_orchestration`
  - tactical room integration
  - matchmaking hooks
  - betting integration
  - trust application

### Core entities required
- `BattleSession`
- `BattleParticipant`
- `CombatantSnapshot`
- `SkillDefinition`
- `SkillRuntimeState`
- `EffectDefinition`
- `ActiveEffectState`
- `ArenaState`
- `ActionIntent`
- `ResolvedEvent`
- `ReplayManifest`
- `BattleSummary`

### Recommended simulation loop style
- Recommended: **hybrid tick-based authoritative simulation with phase/debrief overlays**.
- Why this fits the current codebase:
  - The future goal includes movement, contact, positioning, and cinematic replay.
  - `live_battle` already proves the repo benefits from tick-based spatial state.
  - `battle_sim.py` and `tactical_recap.py` prove there is value in phase semantics like `Engagement`, `Mid-fight`, and `Fatigue`.
- Practical recommendation:
  - use a fixed tick for authoritative state updates
  - derive higher-level phase markers from time/state thresholds for recap and camera logic

### Recommended event log structure
- Use a versioned semantic event record like:
  - `battle_id`
  - `seq`
  - `tick`
  - `sim_time_ms`
  - `event_type`
  - `actor_id`
  - `target_ids`
  - `team_ids`
  - `positions`
  - `resource_deltas`
  - `status_applied/removed`
  - `skill_id`
  - `tags`
  - `importance`
  - `payload`
- Persist:
  - full append-only event stream
  - periodic authoritative checkpoints
  - final summary/projection tables

### Separation between authoritative simulation and cinematic replay
- The server should authoritatively decide:
  - movement
  - target selection
  - contact / range legality
  - cast success
  - resource deltas
  - deaths / control / effect timing
- The client should reconstruct:
  - animation blending
  - camera cuts
  - VFX timing
  - hit reactions
  - framing and spectacle
- The server should **not** send raw animation commands.
- The server **should** send semantic events and enough positional/timing context for the client to direct the scene.

### How to support dynamic camera replay without server animation commands
- Emit semantic event metadata such as:
  - `importance`
  - `focus_ids`
  - `event_tags` like `kill`, `clutch_save`, `interrupt`, `focus_fire`, `phase_shift`
  - world positions
  - outcome deltas
- Let the client map those tags into local camera rules:
  - zoom on high-importance kill
  - cut to cast windup target on interrupt windows
  - widen for multi-entity collision clusters
  - slow down on decisive lethal events
- This keeps the server authoritative over gameplay but leaves visual language local to the client.

### Architectural conclusion
- The future simulator should be layered **next to** the current tactical room system, but as a **dedicated combat subsystem**, not as more logic bolted into `tactical_battle_simulation.py`.
- Reuse the room/planning/orchestration shell.
- Replace fragmented combat execution with one canonical runtime and event model.

## 17. Concrete Next Steps

### Phase 1: domain cleanup
1. Define the canonical pre-battle combatant snapshot assembled from heroes, stats, equipment, perks, and hero skills/effects.
2. Reconcile perk state:
   - align `hero.py` comments with `perk.py` and migration `0023`
   - decide whether perks are first-class battle input
3. Reconcile equipment stat merging into a single combat snapshot path.
4. Choose one authoritative formula module for PvP tactical combat.
5. Normalize room architecture boundaries:
   - active tactical room flow
   - legacy `battle_rooms` flow
   - live battle prototype

### Phase 2: combat core
1. Build the canonical skill/effect execution model on top of `SkillsCatalog`, `HeroSkill`, and `HeroSkillEffect`.
2. Add seeded RNG and persisted battle seed.
3. Define the append-only semantic event schema.
4. Add authoritative battle-start snapshot persistence.
5. Make tactical room simulation call the new combat core behind a boundary interface.

### Phase 3: spatial simulation
1. Fold the reusable `live_battle` arena/runtime concepts into the canonical combat runtime.
2. Add explicit movement/contact/range legality rules.
3. Add occupancy/hitbox/pathing simplifications appropriate for 1v1 / 5v5.
4. Add AoE and line-of-sight support only after the single-target runtime is authoritative and deterministic.

### Phase 4: event/replay layer
1. Persist full semantic event streams and periodic checkpoints.
2. Keep recap generation as a projection built from those events.
3. Store final summaries separately from replay data.
4. Add event schema versioning and replay manifests.

### Phase 5: client playback integration
1. Define a battle replay contract for Godot based on semantic events, not animation scripts.
2. Build a dedicated replay scene and data adapter.
3. Add a camera-director layer based on event importance/tags.
4. Only then connect the tactical room result flow to cinematic playback UI.

## 18. Appendix: File-by-File Notes

- `Server/app/main.py`: Active runtime surface; confirms which combat routers are live and startup stale-room cleanup is enabled.
- `Server/app/routers/battle.py`: Mixes live queue endpoints, live legacy duel/team/raid endpoints, and deprecated betting/prediction endpoints.
- `Server/app/routers/battle_room.py`: Current tactical room authority for planning, simulation trigger, betting lock/settle, trust application, result fetch, and WS events.
- `Server/app/routers/battle_rooms.py`: Older room/chat API backed by separate lobby tables and service.
- `Server/app/routers/live_battle.py`: Real-time spatial battle API; strongest runtime replay contract, but raw hero payload input.
- `Server/app/routers/pvp.py`: Immediate structured PvP match API using `PvpService`.
- `Server/app/routers/raid.py`: Old raid/PvE API using `RaidService`.
- `Server/app/routers/raid_boss.py`: Current raid-boss v2 API with the largest battle-oriented endpoint surface.
- `Server/app/routers/pve.py`: Explicitly dead/unregistered.
- `Server/app/routers/betting.py`: Canonical betting surface for tactical rooms.
- `Server/app/routers/hero.py`: Hero read/generate/restore/heal API exposing the current hero combat read model.
- `Server/app/routers/equipment.py`: Equipment API that enforces queue/room lock invariants.
- `Server/app/routers/events.py`: Generic scheduled event API, not a combat replay API.
- `Server/app/services/hero.py`: Central hero service; `build_hero_read_payload()` is the read-model assembler.
- `Server/app/services/hero_generation.py`: Generates stat blocks, roles, skill rows, hidden traits, and initial combat-history rows.
- `Server/app/services/hero_operational_state.py`: Best existing guardrail for battle-entry legality and loadout locking.
- `Server/app/services/hero_healing_service.py`: Body-part injury/healing logic exists here, but current combat engines ignore body-part state.
- `Server/app/services/resurrection_service.py`: Shows post-death lifecycle and resurrection window behavior.
- `Server/app/services/equipment.py`: Handles equip/unequip for both legacy template items and item instances.
- `Server/app/services/battle_queue_matchmaking.py`: Active queue-to-tactical-room matcher without explicit row locking.
- `Server/app/services/tactical_room_cleanup.py`: Releases heroes and clears planning state; also used during startup stale recovery.
- `Server/app/services/tactical_room_realtime.py`: Process-local WebSocket registry; strong contract utility, weak multi-instance scaling story.
- `Server/app/services/hero_pair_trust.py`: Trust load/apply service, decoupled from the battle transaction.
- `Server/app/services/tactical_market_profile_service.py`: Reads completed tactical results and trust to derive hero market/tactical reputation.
- `Server/app/services/hero_tactical_biography_service.py`: Builds narrative history from tactical results and market profile rollups.
- `Server/app/services/combat.py`: Legacy/simple combat with human-readable log output and direct hero death mutation.
- `Server/app/services/actions.py`: Structured deterministic combat for PvP and old raid flows, but no real skill execution.
- `Server/app/services/pvp.py`: Persists match/outcome/events and applies leaderboard/reward side effects.
- `Server/app/services/raid.py`: Old PvE battle flow with simple boss dicts and action events.
- `Server/app/services/pve.py`: Legacy PvE service tied to dead router paths.
- `Server/app/services/tactical_battle_simulation.py`: Current tactical room simulator; structured log, minimal markers, no spatial movement.
- `Server/app/services/battle_sim.py`: Richer tactical simulator prototype with discipline, directives, reactivity, and markers.
- `Server/app/services/betting_service.py`: Canonical tactical-room betting market logic.
- `Server/app/services/events.py`: Generic scheduler/event service; not durable combat replay infrastructure.
- `Server/app/services/live_battle/runtime.py`: Strongest current canonical event/snapshot runtime model in the repo.
- `Server/app/services/live_battle/arena.py`: Current reusable spatial foundation: spawns, movement steering, arena bounds, obstacles.
- `Server/app/services/live_battle/hero_ai.py`: Runtime AI for targeting, retreat, skill choice, and movement toward preferred range.
- `Server/app/services/live_battle/skill_resolver.py`: Runtime damage/control/buff/debuff/transfer resolver; strongest current ability execution layer.
- `Server/app/services/live_battle/simulator.py`: 10 Hz orchestrator with in-memory registry and per-tick snapshot broadcast.
- `Server/app/services/raid_boss/catalog.py`: Data-driven raid boss definitions, phases, modifiers, and drops.
- `Server/app/services/raid_boss/spawn_service.py`: Spawn lifecycle and access scoring support for raid-boss v2.
- `Server/app/services/raid_boss/room_service.py`: Raid-room create/join/ready/lock/coalition flow.
- `Server/app/services/raid_boss/battle_service.py`: Tick-based raid-boss battle executor with persistence.
- `Server/app/services/raid_boss/reward_service.py`: Raid reward distributor and loot preview logic.
- `Server/app/core/derived_stats.py`: Single existing derived-stat math module for hero read payloads.
- `Server/app/core/item_stat_map.py`: Thin equipment-to-stat mapping layer; too narrow for future simulator needs.
- `Server/app/core/events.py`: In-process callback pub/sub, not durable enough for replay/event sourcing.
- `Server/app/domain/hero_lifecycle.py`: Canonical active/deleted roster predicates.
- `Server/app/domain/hero_synergy.py`: Trust math and synergy helpers reused by tactical systems.
- `Server/app/domain/tactical_planning.py`: Canonical planning payload/event vocabulary and directive normalization.
- `Server/app/domain/tactical_governance.py`: Captain/proposal/version/ready reset rules for tactical rooms.
- `Server/app/domain/tactical_marker_categories.py`: Stable tactical recap categories and buckets.
- `Server/app/domain/tactical_recap.py`: Projection layer from tactical logs/markers to human-usable debrief.
- `Server/app/domain/tactical_market_profile.py`: Tactical reputation projection over completed room history.
- `Server/app/domain/hero_tactical_biography.py`: Narrative projection over battle rollups and market profile.
- `Server/app/database/models/hero.py`: Core hero/stats/skills/effects/body-parts/history schema; strongest foundational domain file.
- `Server/app/database/models/perk.py`: Perk persistence exists and is already consumed by tactical room loading.
- `Server/app/database/models/battle.py`: Queue and legacy bet persistence.
- `Server/app/database/models/battle_room.py`: Active tactical room persistence shell including results and trust.
- `Server/app/database/models/battle_room_lobby.py`: Legacy room lobby/chat persistence for older `/battle/rooms`.
- `Server/app/database/models/live_battle.py`: Best current normalized replay/session/result storage shape.
- `Server/app/database/models/pve.py`: Old PvE battle persistence with JSON logs.
- `Server/app/database/models/raid_v2.py`: Current raid-boss v2 persistence with timeline and summary support.
- `Server/app/database/models/raid_boss.py`: Older raid-boss model module; relevant mainly for architecture drift awareness.
- `Server/app/database/models/models.py`: Legacy shared models including items, equipment, PvP matches, and PvP battle logs.
- `Server/app/database/models/game_systems.py`: Betting market schema; comment drift exists around supported `match_type`.
- `Server/app/database/models/event.py`: Generic scheduled event models, unrelated to battle replay.
- `Server/app/schemas/hero.py`: Canonical public hero DTOs including derived stats and gameplay availability.
- `Server/app/schemas/pvp.py`: PvP DTOs; likely schema/model drift around `created_at`.
- `Server/app/schemas/raid.py`: Raid/PvE DTOs; likely drift around `wave`/`mobs` vs `current_wave`/`waves`.
- `Server/app/schemas/equipment.py`: Equipment API contract.
- `Server/app/schemas/events.py`: Generic event contract.
- `Server/app/schemas/tactical_market_profile.py`: Tactical reputation contract.
- `Server/app/schemas/hero_tactical_biography.py`: Tactical biography contract.
- `Server/migrations/versions/0003_live_battle_tables.py`: Introduces the current live-battle persistence base.
- `Server/migrations/versions/0012_battle_room_roster_and_planning.py`: Adds tactical room roster/planning fields.
- `Server/migrations/versions/0013_team_planning_chat_messages.py`: Adds tactical planning chat persistence.
- `Server/migrations/versions/0015_battle_result_tactical_recap.py`: Adds recap persistence.
- `Server/migrations/versions/0016_battle_room_governance.py`: Adds captain/proposal/version governance.
- `Server/migrations/versions/0021_tactical_room_mode_canonical_values.py`: Normalizes tactical room mode values.
- `Server/migrations/versions/0022_postgresql_tactical_stack_enums.py`: Creates/normalizes tactical room enums.
- `Server/migrations/versions/0023_hero_perks_link_table.py`: Reintroduces hero-perk linkage at the DB level.
- `Server/tests/test_battle_api_integrity.py`: Useful, but contains stale expectations for `/battle/bet`.
- `Server/tests/test_betting_legacy_endpoints_deprecated.py`: Confirms legacy betting endpoints are intentionally gone.
- `Server/tests/test_betting_tactical_room.py`: Confirms active betting integration is tactical-room-based.
- `Server/tests/test_battle_sim_planning.py`: Confirms the richer `BattleSimulator` behavior and determinism.
- `Server/tests/test_tactical_planning_ws_contract.py`: Guards planning WebSocket envelope stability.
- `Server/tests/test_tactical_planning_outcome.py`: Guards viewer outcome semantics.
- `Server/tests/test_tactical_recap.py`: Guards recap structure and marker-backed mode.
- `Server/tests/test_tactical_recap_emotion.py`: Extends recap validation for emotional/highlight projections.
- `Server/tests/test_tactical_governance.py`: Guards captain/proposal rules.
- `Server/tests/test_tactical_market_profile.py`: Guards derived tactical market metrics.
- `Server/tests/test_hero_v2.py`: General v2 hero/test coverage relevant to combat-read models.
- `Server/tests/test_hero_synergy.py`: Guards trust math and simulator trust hooks.
- `Server/tests/test_hero_tactical_biography.py`: Guards tactical biography generation.
- `Server/tests/test_hero_operational_engagement.py`: Guards tactical combat-entry eligibility checks.
- `Server/tests/test_hero_operational_state_integrity.py`: Guards queue/auction/tactical room/delete overlap rules.
- `Server/tests/test_hero_lifecycle_predicates.py`: Guards active/deleted roster predicates.
- `Server/tests/test_hero_delete_lock_query.py`: Guards delete lock behavior.
- `Server/tests/test_equipment_service.py`: Guards equipment workflows.
- `Server/tests/test_item_operational_state_integrity.py`: Guards queue-based item/equipment locking.
- `client/core/ApiRoutes.gd`: Current client route map; missing tactical room WS and live-battle/replay contract support.
- `client/autoload/NetworkManager.gd`: Generic HTTP client only; no battle replay/socket specialization.
- `client/scenes/arena/ArenaScene.gd`: Only battle/arena script found; currently out of sync with tactical room result payloads.
- `client/scenes/arena/ArenaScene.tscn`: Existing UI shell for room/match/result states, but not replay playback.

# FINAL VERDICT
1. What combat foundation already exists?
   - The repo already has a meaningful foundation: persistent hero combat data (`Server/app/database/models/hero.py`), active tactical room orchestration (`Server/app/routers/battle_room.py`), trust/governance/recap layers (`Server/app/domain/tactical_*`, `hero_synergy.py`), and a separate spatial/tick runtime plus replay-shaped tables (`Server/app/services/live_battle/*`, `Server/app/database/models/live_battle.py`).
2. What is the biggest technical gap?
   - The biggest gap is the absence of a **single authoritative combat subsystem** that loads canonical hero/equipment/skill state and emits one versioned event model. Today the repo has multiple incompatible combat engines and formula sets.
3. Can the future simulator be layered on top of the current architecture, or does combat need a dedicated subsystem?
   - It should be layered on top of the **current tactical room orchestration**, but combat itself needs a **dedicated subsystem**. Reusing `battle_room.py` for planning and room lifecycle makes sense; continuing to grow fragmented combat logic does not.
4. What exact subsystem should be designed first before any cinematic battle work begins?
   - Design the **canonical authoritative combat core** first:
     - combatant snapshot assembly
     - unified formulas
     - skill/effect execution model
     - versioned semantic event stream
     - persisted battle-start snapshot and replay metadata
