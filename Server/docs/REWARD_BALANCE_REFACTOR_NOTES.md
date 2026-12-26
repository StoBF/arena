# Reward Balance Refactor Notes

This note documents the reward/economy paths inspected for the reward balance centralization pass. It is intentionally limited to rewards, reward-like rates, and economy timing knobs. Hero generation, client UI, combat balance, and 3D presentation are out of scope.

# 1. Active Reward Paths

| Reward Path | File | Method | Triggered From | Active / Legacy / Unknown | Notes |
|---|---|---|---|---|---|
| Tactical battle room PvP rewards | `Server/app/services/reward_distributor.py` | `RewardDistributor.distribute_pvp` | `Server/app/routers/battle_room.py` room result write paths | Active | Grants currency, resources, and optional tickets through shared distributor. |
| Combat V2 room-facing rewards | `Server/app/routers/battle_room.py` | `_write_full_authority_compatibility_result` / result persistence flow | Combat V2 full authority room completion | Active | Combat V2 projects a legacy-compatible `BattleResult`; rewards are still handled through room compatibility flow/distributor. |
| Combat V2 result projection | `Server/app/services/combat_v2/result_projection.py` | `project_*` helpers | Combat V2 persistence/result projection | Active, no reward calculation | Does not calculate reward rates directly. |
| Combat V2 reconciliation | `Server/app/services/combat_v2/reconciliation.py` | reconciliation helpers | Combat V2 reconciliation tooling | Active/diagnostic | Uses placeholder reward data; not an authoritative reward rate path. |
| Legacy PvP match drops | `Server/app/services/pvp.py` | `PvpService.run_match` | PvP match route/service | Active legacy | Winner may receive module/recipe stash drops. Drop chances are now centralized in `LEGACY_PVP_REWARDS`. |
| Legacy raid resource/ticket rewards | `Server/app/services/reward_distributor.py` | `RewardDistributor.distribute_raid` | Legacy raid routes/services | Active legacy | Uses tier-scaled currency/resources/ticket chance. Tuned through `RAID_REWARDS` and shared ticket config. |
| Legacy PvE rewards | `Server/app/services/reward_distributor.py` | `RewardDistributor.distribute_pve` | Legacy PvE/dungeon callers if enabled | Unknown/legacy | Code exists and now reads `PVE_REWARDS`; active caller coverage should be verified before balance changes. |
| Legacy raid loot table rewards | `Server/app/services/raid.py` | `RaidService.drop_rewards` | `Server/app/routers/raid.py` reward endpoint | Active legacy | Rolls DB/content loot table row chances. These are content data, not moved to Python config in this phase. |
| Raid boss v2 reward rolls | `Server/app/services/raid_boss/reward_service.py` | `RaidRewardService.distribute` | Raid boss battle completion flow | Active/connected | Boss-specific base chances remain in raid boss catalog/DB. Global caps and contribution multipliers are centralized. |
| Raid boss catalog drop data | `Server/app/services/raid_boss/catalog.py` | `_drop` and template definitions | Raid boss catalog seeding/content | Active content data | Contains per-boss item drop base chances. Kept as content definitions, not global reward config. |
| Raid boss progression / reward-like XP tuning | `Server/app/services/raid_boss/battle_service.py` | `_compute_boss_xp`, `_apply_progression`, `_compute_contributions` | Raid boss simulation completion | Active/connected | XP/progression/contribution tuning now reads `RAID_BOSS_PROGRESSION`. |
| Craft mutation | `Server/app/services/craft.py` | `CraftService.finish_craft` | Craft finish endpoint/service | Active | Mutation chance now reads `CRAFT_REWARD_RATES`. |
| Disenchant return | `Server/app/services/craft.py` | `CraftService.disenchant_item` | Disenchant endpoint/service | Active | Return rate now reads `CRAFT_REWARD_RATES`. |
| Item auction duration cap | `Server/app/services/auction.py` | `AuctionService.create_auction` | Item auction creation | Active economy | Duration cap now reads `AUCTION_ECONOMY`. |
| Hero auction duration cap | `Server/app/services/auction_lot.py` | `AuctionLotService.create_auction_lot` | Hero auction creation | Active economy | Duration cap now reads `AUCTION_ECONOMY`. |

# 2. Hardcoded Reward Values

