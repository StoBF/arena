# Combat Replay Animation/Arena Verification Checklist

Use this when Godot headless tests are unavailable.

1. Open a backend-backed Combat V2 replay in `res://scenes/debug/CombatReplayScene.tscn`.
2. Confirm the log says the editable arena is active for `Arena_Skirmish_V2.tscn`.
3. Toggle server obstacle debug overlay and verify visual walls/ruins align with obstacle bounds.
4. Confirm MOVE events with `path_waypoints` do not visually cut through blocking walls.
5. Confirm ATTACK makes the attacker play an attack animation and only DAMAGE makes the target play hit reaction.
6. Confirm MISS/DODGE still show attacker windup, without target hit reaction.
7. Confirm SKILL cast start/commit plays cast/release animation.
8. Confirm fireball/projectile visuals travel from `spawn_position` to authoritative `impact_position`, not live target position.
9. Confirm PROJECTILE_BLOCKED impacts before the obstacle and does not damage targets behind it.
10. Confirm DEATH overrides movement/idle/attack and leaves a stable dead visual.
