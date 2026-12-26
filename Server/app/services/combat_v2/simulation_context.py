"""Mutable Combat V2 simulation state container."""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass, field
from typing import Literal

from app.schemas.combat_v2_events import BattleEvent
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.arena.arena_loader import load_arena_definition
from app.services.combat_v2.arena.arena_runtime import ArenaRuntime
from app.services.combat_v2.event_emitter import BattleEventEmitter
from app.services.combat_v2.perception_runtime import PerceptionRuntime
from app.services.combat_v2.runtime_factory import CombatRuntimeFactory
from app.services.combat_v2.runtime_models import CombatantRuntime, TeamId


SimulationPhase = Literal["ENGAGEMENT", "MID_FIGHT", "FATIGUE", "ENDED"]
WinnerTeam = TeamId | Literal["draw"] | None


@dataclass(slots=True)
class SimulationContext:
    """Mutable deterministic state used by the Combat V2 kernel."""

    battle_uuid: str
    seed_fingerprint: str
    tick_rate: int
    current_tick: int
    current_phase: SimulationPhase
    rng: random.Random
    combatants_by_id: dict[str, CombatantRuntime]
    combatant_id_by_hero_id: dict[int, str]
    ordered_combatant_ids: list[str]
    events: list[BattleEvent] = field(default_factory=list)
    winner_team: WinnerTeam = None
    terminal: bool = False
    end_reason: str | None = None
    emitter: BattleEventEmitter | None = None
    arena_runtime: ArenaRuntime | None = None
    perception_runtime: PerceptionRuntime | None = None

    @classmethod
    def from_initial_state(cls, initial_state: InitialBattleState) -> "SimulationContext":
        """Build a fresh mutable context from an initial snapshot."""

        combatants_by_id, ordered_combatant_ids = CombatRuntimeFactory.create_runtime_roster(initial_state)
        ordered_combatant_ids = sorted(
            ordered_combatant_ids,
            key=lambda cid: (
                -combatants_by_id[cid].snapshot.initiative,
                combatants_by_id[cid].snapshot.team_id,
                combatants_by_id[cid].snapshot.slot_index,
                cid,
            ),
        )
        events: list[BattleEvent] = []
        emitter = BattleEventEmitter(
            battle_uuid=initial_state.battle_uuid,
            tick_rate=initial_state.tick_rate,
            sink=events,
        )
        return cls(
            battle_uuid=initial_state.battle_uuid,
            seed_fingerprint=initial_state.seed_fingerprint,
            tick_rate=int(initial_state.tick_rate),
            current_tick=0,
            current_phase="ENGAGEMENT",
            rng=random.Random(_seed_to_int(initial_state.seed_fingerprint)),
            combatants_by_id=combatants_by_id,
            combatant_id_by_hero_id={
                int(runtime.snapshot.hero_id): runtime.snapshot.combatant_id
                for runtime in combatants_by_id.values()
            },
            ordered_combatant_ids=ordered_combatant_ids,
            events=events,
            emitter=emitter,
            arena_runtime=ArenaRuntime(load_arena_definition(initial_state.arena_id)),
            perception_runtime=PerceptionRuntime(),
        )

    def alive_combatants(self, team_id: TeamId | None = None) -> list[CombatantRuntime]:
        """Return alive combatants in deterministic runtime order."""

        alive: list[CombatantRuntime] = []
        for combatant_id in self.ordered_combatant_ids:
            runtime = self.combatants_by_id[combatant_id]
            if runtime.state == "dead" or runtime.hp <= 0:
                continue
            if team_id is not None and runtime.snapshot.team_id != team_id:
                continue
            alive.append(runtime)
        return alive

    def enemy_team_id(self, team_id: TeamId) -> TeamId:
        """Return the opposing team id."""

        return "b" if team_id == "a" else "a"

    def combatant_for_hero_id(self, hero_id: int | str | None) -> CombatantRuntime | None:
        """Resolve a hero id to the corresponding runtime combatant when present."""

        if hero_id in (None, ""):
            return None
        try:
            normalized_hero_id = int(str(hero_id).strip())
        except (TypeError, ValueError):
            return None
        combatant_id = self.combatant_id_by_hero_id.get(normalized_hero_id)
        if combatant_id is None:
            return None
        return self.combatants_by_id.get(combatant_id)

    def check_terminal_state(self) -> bool:
        """Update terminal state when one or both teams are eliminated."""

        alive_a = self.alive_combatants("a")
        alive_b = self.alive_combatants("b")
        if alive_a and alive_b:
            self.terminal = False
            self.winner_team = None
            self.end_reason = None
            return False

        self.terminal = True
        self.end_reason = self.end_reason or "elimination"
        if alive_a and not alive_b:
            self.winner_team = "a"
        elif alive_b and not alive_a:
            self.winner_team = "b"
        else:
            self.winner_team = "draw"
        return True


def _seed_to_int(seed_fingerprint: str) -> int:
    digest = hashlib.sha256(str(seed_fingerprint).encode("utf-8")).digest()
    return int.from_bytes(digest[:16], byteorder="big", signed=False)


__all__ = ["SimulationContext", "SimulationPhase", "WinnerTeam"]
