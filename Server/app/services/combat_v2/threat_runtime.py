"""Deterministic Combat V2 local threat helpers."""

from __future__ import annotations

from app.services.combat_v2.runtime_models import CombatantRuntime
from app.services.combat_v2.simulation_context import SimulationContext


def record_damage_threat(
    *,
    source: CombatantRuntime,
    target: CombatantRuntime,
    amount: int,
) -> None:
    """Accumulate local threat on the damaged target.

    MVP policy:
    - threat is local to the damaged combatant
    - threat only increases from enemy damage
    - no decay is applied in this phase
    """

    if source.snapshot.team_id == target.snapshot.team_id:
        return
    increment = max(0, int(amount))
    if increment <= 0:
        return
    target.threat_from_combatant_id[source.snapshot.combatant_id] = (
        int(target.threat_from_combatant_id.get(source.snapshot.combatant_id, 0))
        + increment
    )


def threat_against_combatant(
    *,
    target: CombatantRuntime,
    source_combatant_id: str | None,
) -> int:
    """Return the accumulated local threat a source has on the target."""

    if source_combatant_id in (None, ""):
        return 0
    return int(target.threat_from_combatant_id.get(source_combatant_id, 0))


def total_threat_against_team(
    *,
    context: SimulationContext,
    defended_team_id: str,
    source_combatant_id: str | None,
) -> int:
    """Return the total accumulated threat a source has across one team."""

    if source_combatant_id in (None, ""):
        return 0
    return sum(
        threat_against_combatant(
            target=combatant,
            source_combatant_id=source_combatant_id,
        )
        for combatant in context.alive_combatants(defended_team_id)  # type: ignore[arg-type]
    )


__all__ = [
    "record_damage_threat",
    "threat_against_combatant",
    "total_threat_against_team",
]
