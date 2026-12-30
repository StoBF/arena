"""Combat V2 authoritative battle-start snapshot builder."""

from __future__ import annotations

import hashlib
import json
import copy
from dataclasses import dataclass
from typing import Any, Iterable, Mapping
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from app.database.models.battle_room import (
    BattleRoom,
    BattleRoomMode,
    BattleRoomStatus,
    HeroOrder,
)
from app.database.models.hero import Hero, HeroSkill
from app.database.models.models import Equipment
from app.database.models.perk import HeroPerk
from app.domain.tactical_planning import normalize_ally_directive
from app.core.config import settings
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.arena.arena_loader import load_arena_definition
from app.services.combat_v2.arena.arena_runtime import ArenaRuntime
from app.services.combat_v2.hero_combat_input import (
    ORDER_FIELDS, PVP_LEGACY, PvpProjectionContext, SpawnInput,
    capture_hero_combat_input, capture_record, freeze,
)
from app.services.combat_v2.hero_combat_resolver import (
    CombatSnapshotBuildError, LegacyPvpProjection, resolve_hero_combat,
)
from app.services.combat_v2.roster_validation import validate_combat_v2_roster
from app.services.combat_v2.runtime_models import CombatantSnapshot, TeamId
from app.services.combat_v2.anatomy_policy import ZONES
from app.services.hero_pair_trust import load_trust_map_for_hero_ids


COMBAT_V2_DEFAULT_ARENA_ID = "arena_skirmish_v2"
COMBAT_V2_DEFAULT_TICK_RATE = 10
COMBAT_V2_SIM_VERSION = "combat_v2_phase1"
MODE_ARENA_IDS = {"one_v_one": "signal_ring_v1", "five_v_five": "relay_station_v1"}

_TEAM_IDS: tuple[TeamId, TeamId] = ("a", "b")


def _traversal_capabilities(arena_id: str, mode: str) -> list[str]:
    if settings.COMBAT_V2_ARENA_TRAVERSAL_ENABLED and arena_id == "signal_ring_v1" and mode == "one_v_one":
        return ["arena_traversal_v1"]
    return []


def _directive_for_deterministic_checksum(directive: Mapping[str, Any]) -> dict[str, Any]:
    """Exclude non-semantic governance clock fields from deterministic seed material."""
    normalized = copy.deepcopy(dict(directive))
    meta = normalized.get("meta")
    if isinstance(meta, dict):
        for key in tuple(meta):
            if str(key).endswith("_at"):
                meta.pop(key, None)
    return normalized


@dataclass(frozen=True, slots=True)
class _SpawnAssignment:
    """Deterministic spawn point for one combatant slot."""

    x_cm: int
    z_cm: int
    facing_deg: int


