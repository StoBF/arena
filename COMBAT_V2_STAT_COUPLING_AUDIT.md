# Combat V2 stat-coupling audit

**Scope:** Read-only audit of how hero primary/derived stats connect (or do not connect) to Combat V2 simulation, events, and Godot replay. No balance changes or code edits were made.

**Primary sources:** `Server/app/services/combat_v2/*`, `Server/app/core/derived_stats.py`, `Server/app/database/models/hero.py`, `client/scripts/combat_replay/*`.

---

## 1. Stat pipeline (hero → snapshot → runtime)

| Layer | Role |
|--------|------|
| **ORM** | `HeroStats` holds primaries: `health`, `stamina`, `defense`, `vision`, `speed`, `agility`, `luck`, `willpower` (`Server/app/database/models/hero.py`). |
| **Derived** | `compute_derived_for_hero` → `compute_derived` produces `max_hp`, `initiative`, `accuracy`, `evasion`, crit%, crit resist%, `armor_efficiency`, `recovery_speed`, `trauma_resistance` (`Server/app/core/derived_stats.py`). Snapshot build passes merged **perk/equipment bonus** map as the `equipment_bonuses` argument so derived stats include those flat bonuses. |
| **Snapshot** | `CombatSnapshotBuilder._build_participant_snapshot` copies bases, derived combat fields, `attack_power`, `move_speed_cm_per_tick`, role-based range/interval/preferred range, compiled skills (`Server/app/services/combat_v2/snapshot_builder.py`). |
| **Runtime** | `CombatRuntimeFactory.create_runtime_roster` instantiates `CombatantRuntime` from `InitialBattleState` only; no stat recompute (`Server/app/services/combat_v2/runtime_factory.py`). |
| **Mid-fight modifiers** | `effect_runtime` supports timed buff/debuff deltas only for `attack_power`, `move_speed_cm_per_tick`, `basic_attack_range_cm` (`SupportedStatModifierKey` in `Server/app/services/combat_v2/runtime_models.py`). |

**Notable gaps in the pipeline**

- **`initiative`** is computed in `derived_stats` but is **not stored** on `CombatantSnapshot` and **never referenced** under `Server/app/services/combat_v2/`. Turn order is fixed roster order (`SimulationContext.ordered_combatant_ids`), not initiative.
- **`vision_base`** is on the snapshot and feeds **accuracy** only through derivation at build time; compiled `requires_vision` on skills is **never checked** in `skill_runtime` (grep shows no use).
- **`recovery_speed`** / **`trauma_resistance_pct`** are on the snapshot but have **no readers** in the combat v2 service tree audited here.

---

## 2. Movement

### Current behavior

- **`move_speed_cm_per_tick`** is set in `CombatSnapshotBuilder._compute_move_speed`:  
  `(220 + speed_total * 8 + agility_total * 4) / 10`, floored to **≥ 1**, where totals include equipment/perk bonus from `stat_bonus` (`snapshot_builder.py`, `_compute_move_speed`).
- **Agility** affects move speed **only** through that formula (not separately in movement logic).
- Each tick, the kernel calls `decide_movement(..., move_speed_cm=int(current_move_speed_cm_per_tick(combatant)), ...)` (`simulation_kernel.py`, `_move_for_positioning`). `current_move_speed_cm_per_tick` adds active effect deltas (`effect_runtime.py`).
- **Casting** slows movement: `_CAST_SLOW_MOVE_RATIO = 0.45` in `movement_runtime.decide_movement`.
- **Movement event timing:** `MOVE` payload includes `movement_duration_ms` = `1000 // tick_rate` (minimum 1 ms), i.e. **one server tick duration**, not distance/speed-derived duration (`simulation_kernel._tick_duration_ms` + `_apply_movement_decision`).

### Replay / client

- Same `movement_duration_ms` is emitted; Godot `CombatEventApplier._apply_move` uses `_event_duration_ms` which prefers payload/hint `movement_duration_ms` (`CombatEventApplier.gd`). So replay **preserves per-tick step duration**, not a continuous physics speed—the **spatial** step still reflects `move_speed_cm_per_tick` (cm moved per tick), which **does** differ by hero when replayed tick-aligned.

### Missing / weak stat links