| Category | File | Constant/Method | Current Value | Should Move To Config? | Risk |
|---|---|---|---|---|---|
| Tactical PvP base currency | `Server/app/services/reward_distributor.py` | `_build_reward` | `50` | Yes, moved to `TACTICAL_PVP_REWARDS.base_currency_per_player` | High balance impact. |
| Tactical PvP win/loss/draw multipliers | `Server/app/services/reward_distributor.py` | `distribute_pvp`, `distribute_live_battle` | win `3.0`, loss `0.5`, draw `1.2` | Yes, moved to `TACTICAL_PVP_REWARDS.outcome_multiplier` | High balance impact. |
| Winner extra resource rolls | `Server/app/services/reward_distributor.py` | PvP/live battle bonus rolls | `2` | Yes, moved to `TACTICAL_PVP_REWARDS.winner_extra_rolls` | Medium. |
| PvP resource roll counts | `Server/app/services/reward_distributor.py` | PvP roll table | basic `4`, structural `2`, energetic `1`, bio `1` | Yes, moved to `TACTICAL_PVP_REWARDS.resource_rolls` | Medium. |
| Shared resource drop chances | `Server/app/services/reward_distributor.py` | `_build_reward` category chances | basic `0.70`, structural `0.45`, energetic `0.25`, bio `0.20`, raid_rare `0.08`, intermediate `0.0` | Yes, moved to `TACTICAL_PVP_REWARDS.drop_chance` | High economy impact. |
| Ticket chance | `Server/app/services/reward_distributor.py` | `_ticket_chance` | base `0.25`, tier bonus `0.05`, max `0.70` | Yes, moved to `TACTICAL_PVP_REWARDS.ticket` | Medium/high. |
| Contribution scaling | `Server/app/services/reward_distributor.py` | `_contribution_factor` | base `0.85`, scale `0.30`, clamp `0.70..1.40` | Yes, moved to `TACTICAL_PVP_REWARDS.contribution` | Medium. |
| Contribution score weights | `Server/app/services/reward_distributor.py` | `_contribution_factor` | damage `1.0`, kill `50.0`, control second `5.0` | Yes, moved to `TACTICAL_PVP_REWARDS.contribution` | Medium. |
| Legacy raid currency scaling | `Server/app/services/reward_distributor.py` | `distribute_raid` | success `3.0 + tier * 0.5`, failure `0.5` | Yes, moved to `RAID_REWARDS` | Medium. |
| Legacy raid extra rolls | `Server/app/services/reward_distributor.py` | `distribute_raid` | `boss_tier` | Yes, moved to `RAID_REWARDS.extra_rolls_per_tier` | Medium. |
| Legacy PvE currency scaling | `Server/app/services/reward_distributor.py` | `distribute_pve` | success `1.5 + difficulty * 0.3`, failure `0.5` | Yes, moved to `PVE_REWARDS` | Medium. |
| Legacy PvE extra rolls | `Server/app/services/reward_distributor.py` | `distribute_pve` | `difficulty // 2` | Yes, moved to `PVE_REWARDS.extra_rolls_per_two_difficulty` | Low/medium. |
| Legacy PvP module drop | `Server/app/services/pvp.py` | `MODULE_DROP_CHANCE` | `0.10` | Yes, moved to `LEGACY_PVP_REWARDS` | Medium. |
| Legacy PvP recipe drop | `Server/app/services/pvp.py` | `RECIPE_DROP_CHANCE` | `0.02` | Yes, moved to `LEGACY_PVP_REWARDS` | Medium. |
| Raid boss adjusted drop cap | `Server/app/services/raid_boss/reward_service.py` | `_adjusted_chance` | `1.0` | Yes, moved to `RAID_BOSS_REWARDS` | Low. |
| Raid boss personal contribution multiplier | `Server/app/services/raid_boss/reward_service.py` | personal drop roll | scale `0.5`, max `1.5` | Yes, moved to `RAID_BOSS_REWARDS` | Medium. |
| Raid boss XP/progression constants | `Server/app/services/raid_boss/battle_service.py` | `_compute_boss_xp`, `_apply_progression` | multiple XP, clamp, mutation, and contribution constants | Yes, moved to `RAID_BOSS_PROGRESSION` | Medium/high. |
| Craft mutation chance | `Server/app/services/craft.py` | `MUTATION_CHANCE` | `0.005` | Yes, moved to `CRAFT_REWARD_RATES` | Medium. |
| Disenchant return rate | `Server/app/services/craft.py` | `DISENCHANT_RETURN_RATE` | `0.5` | Yes, moved to `CRAFT_REWARD_RATES` | Medium. |
| Craft grade caps | `Server/app/services/craft.py` | `EPIC_CRAFT_GRADE`, `LEGENDARY_CRAFT_GRADE` | `4`, `5` | Yes, moved to `CRAFT_REWARD_RATES` | Low/medium. |
| Auction duration cap | `Server/app/services/auction.py`, `Server/app/services/auction_lot.py` | local `MAX_AUCTION_DURATION_HOURS` | `24` | Yes, moved to `AUCTION_ECONOMY` | Low/medium economy impact. |
| Legacy raid loot table row chances | `Server/app/services/raid.py` / DB content | `d.chance` | Data-driven DB values | No for this phase | Should remain content/DB driven unless a separate loot table editor/config phase is planned. |
| Raid boss catalog base chances | `Server/app/services/raid_boss/catalog.py` | `_drop(... base_chance=...)` | boss-specific content values | Not moved in this phase | These are catalog/content definitions, not global economy constants. |

# 3. Chosen Central Config Design

The canonical reward/economy balance source for this phase is:

`Server/app/core/reward_config.py`

This is intentionally a Python module, not a database table or YAML migration. The goal is a safe first centralization pass:

- No public API response shapes changed.
- No database schema changed.
- No Alembic migration is required.
- Existing services still own persistence and transaction behavior.
- Legacy paths remain callable and are marked rather than removed.
- Boss-specific catalog drop entries remain content definitions in catalog/DB.

Config groups:

- `TACTICAL_PVP_REWARDS`: tactical room PvP/live-battle currency, outcome multipliers, resource roll counts, resource chances, ticket chances, contribution scoring.
- `RAID_REWARDS`: legacy raid resource/currency scaling.
- `PVE_REWARDS`: legacy PvE/dungeon scaling.
- `LEGACY_PVP_REWARDS`: legacy PvP module/recipe drop chances.
- `RAID_BOSS_REWARDS`: raid boss reward cap and personal contribution multiplier.
- `RAID_BOSS_PROGRESSION`: raid boss XP/progression/contribution tuning.
- `CRAFT_REWARD_RATES`: craft mutation, disenchant return, and grade caps.
- `AUCTION_ECONOMY`: auction duration cap.

Next recommended phase: add deterministic reward-roll tests with a seeded random source if the project decides to make reward rolls reproducible. This phase preserves the existing random behavior and only centralizes constants.