class CombatSnapshotBuilder(LegacyPvpProjection):
    """Build immutable Combat V2 initial-state payloads from tactical rooms."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        arena_id: str | None = None,
        tick_rate: int = COMBAT_V2_DEFAULT_TICK_RATE,
        sim_version: str = COMBAT_V2_SIM_VERSION,
    ) -> None:
        self.session = session
        self.profile_heroes: dict[int, Hero] = {}
        self._explicit_arena_id = arena_id
        self._set_arena(arena_id or COMBAT_V2_DEFAULT_ARENA_ID)
        self.tick_rate = tick_rate
        self.sim_version = sim_version

    def _set_arena(self, arena_id: str) -> None:
        arena_definition = load_arena_definition(arena_id)
        self.arena_id = arena_definition.arena_id
        self.arena_version = int(arena_definition.arena_version)
        self.arena_checksum = str(arena_definition.checksum)
        self.arena_runtime = ArenaRuntime(arena_definition)

    async def build_room_battle_snapshot(self, room_id: int) -> InitialBattleState:
        """Build the authoritative Combat V2 initial state for a tactical room."""

        room = await self._load_room(room_id)
        if self._explicit_arena_id is None:
            arena_id = MODE_ARENA_IDS.get(self._mode_value(room.mode))
            if arena_id is None:
                raise CombatSnapshotBuildError(f"No arena configured for PvP mode {self._mode_value(room.mode)!r}.")
            self._set_arena(arena_id)
        team_a_user_ids, team_b_user_ids, team_a_hero_ids, team_b_hero_ids = self._validate_room(room)
        all_hero_ids = [*team_a_hero_ids, *team_b_hero_ids]
        heroes_by_id = await self._load_roster_heroes(all_hero_ids)
        # Used only by the admission owner to build the private read model
        # from this exact load (never a second read of mutable catalog rows).
        self.profile_heroes = heroes_by_id
        await self._validate_roster_operational_state(
            room=room,
            heroes_by_id=heroes_by_id,
            team_a_user_ids=team_a_user_ids,
            team_b_user_ids=team_b_user_ids,
            team_a_hero_ids=team_a_hero_ids,
            team_b_hero_ids=team_b_hero_ids,
        )
        trust_map = await load_trust_map_for_hero_ids(self.session, all_hero_ids)
        orders_by_hero_id = self._index_orders(room.orders or [], allowed_hero_ids=set(all_hero_ids))
        team_directives = self._normalize_team_directives(room)
        build_warnings: list[str] = []

        combatant_id_by_hero_id = self._assign_combatant_ids(
            team_a_hero_ids=team_a_hero_ids,
            team_b_hero_ids=team_b_hero_ids,
        )

        participants: list[CombatantSnapshot] = []
        for team_id, hero_ids, user_ids in (
            ("a", team_a_hero_ids, team_a_user_ids),
            ("b", team_b_hero_ids, team_b_user_ids),
        ):
            for slot_index, hero_id in enumerate(hero_ids):
                hero = heroes_by_id.get(hero_id)
                if hero is None:
                    raise CombatSnapshotBuildError(
                        f"Hero {hero_id} is missing from the eager-loaded roster query."
                    )
                aligned_repeats = len(set(user_ids)) != len(user_ids)
                allowed_user_ids = [user_ids[slot_index]] if aligned_repeats else user_ids
                if int(hero.owner_id) not in allowed_user_ids:
                    raise CombatSnapshotBuildError(
                        f"Hero {hero_id} owner_id={hero.owner_id} is not a member of team {team_id}."
                    )

                participant = self._build_participant_snapshot(
                    room=room,
                    hero=hero,
                    team_id=team_id,
                    slot_index=slot_index,
                    team_hero_ids=hero_ids,
                    order=orders_by_hero_id.get(hero_id),
                    team_directive=team_directives[team_id],
                    trust_map=trust_map,
                    combatant_id_by_hero_id=combatant_id_by_hero_id,
                    build_warnings=build_warnings,
                )
                participants.append(participant)

        required_capabilities = _traversal_capabilities(self.arena_id, self._mode_value(room.mode))
        checksum = self._generate_snapshot_checksum(
            required_capabilities=required_capabilities,
            room_id=room.id,
            mode=self._mode_value(room.mode),
            arena_id=self.arena_id,
            arena_version=self.arena_version,
            arena_checksum=self.arena_checksum,
            tick_rate=self.tick_rate,
            sim_version=self.sim_version,
            team_directives=team_directives,
            participants=participants,
        )
        seed_fingerprint = self._generate_seed_fingerprint(
            room_id=room.id,
            snapshot_checksum=checksum,
            sim_version=self.sim_version,
        )
        battle_uuid = self._generate_battle_uuid(
            room_id=room.id,
            snapshot_checksum=checksum,
            seed_fingerprint=seed_fingerprint,
        )

        return InitialBattleState(
            required_capabilities=required_capabilities,
            schema_version=2, replay_schema_version=2, event_schema_version=2,
            checkpoint_schema_version=2, anatomy_version=2, zone_order=list(ZONES),
            battle_uuid=battle_uuid,
            room_id=int(room.id),
            mode=self._mode_value(room.mode),
            arena_id=self.arena_id,
            arena_version=self.arena_version,
            arena_checksum=self.arena_checksum,
            tick_rate=self.tick_rate,
            sim_version=self.sim_version,
            snapshot_checksum=checksum,
            seed_fingerprint=seed_fingerprint,
            team_a_user_ids=team_a_user_ids,
            team_b_user_ids=team_b_user_ids,
            team_directives=team_directives,
            participants=participants,
            build_warnings=build_warnings,
        )

    async def _load_room(self, room_id: int) -> BattleRoom:
        stmt = (
            select(BattleRoom)
            .options(selectinload(BattleRoom.orders))
            .where(BattleRoom.id == room_id)
        )
        result = await self.session.execute(stmt)
        room = result.scalars().first()
        if room is None:
            raise CombatSnapshotBuildError(f"BattleRoom {room_id} was not found.")
        return room

    async def _load_roster_heroes(self, hero_ids: list[int]) -> dict[int, Hero]:
        stmt = (
            select(Hero)
            .options(
                joinedload(Hero.stats),
                selectinload(Hero.tags),
                selectinload(Hero.skills).joinedload(HeroSkill.catalog_entry),
                selectinload(Hero.skills).selectinload(HeroSkill.effects),
                selectinload(Hero.equipment_items).joinedload(Equipment.item),
                selectinload(Hero.equipment_items).joinedload(Equipment.item_instance),
                selectinload(Hero.perks).joinedload(HeroPerk.perk),
            )
            .where(Hero.id.in_(hero_ids))
            .execution_options(populate_existing=True)
        )
        result = await self.session.execute(stmt)
        rows = list(result.scalars().unique().all())
        heroes_by_id = {int(hero.id): hero for hero in rows}
        missing_ids = [hero_id for hero_id in hero_ids if hero_id not in heroes_by_id]
        if missing_ids:
            raise CombatSnapshotBuildError(
                f"BattleRoom roster references missing hero ids: {missing_ids}."
            )
        return heroes_by_id

    async def _validate_roster_operational_state(
        self,
        *,
        room: BattleRoom,
        heroes_by_id: Mapping[int, Hero],
        team_a_user_ids: list[int],
        team_b_user_ids: list[int],
        team_a_hero_ids: list[int],
        team_b_hero_ids: list[int],
    ) -> None:
        validation = await validate_combat_v2_roster(
            self.session,
            room=room,
            heroes_by_id=heroes_by_id,
            team_a_user_ids=team_a_user_ids,
            team_b_user_ids=team_b_user_ids,
            team_a_hero_ids=team_a_hero_ids,
            team_b_hero_ids=team_b_hero_ids,
        )
        if not validation.valid:
            raise CombatSnapshotBuildError(validation.error_text())

    def _validate_room(self, room: BattleRoom) -> tuple[list[int], list[int], list[int], list[int]]:
        if room.status not in {BattleRoomStatus.planning, BattleRoomStatus.simulating}:
            raise CombatSnapshotBuildError(
                f"BattleRoom {room.id} has status={room.status} and cannot build a Combat V2 snapshot."
            )

        team_a_user_ids = self._normalize_positive_int_list(room.team_a_ids, field_name="team_a_ids")
        team_b_user_ids = self._normalize_positive_int_list(room.team_b_ids, field_name="team_b_ids")
        team_a_hero_ids = self._normalize_positive_int_list(
            room.team_a_hero_ids,
            field_name="team_a_hero_ids",
        )
        team_b_hero_ids = self._normalize_positive_int_list(
            room.team_b_hero_ids,
            field_name="team_b_hero_ids",
        )

        expected_size = self._team_size_for_mode(room.mode)
        for label, values in (
            ("team_a_hero_ids", team_a_hero_ids),
            ("team_b_hero_ids", team_b_hero_ids),
        ):
            if len(values) != expected_size:
                raise CombatSnapshotBuildError(
                    f"BattleRoom {room.id} field {label} has {len(values)} entries but mode {self._mode_value(room.mode)} requires {expected_size}."
                )

        for label, values in (("team_a_ids", team_a_user_ids), ("team_b_ids", team_b_user_ids)):
            if not 1 <= len(values) <= expected_size or (len(set(values)) != len(values) and len(values) != expected_size):
                raise CombatSnapshotBuildError(
                    f"BattleRoom {room.id} field {label} must contain 1 to {expected_size} team members or {expected_size} slot-aligned users."
                )
        if set(team_a_user_ids) & set(team_b_user_ids):
            raise CombatSnapshotBuildError(f"BattleRoom {room.id} cannot have users on both teams.")

        return team_a_user_ids, team_b_user_ids, team_a_hero_ids, team_b_hero_ids

    def _build_participant_snapshot(
        self, *, room: BattleRoom, hero: Hero, team_id: TeamId, slot_index: int,
        team_hero_ids: list[int], order: HeroOrder | None, team_directive: Mapping[str, Any],
        trust_map: Mapping[tuple[int, int], int], combatant_id_by_hero_id: Mapping[int, str],
        build_warnings: list[str],
    ) -> CombatantSnapshot:
        if hero.stats is None:
            raise CombatSnapshotBuildError(
                f"Hero {hero.id} is missing HeroStats and cannot join Combat V2."
            )
        captured = capture_hero_combat_input(hero, profile=PVP_LEGACY)
        spawn = self._assign_spawn(room.mode, team_id=team_id, slot_index=slot_index,
                                   team_size=len(team_hero_ids))
        context = PvpProjectionContext(
            tick_rate=self.tick_rate, combatant_id=combatant_id_by_hero_id[int(hero.id)],
            team_id=team_id, slot_index=slot_index,
            spawn=SpawnInput(spawn.x_cm, spawn.z_cm, spawn.facing_deg),
            order=capture_record(order, ORDER_FIELDS), team_directive=freeze(dict(team_directive)),
            trust_by_ally=freeze(self._trust_map_for_participant(
                hero_id=int(hero.id), team_hero_ids=team_hero_ids, trust_map=trust_map,
                combatant_id_by_hero_id=combatant_id_by_hero_id)),
        )
        resolved = resolve_hero_combat(captured, context)
        build_warnings.extend(resolved.warnings)
        # Only a room battle carries HP over. Practice and profile cards are
        # built elsewhere and always describe a hero (or a bot) at full HP.
        from app.services.hero_hp import at_battle_start
        return at_battle_start(resolved.to_snapshot(), hero)

    def _index_orders(
        self,
        orders: Iterable[HeroOrder],
        *,
        allowed_hero_ids: set[int],
    ) -> dict[int, HeroOrder]:
        indexed: dict[int, HeroOrder] = {}
        for order in sorted(
            list(orders),
            key=lambda row: (
                int(getattr(row, "hero_id", 0) or 0),
                int(getattr(row, "id", 0) or 0),
            ),
        ):
            hero_id = int(order.hero_id)
            if hero_id not in allowed_hero_ids:
                continue
            if hero_id in indexed:
                raise CombatSnapshotBuildError(
                    f"BattleRoom {order.room_id} has duplicate HeroOrder rows for hero_id={hero_id}."
                )
            indexed[hero_id] = order
        return indexed

    def _normalize_team_directives(self, room: BattleRoom) -> dict[TeamId, dict[str, Any]]:
        return {
            "a": normalize_ally_directive(dict(room.team_a_directives or {})),
            "b": normalize_ally_directive(dict(room.team_b_directives or {})),
        }

    def _assign_combatant_ids(
        self,
        *,
        team_a_hero_ids: list[int],
        team_b_hero_ids: list[int],
    ) -> dict[int, str]:
        out: dict[int, str] = {}
        for team_id, hero_ids in (("a", team_a_hero_ids), ("b", team_b_hero_ids)):
            for slot_index, hero_id in enumerate(hero_ids):
                out[hero_id] = self._combatant_id(team_id=team_id, slot_index=slot_index, hero_id=hero_id)
        return out


    def _trust_map_for_participant(
        self,
        *,
        hero_id: int,
        team_hero_ids: list[int],
        trust_map: Mapping[tuple[int, int], int],
        combatant_id_by_hero_id: Mapping[int, str],
    ) -> dict[str, int]:
        out: dict[str, int] = {}
        for ally_id in sorted(team_hero_ids):
            if ally_id == hero_id:
                continue
            pair = (min(hero_id, ally_id), max(hero_id, ally_id))
            out[combatant_id_by_hero_id[ally_id]] = int(trust_map.get(pair, 0) or 0)
        return out

    def _assign_spawn(
        self,
        mode: BattleRoomMode | str,
        *,
        team_id: TeamId,
        slot_index: int,
        team_size: int | None = None,
    ) -> _SpawnAssignment:
        mode_value = self._mode_value(mode)
        if mode_value not in {BattleRoomMode.one_v_one.value, BattleRoomMode.five_v_five.value}:
            raise CombatSnapshotBuildError(f"Unsupported battle room mode '{mode_value}' for spawn assignment.")
        resolved_team_size = int(team_size or self._team_size_for_mode(mode))
        placement = self.arena_runtime.get_spawn_position(
            team_id=team_id,
            slot_index=slot_index,
            team_size=resolved_team_size,
        )
        return _SpawnAssignment(
            x_cm=int(placement.position_cm["x"]),
            z_cm=int(placement.position_cm["z"]),
            facing_deg=int(placement.facing_deg),
        )

    def _generate_snapshot_checksum(
        self,
        *,
        room_id: int,
        mode: str,
        arena_id: str,
        arena_version: int,
        arena_checksum: str,
        tick_rate: int,
        sim_version: str,
        team_directives: Mapping[TeamId, Mapping[str, Any]],
        participants: list[CombatantSnapshot],
        required_capabilities: list[str] | None = None,
    ) -> str:
        checksum_payload = {
            "room_id": room_id,
            "mode": mode,
            "arena_id": arena_id,
            "arena_version": int(arena_version),
            "arena_checksum": arena_checksum,
            "tick_rate": tick_rate,
            "sim_version": sim_version,
            "team_directives": {
                team_id: _directive_for_deterministic_checksum(team_directives[team_id])
                for team_id in _TEAM_IDS
            },
            "participants": [],
        }
        if required_capabilities:
            checksum_payload["required_capabilities"] = list(required_capabilities)
        for participant in participants:
            participant_payload = participant.model_dump(mode="json")
            participant_payload["team_directive"] = _directive_for_deterministic_checksum(
                participant_payload.get("team_directive", {})
            )
            checksum_payload["participants"].append(participant_payload)
        canonical = json.dumps(
            checksum_payload,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def _generate_seed_fingerprint(
        self,
        *,
        room_id: int,
        snapshot_checksum: str,
        sim_version: str,
    ) -> str:
        seed_material = f"{sim_version}:{room_id}:{snapshot_checksum}"
        return hashlib.sha256(seed_material.encode("utf-8")).hexdigest()[:16]

    def _generate_battle_uuid(
        self,
        *,
        room_id: int,
        snapshot_checksum: str,
        seed_fingerprint: str,
    ) -> str:
        identity = f"combat-v2:{self.sim_version}:{room_id}:{snapshot_checksum}:{seed_fingerprint}"
        return str(uuid5(NAMESPACE_URL, identity))

    def _combatant_id(self, *, team_id: TeamId, slot_index: int, hero_id: int) -> str:
        return f"{team_id}-{slot_index}-hero-{hero_id}"


    def _normalize_positive_int_list(self, raw: Any, *, field_name: str) -> list[int]:
        values = raw if isinstance(raw, list) else list(raw or [])
        normalized: list[int] = []
        for index, value in enumerate(values):
            try:
                normalized_value = int(value)
            except (TypeError, ValueError):
                raise CombatSnapshotBuildError(
                    f"Field {field_name} contains a non-integer value at index {index}: {value!r}."
                ) from None
            if normalized_value <= 0:
                raise CombatSnapshotBuildError(
                    f"Field {field_name} contains a non-positive id at index {index}: {value!r}."
                )
            normalized.append(normalized_value)
        return normalized


    def _team_size_for_mode(self, mode: BattleRoomMode | str) -> int:
        mode_value = self._mode_value(mode)
        if mode_value == BattleRoomMode.five_v_five.value:
            return 5
        if mode_value == BattleRoomMode.one_v_one.value:
            return 1
        raise CombatSnapshotBuildError(f"Unsupported battle room mode '{mode_value}'.")

    def _mode_value(self, mode: BattleRoomMode | str) -> str:
        return str(mode.value if hasattr(mode, "value") else mode).strip()


async def build_room_battle_snapshot(
    session: AsyncSession,
    room_id: int,
    *,
    arena_id: str | None = None,
    tick_rate: int = COMBAT_V2_DEFAULT_TICK_RATE,
    sim_version: str = COMBAT_V2_SIM_VERSION,
) -> InitialBattleState:
    """Convenience wrapper around :class:`CombatSnapshotBuilder`."""

    builder = CombatSnapshotBuilder(
        session,
        arena_id=arena_id,
        tick_rate=tick_rate,
        sim_version=sim_version,
    )
    return await builder.build_room_battle_snapshot(room_id)


__all__ = [
    "COMBAT_V2_DEFAULT_ARENA_ID",
    "COMBAT_V2_DEFAULT_TICK_RATE",
    "COMBAT_V2_SIM_VERSION",
    "CombatSnapshotBuildError",
    "CombatSnapshotBuilder",
    "build_room_battle_snapshot",
]