- No **willpower**, **luck**, or **defense** coupling to move speed or pathing.
- **Vision** does not affect engagement distance or “see” radius in combat v2.
- No stat-based **collision** or **path quality**—only fixed arena obstacles (`movement_runtime._arena_obstacles`).

---

## 3. Attack cadence (basic attacks)

### Current behavior

- **`basic_attack_interval_ticks`** comes **only** from primary role → `_ROLE_ATTACK_INTERVAL_TICKS` (e.g. STRIKER 9, VANGUARD 11 ticks) with default 10 (`snapshot_builder.py`, `_default_attack_interval_ticks`). **Not** scaled by agility, speed, or attack_power.
- Kernel enforces cooldown with `attacker.next_basic_attack_tick = current_tick + max(1, int(attacker.snapshot.basic_attack_interval_ticks))` (`simulation_kernel._resolve_basic_attack`). **No** `current_*` helper—runtime buffs **cannot** change basic attack interval today.
- **Caps:** interval lower-bounded at **1** tick via `max(1, …)`; no explicit upper cap beyond snapshot value.

### Missing stat links

- **Agility / speed / stamina** do not affect basic attack frequency.
- **`SupportedStatModifierKey`** does not include attack interval; `effect_runtime` cannot buff/debuff attack speed through supported timed effects.

---

## 4. Hit / dodge / defense (direct damage)

### Current behavior

- **`resolve_direct_damage`** (`damage_resolution.py`) uses:
  - **Accuracy** (attacker snapshot) vs **evasion** (target snapshot) → `_avoidance_chances` → combined avoidance capped at **0.85**; split into dodge vs miss shares.
  - Deterministic **SHA-256** rolls (`_deterministic_roll`), not `SimulationContext.rng`.
  - On hit: crit from `critical_chance_pct` vs `critical_resistance_pct`; **armor_efficiency** (clamped ≤ 0.9) multiplies post-crit damage; **`defense_base // 2`** flat block; **`final_damage = max(1, damage_after_armor - defense_block)`** so hits always deal at least **1** after mitigation chain.
- **Events:** `emit_damage_resolution_event` emits `DAMAGE`, `MISS`, or `DODGE` with payload flags `was_missed` / `was_dodged` (`damage_resolution.py`).

### Snapshot origin of accuracy / evasion / armor

- Built from `compute_derived_for_hero` after merging stat bonuses: **accuracy** uses vision-heavy formula; **evasion** agility-heavy; **armor_efficiency** uses defense/health/willpower curve (`derived_stats.py`).

### Gaps

- **Periodic DoT** (`periodic_runtime.resolve_due_periodic_ticks`) applies `amount = max(1, round(|magnitude|))` directly to HP—**no** accuracy, evasion, armor, or defense (`periodic_runtime.py` ~199–206). Stat coupling is **inconsistent** between direct and periodic damage.
- **Healing** from skills uses fixed magnitudes without evasion—expected—but worth noting for “defensive stats” parity.

---

## 5. Projectile speed

### Current behavior

- `build_projectile_profile` reads **`projectile_speed_cm_per_tick`** from **compiled skill metadata** only; invalid/zero → no projectile profile (`projectile_runtime.py`, `build_projectile_profile`).
- Travel time: `ceil(distance_cm / speed_cm_per_tick)` ticks from spawn to impact; spawn/impact positions fixed at spawn time (`spawn_projectile`).
- Events carry `projectile_speed_cm_per_tick`, `projectile_travel_ticks`, `projectile_travel_ms` (via `_ticks_to_ms`).

### Stat coupling

- **Hero speed / agility / willpower do not** modify projectile speed in code paths reviewed.
- **Recommendation taxonomy (design, not implemented):** keep **skill-defined baseline** (authoring clarity) and optionally apply **small stat modifiers** (e.g. willpower for “channeling”, agility for “throw speed”) behind caps if design wants build differentiation—document in data schema to avoid silent stat coupling.

---

## 6. Skill cast timing & control / interrupt

### Cast time

- **`cast_time_ticks`** on `CompiledSkill` comes from skill metadata / catalog via `skill_compiler._extract_ticks` (seconds → ticks using room `tick_rate`), plus passive `cast_time_delta_ticks` (`skill_compiler.py`).
- **`start_skill_cast`** sets `cast_commit_tick = current_tick + max(0, cast_time_ticks)` (`skill_runtime.py`). **No** hero agility/speed/willpower modifier on cast length in runtime.

