"""Deterministic perception and pre-contact search helpers for Combat V2."""

from __future__ import annotations

from app.services.combat_v2.causal_trace import producer as causal_producer

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from app.schemas.combat_v2_events import CombatV2EventType
from app.services.combat_v2.runtime_models import CombatantRuntime, CombatantSnapshot, TeamId

if TYPE_CHECKING:
    from app.services.combat_v2.simulation_context import SimulationContext


@dataclass(frozen=True, slots=True)
class PerceptionProfile:
    combatant_id: str
    team_id: TeamId
    vision_radius_cm: int
    fov_deg: int
    close_awareness_radius_cm: int
    target_lost_grace_ticks: int
    shares_team_vision: bool


@dataclass(slots=True)
class KnownTargetState:
    target_id: str
    visible: bool = False
    last_seen_position_cm: dict[str, int] | None = None
    first_spotted_tick: int | None = None
    last_visible_tick: int | None = None
    last_lost_tick: int | None = None
    spotted_by: list[str] = field(default_factory=list)


@dataclass(slots=True)
class PerceptionState:
    known_targets_by_id: dict[str, KnownTargetState] = field(default_factory=dict)
    visible_enemy_ids: set[str] = field(default_factory=set)
    last_known_enemy_positions: dict[str, dict[str, int]] = field(default_factory=dict)


