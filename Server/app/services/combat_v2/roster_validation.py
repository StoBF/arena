"""Canonical Combat V2 roster validation for snapshot building."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models.battle_room import BattleRoom, BattleRoomMode
from app.database.models.hero import Hero
from app.services.hero_operational_state import fetch_hero_operational_snapshot


@dataclass(frozen=True, slots=True)
class CombatV2RosterValidationIssue:
    """Deterministic validation issue emitted by the Combat V2 roster validator."""

    code: str
    message: str
    hero_id: int | None = None
    room_id: int | None = None


@dataclass(frozen=True, slots=True)
class CombatV2RosterValidationResult:
    """Structured validation result for a Combat V2 room roster."""

    valid: bool
    issues: tuple[CombatV2RosterValidationIssue, ...] = ()

    def error_text(self) -> str:
        if not self.issues:
            return "Combat V2 roster validation failed."
        return "; ".join(issue.message for issue in self.issues)


async def validate_combat_v2_roster(
    session: AsyncSession,
    *,
    room: BattleRoom,
    heroes_by_id: Mapping[int, Hero],
    team_a_user_ids: Sequence[int],
    team_b_user_ids: Sequence[int],
    team_a_hero_ids: Sequence[int],
    team_b_hero_ids: Sequence[int],
) -> CombatV2RosterValidationResult:
    """Return the canonical Combat V2 roster validation result for a room."""

    issues: list[CombatV2RosterValidationIssue] = []
    mode_value = _mode_value(room.mode)
    if mode_value not in {BattleRoomMode.one_v_one.value, BattleRoomMode.five_v_five.value}:
        issues.append(
            CombatV2RosterValidationIssue(
                code="unsupported_battle_mode",
                message=(
                    f"BattleRoom {int(room.id)} uses unsupported battle mode '{mode_value}' "
                    "for Combat V2 snapshot building."
                ),
                room_id=int(room.id),
            )
        )

    if len(team_a_user_ids) != len(team_a_hero_ids):
        issues.append(
            CombatV2RosterValidationIssue(
                code="team_a_slot_mismatch",
                message=(
                    f"BattleRoom {int(room.id)} team A has {len(team_a_user_ids)} user slots but "
                    f"{len(team_a_hero_ids)} hero slots."
                ),
                room_id=int(room.id),
            )
        )
    if len(team_b_user_ids) != len(team_b_hero_ids):
        issues.append(
            CombatV2RosterValidationIssue(
                code="team_b_slot_mismatch",
                message=(
                    f"BattleRoom {int(room.id)} team B has {len(team_b_user_ids)} user slots but "
                    f"{len(team_b_hero_ids)} hero slots."
                ),
                room_id=int(room.id),
            )
        )

    all_hero_ids = [int(hero_id) for hero_id in [*team_a_hero_ids, *team_b_hero_ids]]
    duplicates = sorted({hero_id for hero_id in all_hero_ids if all_hero_ids.count(hero_id) > 1})
    for hero_id in duplicates:
        issues.append(
            CombatV2RosterValidationIssue(
                code="duplicate_hero_in_room",
                message=f"BattleRoom {int(room.id)} contains duplicate hero_id={hero_id} in its roster.",
                hero_id=hero_id,
                room_id=int(room.id),
            )
        )

    assignments = [
        ("a", int(user_id), int(hero_id))
        for user_id, hero_id in zip(team_a_user_ids, team_a_hero_ids)
    ] + [
        ("b", int(user_id), int(hero_id))
        for user_id, hero_id in zip(team_b_user_ids, team_b_hero_ids)
    ]

    for _team_id, expected_user_id, hero_id in sorted(assignments, key=lambda item: (item[2], item[0], item[1])):
        hero = heroes_by_id.get(hero_id)
        if hero is None:
            issues.append(
                CombatV2RosterValidationIssue(
                    code="hero_missing",
                    message=f"BattleRoom {int(room.id)} roster references missing hero_id={hero_id}.",
                    hero_id=hero_id,
                    room_id=int(room.id),
                )
            )
            continue

        if int(getattr(hero, "owner_id", 0) or 0) != expected_user_id:
            issues.append(
                CombatV2RosterValidationIssue(
                    code="hero_ownership_mismatch",
                    message=(
                        f"Hero {hero_id} owner_id={int(getattr(hero, 'owner_id', 0) or 0)} "
                        f"does not match room slot user_id={expected_user_id}."
                    ),
                    hero_id=hero_id,
                    room_id=int(room.id),
                )
            )

        if bool(getattr(hero, "is_deleted", False)):
            issues.append(
                CombatV2RosterValidationIssue(
                    code="hero_deleted",
                    message=f"Hero {hero_id} is deleted and cannot enter Combat V2.",
                    hero_id=hero_id,
                    room_id=int(room.id),
                )
            )

        snapshot = await fetch_hero_operational_snapshot(session, hero_id)
        if snapshot.active_room_id is not None and int(snapshot.active_room_id) != int(room.id):
            issues.append(
                CombatV2RosterValidationIssue(
                    code="hero_assigned_to_other_active_room",
                    message=(
                        f"Hero {hero_id} is already assigned to another tactical room "
                        f"(room {int(snapshot.active_room_id)}, {snapshot.active_room_status})."
                    ),
                    hero_id=hero_id,
                    room_id=int(room.id),
                )
            )

    ordered_issues = tuple(
        sorted(
            issues,
            key=lambda issue: (
                issue.code,
                int(issue.hero_id or 0),
                int(issue.room_id or 0),
                issue.message,
            ),
        )
    )
    return CombatV2RosterValidationResult(valid=not ordered_issues, issues=ordered_issues)


def _mode_value(mode: BattleRoomMode | str) -> str:
    return str(mode.value if hasattr(mode, "value") else mode).strip()


__all__ = [
    "CombatV2RosterValidationIssue",
    "CombatV2RosterValidationResult",
    "validate_combat_v2_roster",
]