### Control vs cast

- **Start cast:** blocked if `control_state` in `stun`/`silence` (`effect_runtime.can_start_skill_cast`).
- **During cast:** each tick, `interrupt_reason_for_cast` returns **`"stun"` only** if `control_state == "stun"` (`interrupt_runtime.py`). **Root/silence/fear/dominate** do **not** interrupt casts via this helper—though silence prevents *starting* a new cast, an already-started cast continues unless stun applies.
- **Movement while casting:** allowed with reduced speed (`movement_runtime.decide_movement` + kernel `_move_while_casting_if_needed`).

### Missing stat links

- No **haste** / **willpower** cast-time reduction or **tenacity** vs control duration (control magnitudes/durations are effect-driven, not stat-scaled in audited paths).

---

## 7. Fight duration & “1v1 ends too fast”

### What ends a fight

- **Elimination:** HP to 0 from basics, skills, or periodic ticks; terminal check in kernel (`simulation_kernel.run_battle` loop + `check_terminal_state`).
- **Time cap:** default `CombatV2SimulationKernel(max_ticks=300)`; persistence default `max_ticks=300` (`simulation_persistence.py`). At cap, `end_reason = "max_ticks"`, winner from `_winner_by_advantage`.
- **Damage pressure:** `attack_power` snapshot = f(stamina + perks `attack`/`attack_pct`) (`snapshot_builder._compute_attack_power`). Skills add `base_power` + scaling × `current_attack_power` (`skill_runtime._compute_offensive_damage`).
- **Mitigation asymmetry:** direct hits always **≥ 1** damage; high defense/armor reduces but does not zero out hits. DoTs bypass avoidance/armor.

### Why 1v1 can feel short (hypothesis grounded in code)

- **High baseline move + short engagement:** 1v1 spawns are close on Z (`_assign_spawn` uses ±1800 cm line); melee-range roles quickly enter `in_basic_attack_window`.
- **Fast tick clock:** default **10 ticks/s** (`COMBAT_V2_DEFAULT_TICK_RATE`); basic intervals **9–12 ticks** → roughly **0.9–1.2 s** between allowed basic attacks per role, **before** skills.
- **Compressed HP vs damage:** `max_hp` from derived formula + perks; `attack_power` tracks **stamina** heavily—if content tuning makes stamina scale similarly to HP, time-to-kill drops.
- **Avoidance only when evasion > accuracy:** if typical builds keep evasion advantage small, `_avoidance_chances` returns **0 dodge/miss**—fights become pure DPS race.

---

## 8. Tactical behavior (movement_runtime + decision_runtime + targeting)

### Implemented behaviors

- **Retreat:** `_should_retreat` uses **HP%**, **role family**, and **incoming threat** from `threat_runtime` (`movement_runtime.py`). Not stat-driven beyond HP outcomes.
- **Hold range / kite / engage / reposition:** `_movement_reason`, `_should_hold_range`, role-based preferred ranges and hold bands (`movement_runtime.py`).
- **Skill choice:** deterministic scoring—stance, cast time penalty, projectile penalty, target scores (`decision_runtime.py`); **no** explicit agility/speed in score.
- **Targeting:** directive continuity, threat, distance, vulnerability hooks (`targeting_runtime.py`); **no** direct accuracy/evasion in targeting (only in hit resolution).

### Limits (“only approach and attack?”)

- Without castable skills, loop is **target → move/decide_movement → basic** when in window (`simulation_kernel._process_tick`). Skill usage depends on stamina, cooldowns, classification, and scores—still **no** flanking objectives or terrain beyond simple obstacles.

---

## 9. Replay / Godot client

### Time base

- Server events include **`tick`** and **`time_ms`** = `tick * 1000 // tick_rate` (`event_emitter._time_ms_for_tick`).
- `CombatEventApplier` sets `_tick_rate` from `initial_state` / `BATTLE_STARTED` payload and `_tick_duration_ms = 1000.0 / tick_rate` (`CombatEventApplier.gd`).
- **`_current_time_ms`** advances with `max` of event `time_ms`—keeps ordering consistent with late-arriving events.