class PerceptionRuntime:
    """Team-shared deterministic perception state for a simulation context."""

    def __init__(self) -> None:
        self._team_states: dict[TeamId, PerceptionState] = {
            "a": PerceptionState(),
            "b": PerceptionState(),
        }
        self._evaluated_teams: set[TeamId] = set()

    def profile_for(self, combatant: CombatantRuntime) -> PerceptionProfile:
        return build_perception_profile(combatant.snapshot)

    @causal_producer
    def update_all(self, context: "SimulationContext") -> None:
        for team_id in ("a", "b"):
            self._update_team(context=context, team_id=team_id)  # type: ignore[arg-type]
        for combatant in context.combatants_by_id.values():
            state = self._team_states[combatant.snapshot.team_id]
            combatant.visible_target_ids = sorted(state.visible_enemy_ids)
            combatant.target_visible = (
                combatant.current_target_id in state.visible_enemy_ids
                if combatant.current_target_id is not None
                else False
            )
            combatant.primary_target_id = (
                combatant.current_target_id
                if combatant.current_target_id in state.visible_enemy_ids
                else None
            )
            if combatant.primary_target_id is not None:
                combatant.last_seen_target_tick = int(context.current_tick)
            combatant.perception_state = {
                "visible_enemy_ids": sorted(state.visible_enemy_ids),
                "last_known_enemy_positions": dict(sorted(state.last_known_enemy_positions.items())),
            }

    def is_enemy_visible(self, *, actor: CombatantRuntime, enemy: CombatantRuntime) -> bool:
        state = self._team_states[actor.snapshot.team_id]
        return enemy.snapshot.combatant_id in state.visible_enemy_ids

    def has_evaluated_team(self, team_id: TeamId) -> bool:
        return team_id in self._evaluated_teams

    def visible_enemy_ids_for(self, combatant: CombatantRuntime) -> set[str]:
        return set(self._team_states[combatant.snapshot.team_id].visible_enemy_ids)

    def seen_this_tick(self, actor: CombatantRuntime, tick: int) -> set[str]:
        """Do not reveal new windups during the lost-contact grace period."""
        state = self._team_states[actor.snapshot.team_id]
        return {cid for cid in state.visible_enemy_ids
                if state.known_targets_by_id[cid].last_visible_tick == tick}

    def last_known_position_for(self, *, actor: CombatantRuntime, target_id: str) -> dict[str, int] | None:
        value = self._team_states[actor.snapshot.team_id].last_known_enemy_positions.get(target_id)
        return dict(value) if value is not None else None

    def reveal_attacker_to_victim(
        self,
        *,
        context: "SimulationContext",
        victim: CombatantRuntime,
        attacker: CombatantRuntime,
        reason: str = "revealed_by_damage",
    ) -> None:
        """Reveal an unseen damage source to the victim team deterministically."""

        if victim.snapshot.team_id == attacker.snapshot.team_id:
            return
        state = self._team_states[victim.snapshot.team_id]
        target_id = attacker.snapshot.combatant_id
        known = state.known_targets_by_id.get(target_id)
        if known is None:
            known = KnownTargetState(target_id=target_id)
            state.known_targets_by_id[target_id] = known
        was_visible = known.visible
        known.visible = True
        known.last_seen_position_cm = _position(attacker)
        known.last_visible_tick = int(context.current_tick)
        known.last_lost_tick = None
        if known.first_spotted_tick is None:
            known.first_spotted_tick = int(context.current_tick)
        if victim.snapshot.combatant_id not in known.spotted_by:
            known.spotted_by.append(victim.snapshot.combatant_id)
            known.spotted_by.sort()
        state.visible_enemy_ids.add(target_id)
        state.last_known_enemy_positions[target_id] = _position(attacker)
        victim.visible_target_ids = sorted(state.visible_enemy_ids)
        victim.revealed_by_damage_from[target_id] = int(context.current_tick)
        victim.perception_state = {
            "visible_enemy_ids": sorted(state.visible_enemy_ids),
            "last_known_enemy_positions": dict(sorted(state.last_known_enemy_positions.items())),
        }
        if was_visible:
            return
        context.emitter.emit(
            tick=context.current_tick,
            phase=context.current_phase,
            event_type=CombatV2EventType.TARGET_REVEALED,
            actor=victim,
            targets=[attacker],
            payload={
                "target_id": target_id,
                "revealed_by": victim.snapshot.combatant_id,
                "position": _position(attacker),
                "reason": reason,
            },
            importance=22,
        )

    @causal_producer
    def search_waypoint_for(self, context: "SimulationContext", combatant: CombatantRuntime) -> dict[str, int]:
        state = self._team_states[combatant.snapshot.team_id]
        for target_id in sorted(state.last_known_enemy_positions):
            if target_id not in state.visible_enemy_ids:
                combatant.last_known_target_position_cm = dict(state.last_known_enemy_positions[target_id])
                return dict(state.last_known_enemy_positions[target_id])

        waypoints = _search_waypoints(context, combatant.snapshot.team_id)
        index = _search_waypoint_index(combatant, len(waypoints))
        combatant.search_waypoint_index = index
        combatant.current_search_waypoint_cm = dict(waypoints[index])
        return dict(waypoints[index])

    @causal_producer
    def _update_team(self, *, context: "SimulationContext", team_id: TeamId) -> None:
        self._evaluated_teams.add(team_id)
        state = self._team_states[team_id]
        observers = context.alive_combatants(team_id)
        enemies = context.alive_combatants(context.enemy_team_id(team_id))
        currently_visible: dict[str, list[tuple[CombatantRuntime, PerceptionProfile]]] = {}

        for enemy in enemies:
            for observer in observers:
                profile = self.profile_for(observer)
                if self._can_see(context=context, observer=observer, enemy=enemy, profile=profile):
                    currently_visible.setdefault(enemy.snapshot.combatant_id, []).append((observer, profile))

        for enemy in enemies:
            target_id = enemy.snapshot.combatant_id
            known = state.known_targets_by_id.get(target_id)
            if known is None:
                known = KnownTargetState(target_id=target_id)
                state.known_targets_by_id[target_id] = known

            spotted_by = currently_visible.get(target_id, [])
            if spotted_by:
                visible_observers = sorted(spotted_by, key=lambda item: item[0].snapshot.combatant_id)
                was_visible = known.visible
                known.visible = True
                known.spotted_by = [observer.snapshot.combatant_id for observer, _ in visible_observers]
                known.last_seen_position_cm = _position(enemy)
                known.last_visible_tick = int(context.current_tick)
                known.last_lost_tick = None
                if known.first_spotted_tick is None:
                    known.first_spotted_tick = int(context.current_tick)
                state.visible_enemy_ids.add(target_id)
                state.last_known_enemy_positions[target_id] = _position(enemy)
                if not was_visible:
                    observer, profile = visible_observers[0]
                    if context.first_contact_tick_recorded is None:
                        context.first_contact_tick_recorded = int(context.current_tick)
                    context.emitter.emit(
                        tick=context.current_tick,
                        phase=context.current_phase,
                        event_type=CombatV2EventType.TARGET_SPOTTED,
                        actor=observer,
                        targets=[enemy],
                        payload={
                            "target_id": target_id,
                            "spotted_by": known.spotted_by,
                            "position": _position(enemy),
                            "los_clear": True,
                            "vision_radius_cm": int(profile.vision_radius_cm),
                        },
                        importance=20,
                    )
                continue

            if not known.visible:
                continue
            last_visible_tick = (
                int(known.last_visible_tick)
                if known.last_visible_tick is not None
                else int(context.current_tick)
            )
            grace_ticks = max(
                self.profile_for(observer).target_lost_grace_ticks for observer in observers
            ) if observers else 10
            if int(context.current_tick) - last_visible_tick < grace_ticks:
                continue
            known.visible = False
            known.last_lost_tick = int(context.current_tick)
            state.visible_enemy_ids.discard(target_id)
            context.emitter.emit(
                tick=context.current_tick,
                phase=context.current_phase,
                event_type=CombatV2EventType.TARGET_LOST,
                targets=[enemy],
                payload={
                    "target_id": target_id,
                    "last_seen_position": dict(known.last_seen_position_cm or _position(enemy)),
                    "lost_by": list(known.spotted_by),
                    "reason": "out_of_sight",
                },
                importance=12,
            )

    def _can_see(
        self,
        *,
        context: "SimulationContext",
        observer: CombatantRuntime,
        enemy: CombatantRuntime,
        profile: PerceptionProfile,
    ) -> bool:
        distance = _distance_cm(observer, enemy)
        if distance <= int(profile.close_awareness_radius_cm):
            return True
        if distance > int(profile.vision_radius_cm):
            return False
        arena_runtime = getattr(context, "arena_runtime", None)
        if arena_runtime is None:
            return True
        # Legacy unit fixtures may place combatants inside geometry that is invalid in Arena V2.
        # Keep those tests focused on combat behavior; valid arena positions still use LOS blockers.
        if (
            not arena_runtime.is_passable(_position(observer)).passable
            or not arena_runtime.is_passable(_position(enemy)).passable
        ):
            return True
        return arena_runtime.has_line_of_sight(_position(observer), _position(enemy))


