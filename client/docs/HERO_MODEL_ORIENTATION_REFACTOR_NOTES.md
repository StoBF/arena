# Hero Model Orientation Refactor Notes

This note covers only Godot client hero model orientation. Server combat, replay coordinates, balance, rewards, drops, API routes, and database schema are out of scope.

# 1. Current Orientation Map

| Context | File | Method/Node | Current Orientation Logic | Problem |
|---|---|---|---|---|
| Shared Hero3D root | `client/scripts/presentation/Hero3D.gd` | `set_facing_deg()`, `face_world_position()` | Uses shared `HeroModelOrientation` yaw math to rotate the `Hero3D` root toward a direction or world target. | Previously duplicated `atan2` math directly in this script. |
| Imported model correction | `client/scripts/presentation/Hero3D.gd` | `_refresh_visual_forward_offset()` / `ModelPivot` | Applies `visual_forward_offset_deg` through `HeroModelOrientation.apply_model_forward_correction()`. | This is now the only imported-model forward correction point. |
| Hero3D scene default | `client/scenes/presentation/Hero3D.tscn` | `Hero3D.visual_forward_offset_deg` | Scene now explicitly sets `visual_forward_offset_deg = 180.0`, matching the script default. | Previously overrode the script default with `0.0`. |
| Hero3D model holder | `client/scenes/presentation/Hero3D.tscn` | `ModelHolder` | `ModelHolder` now has identity transform; model correction lives in `ModelPivot`. | Previously had a hidden yaw-like transform, creating a second correction layer. |
| Replay visual root | `client/scripts/combat_replay/ReplayCombatant3D.gd` | `_model_holder` / `_apply_facing()` | Rotates replay visual holder toward movement/target using `HeroModelOrientation.face_world_direction()`. | Previously had local yaw math separate from `Hero3D`. |
| Replay movement facing | `client/scripts/combat_replay/ReplayCombatant3D.gd` | `move_to_world_position()`, `move_along_world_path()`, `_render_position_on_path()` | Computes server X/Z movement direction in cm, stores `facing_deg`, then `_apply_facing()` uses shared yaw math. | Direction source remains unchanged; only yaw conversion is centralized. |
| Replay attack facing | `client/scripts/combat_replay/CombatEventApplier.gd` | `_face_target_if_known()` | Calls `ReplayCombatant.face_world_position()`, which forwards to `ReplayCombatant3D.face_world_position()`. | Works through replay combatant wrapper; orientation math now ends in shared helper. |
| PlayerHub preview | `client/scenes/hub/PlayerHubScene.gd` | `_load_hero_model()` | Instantiates `Hero3D`, configures it, then calls `set_preview_pose()`. | Previously relied on whatever transform the scene happened to have. |
| HeroScene preview | `client/scenes/hero/HeroScene.gd` | `_load_hero_model()` | Instantiates `Hero3D`, configures it, then calls `set_preview_pose()`. | Previously duplicated preview setup without explicit showcase pose. |
| Warehouse preview | `client/scenes/warehouse/WarehouseScene.gd` | `_render_hero_model()` | Instantiates `Hero3D`, configures it, then calls `set_preview_pose()`. | Previously relied on default scene transform. |
| Arena room preview | `client/scenes/arena/ArenaScene.gd` | `_create_card_hero_preview()`, `_set_card_hero()` | Instantiates/configures `Hero3D` and calls `set_preview_pose()`. | Previously arena preview could differ from cabinet/profile previews. |
| Preview cameras | `PlayerHubScene.gd`, `HeroScene.gd`, `WarehouseScene.gd`, `ArenaScene.gd` | `_setup_preview()` / generated preview cameras | Cameras still look at the model center. | Camera framing is not changed in this pass. |

# 2. Confirmed Root Cause

Confirmed by code:

- Godot 3D convention is `-Z` forward for yaw `0`; `HeroModelOrientation.yaw_for_world_direction()` now uses that convention.
- `Hero3D.gd` had `visual_forward_offset_deg = 180.0`.
- `Hero3D.tscn` previously overrode `visual_forward_offset_deg` to `0.0`.
- `Hero3D.tscn` previously had a non-identity `ModelHolder` transform, so the model could receive hidden scene-level rotation in addition to script-level correction.
- `ReplayCombatant3D.gd` had its own yaw conversion and also passed `model_forward_yaw_offset_deg` into `Hero3D`, making replay orientation independent from UI preview orientation.
- PlayerHub, HeroScene, Warehouse, and Arena card previews instantiated `Hero3D` and played idle without explicitly setting a showcase pose.

Likely based on code:

- The backwards/sideways movement came from inconsistent combinations of `ModelHolder` transform, `ModelPivot` correction, and replay holder facing.
- Preview mismatch came from relying on default scene transforms instead of an explicit preview pose.
- Server replay coordinate conversion is less likely to be the cause because `ReplayArenaController.server_cm_to_world_position()` consistently maps server X/Z cm to Godot X/Z meters.

Needs manual scene/model inspection:

- The actual forward axis of every imported GLB/FBX under `client/3d_models/Character/`.
- Whether individual action animation scenes share the same model forward axis.
- Whether any imported animation contains root motion or root rotation that visually fights the parent orientation.
- Whether `180.0` is the best visual correction for final art. It is now a single exported value to tune in `Hero3D.tscn`.

# 3. Target Design

The target design is now:

- `client/scripts/presentation/HeroModelOrientation.gd` is the single helper for flat direction normalization, Godot yaw conversion, facing a world direction/position, applying imported-model correction, and setting preview pose.
- `Hero3D` owns imported-model forward correction through `ModelPivot` and `visual_forward_offset_deg`.
- `Hero3D.tscn` no longer hides orientation correction inside `ModelHolder`; the holder is identity.
- `ReplayCombatant3D` rotates only its replay visual holder toward movement/target using shared yaw math.
- Preview scenes explicitly call `Hero3D.set_preview_pose()` so cabinet/profile/warehouse/arena previews face consistently.
- If future models have different import axes, tune `visual_forward_offset_deg` per `Hero3D` prefab/instance rather than adding new yaw math in preview or replay scripts.
