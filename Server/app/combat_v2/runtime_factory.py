"""Combat V2 runtime object construction helpers."""

from __future__ import annotations

from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.runtime_models import CombatantRuntime, CombatantSnapshot


def _ordered_snapshots(initial_state: InitialBattleState) -> list[CombatantSnapshot]:
    return sorted(
        list(initial_state.participants),
        key=lambda snapshot: (
            snapshot.team_id,
            snapshot.slot_index,
            snapshot.combatant_id,
        ),
    )


class CombatRuntimeFactory:
    """Build mutable runtime combatants from an immutable battle snapshot."""

    @classmethod
    def create_runtime_roster(
        cls,
        initial_state: InitialBattleState,
    ) -> tuple[dict[str, CombatantRuntime], list[str]]:
        """Return deterministic runtime combatants plus their ordered ids."""

        combatants_by_id: dict[str, CombatantRuntime] = {}
        ordered_combatant_ids: list[str] = []

        for snapshot in _ordered_snapshots(initial_state):
            runtime = CombatantRuntime(
                snapshot=snapshot,
                hp=int(snapshot.starting_hp),
                stamina=int(snapshot.starting_stamina),
                position_x_cm=int(snapshot.spawn_x_cm),
                position_z_cm=int(snapshot.spawn_z_cm),
                facing_deg=int(snapshot.spawn_facing_deg),
            )
            combatants_by_id[snapshot.combatant_id] = runtime
            ordered_combatant_ids.append(snapshot.combatant_id)

        return combatants_by_id, ordered_combatant_ids


__all__ = ["CombatRuntimeFactory"]