### Animation timing

- `_event_timing` merges payload + `presentation_hints` keys including `effective_attack_interval_ticks`, `cast_time_ticks`, `movement_duration_ms`, projectile timings (`CombatEventApplier._event_timing`).
- `HeroAnimationController._desired_duration_ms` prefers explicit ms fields, else **tick_count × tick_duration_ms** from hints (`HeroAnimationController.gd`). So **animation length tracks server tick quantization**, assuming client tick_rate matches manifest.

### Facing & axes

- **Server facing:** `facing_deg = degrees(atan2(dz, dx))` toward target (`simulation_kernel._update_facing_toward`).
- **Godot 3D:** `ReplayCombatant3D._apply_facing` sets `rotation.y = atan2(-direction.x, -direction.y)` where `direction = (cos(rad), sin(rad))` from server degrees (`ReplayCombatant3D.gd`). This is a **deliberate mapping** from server 2D plane (x, z as y in cards) to model forward—**risk:** mismatch vs authored model forward axis or left-handed vs right-handed conventions; worth visual QA, not proven wrong in this audit.

### Forward-axis / offset

- Projectile layer computes times using `_tick_rate` and payload ticks (`CombatProjectileLayer.gd` grep). No additional stat coupling.
- **Potential “offset” issues** are more likely **authoring** (spawn offset cm in metadata) than stat-driven; `projectile_runtime._spawn_position` uses caster/target geometry (not re-read here in full).

---

## 10. Files ↔ responsibilities (quick map)

| Concern | File / symbol |
|---------|----------------|
| Snapshot stat math | `snapshot_builder.py` — `_compute_move_speed`, `_compute_attack_power`, `_compute_max_hp`, `_default_*_role` tables |
| Derived primaries → accuracy/evasion/armor | `core/derived_stats.py` — `compute_derived`, `compute_derived_for_hero` |
| Roster from snapshot | `runtime_factory.py` — `CombatRuntimeFactory.create_runtime_roster` |
| Main loop | `simulation_kernel.py` — `CombatV2SimulationKernel._process_tick`, `_resolve_basic_attack`, `_move_for_positioning` |
| Hit model | `damage_resolution.py` — `resolve_direct_damage`, `emit_damage_resolution_event` |
| Skills / casts | `skill_runtime.py` — `start_skill_cast`, `resolve_skill_commit`, `_compute_offensive_damage` |
| Projectiles | `projectile_runtime.py` — `build_projectile_profile`, `spawn_projectile`, `resolve_due_projectiles` |
| AoE geometry | `aoe_runtime.py` — `build_aoe_profile`, `select_affected_targets` (no hero stat params) |
| Timed buffs/debuffs | `effect_runtime.py` — `apply_supported_effects`, `current_*` |
| DoT | `periodic_runtime.py` — `resolve_due_periodic_ticks` |
| Movement AI | `movement_runtime.py` — `decide_movement`, `in_basic_attack_window` |
| Skill pick | `decision_runtime.py` — `select_best_skill_action`, `_skill_action_score` |
| Interrupts | `interrupt_runtime.py` — `interrupt_reason_for_cast` |
| Targeting | `targeting_runtime.py` — `score_enemy_target`, `select_best_enemy_target` |
| Skill compile | `skill_compiler.py` — cast/cooldown/range from DB + metadata |
| Narrative projection | `result_projection.py` — text for MISS/DODGE/MOVE etc. |
| Client replay | `client/scripts/combat_replay/CombatEventApplier.gd`, `ReplayCombatant3D.gd`, `HeroAnimationController.gd` |

---

## 11. Missing stat links (consolidated)

| Stat / derived | Used in Combat V2? | Notes |
|----------------|------------------|--------|
| Speed / agility | **Partial** | Move speed only; not attack interval, cast time, or projectile speed |
| Stamina | **Partial** | Drives `attack_power`; also resource for skills—not regen model audited in kernel |
| Defense | **Partial** | Flat block on direct hits; feeds `armor_efficiency` at build time |
| Willpower | **Partial** | Enters derived armor/crit resist; no cast-speed hook |
| Vision | **Partial** | Feeds **accuracy** at build; `requires_vision` unused in cast checks |
| Luck | **Indirect** | accuracy / evasion / crit via `derived_stats` |
| Initiative | **No** | Computed but not on snapshot; order is roster order |
| Recovery / trauma (snapshot fields) | **No** | Not read in combat v2 loop |
| Evasion / accuracy | **Yes** | Direct damage only |
| Armor efficiency | **Yes** | Direct damage only |
| Attack interval | **No** stat link | Role table only |

