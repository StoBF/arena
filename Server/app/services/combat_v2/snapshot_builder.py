"""Combat V2 authoritative battle-start snapshot builder."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Iterable, Mapping
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from app.core.derived_stats import compute_derived_for_hero
from app.core.item_stat_map import equipment_stat_totals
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
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.arena.arena_loader import load_arena_definition
from app.services.combat_v2.arena.arena_runtime import ArenaRuntime
from app.services.combat_v2.perk_modifiers import (
    apply_modifier_totals,
    build_perk_modifier_totals,
)
from app.services.combat_v2.roster_validation import validate_combat_v2_roster
from app.services.combat_v2.runtime_models import CombatantSnapshot, TeamId
from app.services.combat_v2.skill_compiler import compile_hero_skills
from app.services.combat_v2.stat_coupling import (
    compute_attack_power,
    compute_basic_attack_interval_ticks,
    compute_move_speed_cm_per_tick,
    compute_vision_range_cm,
)
from app.services.hero_pair_trust import load_trust_map_for_hero_ids


COMBAT_V2_DEFAULT_ARENA_ID = "arena_skirmish_v2"
COMBAT_V2_DEFAULT_TICK_RATE = 10
COMBAT_V2_SIM_VERSION = "combat_v2_phase1"

_CORE_STAT_KEYS = (
    "health",
    "stamina",
    "defense",
    "vision",
    "speed",
    "agility",
    "luck",
    "willpower",
)
_ROLE_BASIC_RANGE_CM = {
    "VANGUARD": 180,
    "STRIKER": 220,
    "CONTROLLER": 650,
    "SUPPORT": 700,
    "TRANSFER": 500,
}
_ROLE_PREFERRED_RANGE_CM = {
    "VANGUARD": 180,
    "STRIKER": 220,
    "CONTROLLER": 650,
    "SUPPORT": 700,
    "TRANSFER": 500,
}
_TEAM_IDS: tuple[TeamId, TeamId] = ("a", "b")


class CombatSnapshotBuildError(RuntimeError):
    """Raised when Combat V2 cannot produce a valid initial battle snapshot."""


@dataclass(frozen=True, slots=True)
class _SpawnAssignment:
    """Deterministic spawn point for one combatant slot."""

    x_cm: int
    z_cm: int
    facing_deg: int


class CombatSnapshotBuilder:
    """Build immutable Combat V2 initial-state payloads from tactical rooms."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        arena_id: str = COMBAT_V2_DEFAULT_ARENA_ID,
        tick_rate: int = COMBAT_V2_DEFAULT_TICK_RATE,
        sim_version: str = COMBAT_V2_SIM_VERSION,
    ) -> None:
        self.session = session
        arena_definition = load_arena_definition(arena_id)
        self.arena_id = arena_definition.arena_id
        self.arena_version = int(arena_definition.arena_version)
        self.arena_checksum = str(arena_definition.checksum)
        self.arena_runtime = ArenaRuntime(arena_definition)
        self.tick_rate = tick_rate
        self.sim_version = sim_version

    async def build_room_battle_snapshot(self, room_id: int) -> InitialBattleState:
        """Build the authoritative Combat V2 initial state for a tactical room."""

        room = await self._load_room(room_id)
        team_a_user_ids, team_b_user_ids, team_a_hero_ids, team_b_hero_ids = self._validate_room(room)
        all_hero_ids = [*team_a_hero_ids, *team_b_hero_ids]
        heroes_by_id = await self._load_roster_heroes(all_hero_ids)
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
                expected_user_id = user_ids[slot_index]
                if int(hero.owner_id) != int(expected_user_id):
                    raise CombatSnapshotBuildError(
                        f"Hero {hero_id} owner_id={hero.owner_id} does not match room slot user_id={expected_user_id}."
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

        checksum = self._generate_snapshot_checksum(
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
            ("team_a_ids", team_a_user_ids),
            ("team_b_ids", team_b_user_ids),
            ("team_a_hero_ids", team_a_hero_ids),
            ("team_b_hero_ids", team_b_hero_ids),
        ):
            if len(values) != expected_size:
                raise CombatSnapshotBuildError(
                    f"BattleRoom {room.id} field {label} has {len(values)} entries but mode {self._mode_value(room.mode)} requires {expected_size}."
                )

        return team_a_user_ids, team_b_user_ids, team_a_hero_ids, team_b_hero_ids

    def _build_participant_snapshot(
        self,
        *,
        room: BattleRoom,
        hero: Hero,
        team_id: TeamId,
        slot_index: int,
        team_hero_ids: list[int],
        order: HeroOrder | None,
        team_directive: Mapping[str, Any],
        trust_map: Mapping[tuple[int, int], int],
        combatant_id_by_hero_id: Mapping[int, str],
        build_warnings: list[str],
    ) -> CombatantSnapshot:
        if hero.stats is None:
            raise CombatSnapshotBuildError(
                f"Hero {hero.id} is missing HeroStats and cannot join Combat V2."
            )

        equipment_bonus = self._sorted_int_map(equipment_stat_totals(hero.equipment_items or []))
        perk_modifiers = build_perk_modifier_totals(hero.perks or [], hero_id=int(hero.id))
        build_warnings.extend(warning.as_text() for warning in perk_modifiers.warnings)
        stat_bonus = self._merge_stat_bonus_maps(
            hero=hero,
            equipment_bonus=equipment_bonus,
            perk_modifiers=perk_modifiers,
        )
        derived = compute_derived_for_hero(hero, stat_bonus)

        compiled_skills, skill_warnings = compile_hero_skills(
            hero=hero,
            tick_rate=self.tick_rate,
        )
        build_warnings.extend(warning.as_text() for warning in skill_warnings)

        spawn = self._assign_spawn(
            room.mode,
            team_id=team_id,
            slot_index=slot_index,
            team_size=len(team_hero_ids),
        )
        base_role = self._normalize_role(getattr(hero, "primary_role", None))
        secondary_role = self._normalize_role(getattr(hero, "secondary_role", None), allow_none=True)
        max_hp = self._compute_max_hp(
            hero=hero,
            derived_max_hp=int(derived.max_hp),
            perk_modifiers=perk_modifiers,
        )
        move_speed = self._compute_move_speed(hero=hero, stat_bonus=stat_bonus)
        attack_power = self._compute_attack_power(
            hero=hero,
            stat_bonus=stat_bonus,
            perk_modifiers=perk_modifiers,
        )
        speed_total = int(hero.stats.speed or 0) + int(stat_bonus.get("speed", 0))
        agility_total = int(hero.stats.agility or 0) + int(stat_bonus.get("agility", 0))
        vision_total = int(hero.stats.vision or 0) + int(stat_bonus.get("vision", 0))
        basic_attack_interval_ticks = compute_basic_attack_interval_ticks(
            primary_role=base_role,
            speed_total=speed_total,
            agility_total=agility_total,
        )
        vision_range_cm = compute_vision_range_cm(vision_base=vision_total, vision_bonus=0)
        starting_stamina = int(hero.stats.stamina or 0)

        if order is None:
            build_warnings.append(
                f"[missing_hero_order hero={hero.id}] No HeroOrder row found; using default attack/basic_attack order."
            )

        return CombatantSnapshot(
            combatant_id=combatant_id_by_hero_id[int(hero.id)],
            hero_id=int(hero.id),
            user_id=int(hero.owner_id),
            team_id=team_id,
            slot_index=slot_index,
            display_name=str(hero.name).strip(),
            primary_role=base_role,
            secondary_role=secondary_role,
            health_base=int(hero.stats.health or 0),
            stamina_base=int(hero.stats.stamina or 0),
            defense_base=int(hero.stats.defense or 0),
            vision_base=int(hero.stats.vision or 0),
            speed_base=int(hero.stats.speed or 0),
            agility_base=int(hero.stats.agility or 0),
            luck_base=int(hero.stats.luck or 0),
            willpower_base=int(hero.stats.willpower or 0),
            equipment_bonus=equipment_bonus,
            perk_bonus=perk_modifiers.snapshot_bonus_map(),
            max_hp=max_hp,
            starting_hp=max_hp,
            starting_stamina=starting_stamina,
            accuracy=int(derived.accuracy),
            evasion=int(derived.evasion),
            critical_chance_pct=float(derived.critical_chance),
            critical_resistance_pct=float(derived.critical_resistance),
            armor_efficiency=float(derived.armor_efficiency),
            trauma_resistance_pct=float(derived.trauma_resistance),
            recovery_speed=float(derived.recovery_speed),
            initiative=int(derived.initiative),
            vision_range_cm=int(vision_range_cm),
            attack_power=attack_power,
            move_speed_cm_per_tick=move_speed,
            basic_attack_range_cm=self._default_basic_range_cm(base_role),
            basic_attack_interval_ticks=basic_attack_interval_ticks,
            preferred_range_cm=self._default_preferred_range_cm(base_role),
            occupancy_radius_cm=60,
            spawn_x_cm=spawn.x_cm,
            spawn_z_cm=spawn.z_cm,
            spawn_facing_deg=spawn.facing_deg,
            order_stance=self._normalize_order_stance(order),
            order_primary_action=self._normalize_order_primary_action(order),
            order_primary_target=self._normalize_optional_text(order.primary_target if order else None),
            order_fallback_rule=self._normalize_optional_text(order.fallback_rule if order else None),
            order_reactive_trigger=self._normalize_optional_text(order.reactive_trigger if order else None),
            team_directive=dict(team_directive),
            trust_by_ally_combatant_id=self._trust_map_for_participant(
                hero_id=int(hero.id),
                team_hero_ids=team_hero_ids,
                trust_map=trust_map,
                combatant_id_by_hero_id=combatant_id_by_hero_id,
            ),
            tag_codes=self._normalize_tag_codes(hero.tags or []),
            passive_modifiers=self._build_passive_modifiers(hero=hero),
            skills=compiled_skills,
        )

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

    def _merge_stat_bonus_maps(
        self,
        *,
        hero: Hero,
        equipment_bonus: Mapping[str, int],
        perk_modifiers,
    ) -> dict[str, int]:
        merged: dict[str, int] = {}
        for stat_key in _CORE_STAT_KEYS:
            base_value = int(getattr(hero.stats, stat_key, 0) or 0)
            final_value = apply_modifier_totals(
                float(base_value) + float(int(equipment_bonus.get(stat_key, 0) or 0)),
                totals=perk_modifiers,
                flat_keys=(stat_key,),
                percent_keys=(f"{stat_key}_pct",),
            )
            bonus = int(round(final_value)) - base_value
            if bonus:
                merged[stat_key] = bonus
        return dict(sorted((key, value) for key, value in merged.items() if value))

    def _build_passive_modifiers(self, *, hero: Hero) -> dict[str, float]:
        return {
            "affinity_bias": float(getattr(hero, "affinity_bias", 0.0) or 0.0),
            "control_susceptibility": float(getattr(hero, "control_susceptibility", 1.0) or 1.0),
            "execution_resonance": float(getattr(hero, "execution_resonance", 1.0) or 1.0),
            "hero_coherence": float(getattr(hero, "hero_coherence", 1.0) or 1.0),
            "stability": float(getattr(hero, "stability", 1.0) or 1.0),
            "transfer_conductivity": float(getattr(hero, "transfer_conductivity", 1.0) or 1.0),
        }

    def _compute_max_hp(
        self,
        *,
        hero: Hero,
        derived_max_hp: int,
        perk_modifiers,
    ) -> int:
        if getattr(hero, "max_hp_override", None):
            return max(1, int(hero.max_hp_override))

        result = apply_modifier_totals(
            float(derived_max_hp),
            totals=perk_modifiers,
            flat_keys=("max_hp", "hp"),
            percent_keys=("max_hp_pct",),
        )
        return max(1, int(round(result)))

    def _compute_attack_power(
        self,
        *,
        hero: Hero,
        stat_bonus: Mapping[str, int],
        perk_modifiers,
    ) -> int:
        stats = hero.stats
        stamina_total = int(stats.stamina or 0) + int(stat_bonus.get("stamina", 0))
        base_attack_power = compute_attack_power(stamina_total=stamina_total)
        attack_power = apply_modifier_totals(
            float(base_attack_power),
            totals=perk_modifiers,
            flat_keys=("attack",),
            percent_keys=("attack_pct",),
        )
        return max(1, int(round(attack_power)))

    def _compute_move_speed(
        self,
        *,
        hero: Hero,
        stat_bonus: Mapping[str, int],
    ) -> int:
        stats = hero.stats
        speed_total = int(stats.speed or 0) + int(stat_bonus.get("speed", 0))
        agility_total = int(stats.agility or 0) + int(stat_bonus.get("agility", 0))
        return compute_move_speed_cm_per_tick(
            speed_total=speed_total,
            agility_total=agility_total,
        )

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
                team_id: dict(team_directives[team_id])
                for team_id in _TEAM_IDS
            },
            "participants": [
                participant.model_dump(mode="json")
                for participant in participants
            ],
        }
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

    def _default_basic_range_cm(self, role: str) -> int:
        return _ROLE_BASIC_RANGE_CM.get(role, 220)

    def _default_preferred_range_cm(self, role: str) -> int:
        return _ROLE_PREFERRED_RANGE_CM.get(role, 220)

    def _normalize_role(self, raw: Any, *, allow_none: bool = False) -> str | None:
        if raw is None:
            return None if allow_none else "VANGUARD"
        value = raw.value if hasattr(raw, "value") else raw
        text = str(value).strip().upper()
        if not text:
            return None if allow_none else "VANGUARD"
        return text

    def _normalize_order_stance(self, order: HeroOrder | None) -> str:
        raw = getattr(order, "stance", None)
        if raw is None:
            return "attack"
        value = raw.value if hasattr(raw, "value") else raw
        text = str(value).strip().lower()
        return text or "attack"

    def _normalize_order_primary_action(self, order: HeroOrder | None) -> str:
        raw = getattr(order, "primary_action", None)
        text = str(raw).strip().lower() if raw not in (None, "") else ""
        return text or "basic_attack"

    def _normalize_tag_codes(self, tags: Iterable[Any]) -> list[str]:
        codes = {
            str(getattr(tag, "tag_code", "")).strip().lower()
            for tag in tags
            if str(getattr(tag, "tag_code", "")).strip()
        }
        return sorted(codes)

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

    def _normalize_optional_text(self, raw: Any) -> str | None:
        if raw in (None, ""):
            return None
        text = str(raw).strip()
        return text or None

    def _sorted_int_map(self, raw: Mapping[str, Any]) -> dict[str, int]:
        out: dict[str, int] = {}
        for key, value in raw.items():
            try:
                numeric = int(value)
            except (TypeError, ValueError):
                continue
            if numeric:
                out[str(key)] = numeric
        return dict(sorted(out.items()))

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
    arena_id: str = COMBAT_V2_DEFAULT_ARENA_ID,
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