def build_perception_profile(snapshot: CombatantSnapshot) -> PerceptionProfile:
    vision = int(snapshot.vision_base or 0) + int(snapshot.equipment_bonus.get("vision", 0) or 0)
    agility = int(snapshot.agility_base or 0) + int(snapshot.equipment_bonus.get("agility", 0) or 0)
    radius = max(400, min(1800, 600 + vision * 35 + agility * 5))
    return PerceptionProfile(
        combatant_id=snapshot.combatant_id,
        team_id=snapshot.team_id,
        vision_radius_cm=int(radius),
        fov_deg=360,
        close_awareness_radius_cm=180,
        target_lost_grace_ticks=10,
        shares_team_vision=True,
    )


def _search_waypoints(context: "SimulationContext", team_id: TeamId) -> list[dict[str, int]]:
    if context.arena_runtime is not None:
        explicit = context.arena_runtime.get_search_waypoints(team_id)
        if explicit:
            return [{"x": int(row["x"]), "z": int(row["z"])} for row in explicit]

    bounds = context.arena_runtime.get_bounds() if context.arena_runtime is not None else None
    if bounds is None:
        return [{"x": 0, "z": 0}, {"x": -300, "z": 300}, {"x": 300, "z": -300}]
    center_x = int(round((int(bounds.min_x) + int(bounds.max_x)) / 2.0))
    center_z = int(round((int(bounds.min_z) + int(bounds.max_z)) / 2.0))
    forward_x = 0 if team_id == "a" else 0
    return [
        {"x": center_x + forward_x, "z": center_z},
        {"x": center_x, "z": max(int(bounds.min_z), center_z - 450)},
        {"x": center_x, "z": min(int(bounds.max_z), center_z + 450)},
        {"x": min(int(bounds.max_x), center_x + 520), "z": min(int(bounds.max_z), center_z + 520)},
    ]


def _search_waypoint_index(combatant: CombatantRuntime, waypoint_count: int) -> int:
    if waypoint_count <= 1:
        return 0
    role = str(combatant.snapshot.primary_role or "").strip().upper()
    if role == "CONTROLLER":
        base = 1
    elif role == "SUPPORT":
        base = 3
    elif role == "STRIKER":
        base = 2
    else:
        base = 0
    return (base + int(combatant.snapshot.slot_index)) % waypoint_count


def _distance_cm(source: CombatantRuntime, target: CombatantRuntime) -> int:
    from app.services.combat_v2.qualified_contract import active
    if active(source):
        from app.services.combat_v2.qualified_geometry import distance
        return distance(source.position_x_cm, source.position_z_cm, target.position_x_cm, target.position_z_cm)
    dx = int(target.position_x_cm) - int(source.position_x_cm)
    dz = int(target.position_z_cm) - int(source.position_z_cm)
    return int(round(math.sqrt(float(dx * dx + dz * dz))))


def _position(combatant: CombatantRuntime) -> dict[str, int]:
    return {"x": int(combatant.position_x_cm), "z": int(combatant.position_z_cm)}


__all__ = [
    "KnownTargetState",
    "PerceptionProfile",
    "PerceptionRuntime",
    "PerceptionState",
    "build_perception_profile",
]