---

## 12. Recommended implementation phases (priority)

**Phase A — Consistency & observability (highest priority, lowest balance risk)**  
1. Document canonical meaning of `facing_deg` and verify Godot `ReplayCombatant3D` mapping against a fixed test fixture.  
2. Emit or log **effective** combat stats at spawn (optional debug event) to validate snapshot → runtime.  
3. Decide policy for **DoT vs mitigation**; either document as intentional “true damage” or route DoT through a reduced form of `resolve_direct_damage`.

**Phase B — Stat hooks that players expect**  
4. **Attack interval:** derive from agility/speed (with floor/ceiling) or allow `SupportedStatModifierKey` extension + effect aliases (`effect_runtime` / `runtime_models`).  
5. **Cast time:** optional haste stat or willpower scaling with hard minimum ticks.  
6. **Projectile speed:** optional `% of skill baseline` from agility or willpower, capped.

**Phase C — Systems depth**  
7. **Initiative or per-tick action budget** using snapshot `initiative` (requires schema + kernel ordering change—high risk).  
8. **Vision / line-of-sight** enforcement using `requires_vision` + geometry (medium complexity).  
9. **Control resilience** stat vs `interrupt_reason_for_cast` / silence behavior (design + code).

**Phase D — Feel / pacing**  
10. Separate **movement_duration_ms** for client interpolation from tick step if smoother motion is desired without changing sim tick.  
11. Retune HP/damage/intervals after A–C so “1v1 length” is measured against intentional TTK targets.

---

## 13. Risks

| Risk | Detail |
|------|--------|
| **Determinism vs RNG field** | Damage uses hash rolls; `SimulationContext.rng` exists but is not the hit roll source—document for anyone adding “rng streams”. |
| **Periodic bypass** | DoT ignoring armor/evasion can invalidate defensive builds and skew telemetry. |
| **Silent control rules** | Only **stun** interrupts active casts; players may expect silence/root to interrupt—behavioral bug risk vs UX. |
| **Minimum damage 1** | `max(1, …)` on hits shrinks value of heavy mitigation. |
| **Replay desync** | If client `tick_rate` ≠ server, animation timing derived from ticks will drift from authoritative `time_ms`. |
| **Facing / 3D convention** | Server `atan2(dz, dx)` vs client `rotation.y` mapping may show subtle model facing errors on some assets. |
| **Projectile frozen target** | Impact coordinates snap at spawn; mobile targets are not re-sampled at impact—can feel “wrong” regardless of stats. |

---

## 14. Summary answers (audit checklist)

| # | Topic | Short answer |
|---|--------|----------------|
| 1 | Movement stats | **Speed + agility** (+ bonuses) → `move_speed_cm_per_tick`; replay preserves **cm/tick** step via same tick clock; duration per move event is **tick wall-clock**, not speed-derived ms. |
| 2 | Attack cadence | **Role-only** `basic_attack_interval_ticks`; **not** agility/speed; min interval 1 tick; no max beyond table. |
| 3 | Hit/defense | **Accuracy/evasion/armor/defense** on **direct** damage; **MISS/DODGE** emitted; periodic damage **skips** that pipeline. |
| 4 | Projectile speed | **Skill metadata only** today; no hero stat modifier; design choice: skill baseline ± optional stat phase. |
| 5 | Cast timing / interrupt | **Metadata + passive delta** only; **stun** interrupts; silence blocks new casts only. |
| 6 | Fight length | HP vs damage/DoT, `max_ticks`, spawn proximity, low avoidance when stats even; **stamina-scaled attack_power** + **min 1 damage** shorten TTK. |
| 7 | Tactics | **Retreat, kite, hold range, reposition** exist; driven by HP/threat/role, not raw stats; still skill/basic loop. |
| 8 | Replay/Godot | **`time_ms` and tick_rate** wired; animations use hint/payload timing; **facing mapping** nontrivial—verify visually. |

---

*End of audit document.*
