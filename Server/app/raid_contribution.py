"""Authoritative Phase 2E contribution projection.

The projector is intentionally event-only.  It never reads mutable Hero,
equipment or reward rows to invent contribution.  A completed Combat V2
package and the immutable lock snapshot are the only inputs.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Mapping
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.database.models.combat_v2 import (
    CombatV2Battle, CombatV2BattleCheckpoint, CombatV2BattleEvent,
    CombatV2BattleParticipant, CombatV2ReplayManifest,
)
from app.database.models.raid_canonical import (
    CanonicalRaidRoom, RaidBossIncarnation, RaidCombatLinkage,
    RaidCombatLinkageStatus, RaidContributionSnapshot, RaidRoomLockSnapshot,
)
from app.services.base_service import BaseService
from app.services.raid_phase2h_faults import inject as phase2h_fault_inject
from app.services.raid_lifecycle import RaidLifecycleError, now_utc


UTC = timezone.utc
_MONEY_QUANT = Decimal("0.000001")
_SHARE_QUANT = Decimal("0.000000000001")


class RaidContributionError(RaidLifecycleError):
    """Typed contribution projection failure."""

    def __init__(self, code: str, message: str, status_code: int = 409, *, quarantine: bool = False):
        super().__init__(code, message, status_code)
        self.quarantine = quarantine


@dataclass(frozen=True, slots=True)
class ContributionProjection:
    linkage_id: str
    room_id: str
    battle_uuid: str
    projection_key: str
    source_checksum: str
    policy_version: str
    event_count: int
    rows: tuple[RaidContributionSnapshot, ...]
    canonical_bytes: bytes


def _canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def _sha(value: Any) -> str:
    raw = value if isinstance(value, bytes) else _canonical(value)
    return hashlib.sha256(raw).hexdigest()


def _num(payload: Mapping[str, Any], *keys: str) -> Decimal:
    for key in keys:
        value = payload.get(key)
        if value is None or isinstance(value, bool):
            continue
        try:
            amount = Decimal(str(value))
        except Exception:
            continue
        if amount > 0:
            return amount
    return Decimal("0")


def _bool(payload: Mapping[str, Any], *keys: str) -> bool:
    for key in keys:
        if key in payload:
            value = payload.get(key)
            if isinstance(value, str):
                return value.strip().lower() in {"1", "true", "yes", "effective", "accepted"}
            return bool(value)
    return False


def _now() -> datetime:
    return datetime.now(UTC)


class RaidContributionService(BaseService):
    """Project immutable hero/player/clan/room contribution snapshots."""

    def __init__(self, session: Any):
        super().__init__(session)

    async def project(self, linkage_id: str, *, commit: bool = True) -> ContributionProjection:
        linkage, room, lock, incarnation, battle, manifest, participants, events, checkpoints = await self._load(linkage_id)
        if str(getattr(linkage.status, "value", linkage.status)) != RaidCombatLinkageStatus.COMPLETED.value:
            raise RaidContributionError("RAID_CONTRIBUTION_LINKAGE_NOT_COMPLETED", "Contribution requires a completed combat linkage.")
        room_state = str(getattr(room.state, "value", room.state))
        if room_state != "COMPLETED":
            raise RaidContributionError("RAID_CONTRIBUTION_ROOM_NOT_COMPLETED", "Contribution requires a completed canonical room.")
        if str(getattr(linkage.outcome, "value", linkage.outcome)) not in {"RAIDERS_VICTORY", "BOSS_VICTORY"}:
            raise RaidContributionError("RAID_CONTRIBUTION_OUTCOME_INVALID", "Contribution outcome is not a canonical combat outcome.")
        if battle is None or battle.status != "completed" or manifest is None:
            raise RaidContributionError("RAID_CONTRIBUTION_REPLAY_INCOMPLETE", "Contribution requires one completed Combat V2 replay package.", 503)
        if lock is None or not isinstance(lock.snapshot_json, Mapping):
            raise RaidContributionError("RAID_CONTRIBUTION_LOCK_MISSING", "Immutable lock snapshot is required.", 422)
        manifest_json = manifest.manifest_json if isinstance(manifest.manifest_json, Mapping) else {}
        summary = manifest_json.get("summary") if isinstance(manifest_json.get("summary"), Mapping) else {}
        if summary.get("status") != "completed" or int(manifest_json.get("event_count", -1)) != len(events) or not checkpoints:
            raise RaidContributionError("RAID_CONTRIBUTION_REPLAY_INCOHERENT", "Combat events, checkpoints and replay manifest are incoherent.", 422)
        if int(getattr(battle, "total_events", 0) or 0) != len(events):
            raise RaidContributionError("RAID_CONTRIBUTION_EVENT_COUNT_MISMATCH", "Persisted event count does not match the authoritative battle.", 422, quarantine=True)
        expected_seq = list(range(len(events)))
        if [int(row.seq) for row in events] != expected_seq:
            raise RaidContributionError("RAID_CONTRIBUTION_EVENT_ORDER_INVALID", "Authoritative event sequence is not contiguous.", 422, quarantine=True)
        if any(int(row.event_schema_version or 0) != int(battle.event_schema_version or 0) for row in events):
            raise RaidContributionError("RAID_CONTRIBUTION_EVENT_SCHEMA_INVALID", "Authoritative event schema is inconsistent.", 422, quarantine=True)

        lock_payload = dict(lock.snapshot_json)
        policy = lock_payload.get("contribution_policy")
        if not isinstance(policy, Mapping):
            policy = {"schema_version": 1, "version": str(lock.contribution_policy_version), "weights": {}}
        policy_version = str(policy.get("version") or lock.contribution_policy_version or "")
        if not policy_version or int(policy.get("schema_version", 1) or 0) != 1:
            raise RaidContributionError("RAID_CONTRIBUTION_POLICY_INVALID", "Unsupported immutable contribution policy.", 422)
        weights = {
            "damage": Decimal("1"), "healing": Decimal("0.6"), "prevented": Decimal("0.7"),
            "control": Decimal("1"), "buff": Decimal("0.4"), "tanking": Decimal("0.25"),
            "resurrection": Decimal("1"), "survival": Decimal("0.1"),
        }
        for key, value in dict(policy.get("weights") or {}).items():
            try:
                if key in weights and Decimal(str(value)) >= 0:
                    weights[key] = Decimal(str(value))
            except Exception:
                raise RaidContributionError("RAID_CONTRIBUTION_POLICY_INVALID", "Contribution policy weight is invalid.", 422)
        try:
            minimum_share = Decimal(str(policy.get("minimum_share", "0.01")))
        except Exception as exc:
            raise RaidContributionError("RAID_CONTRIBUTION_POLICY_INVALID", "Contribution minimum share is invalid.", 422) from exc
        if minimum_share < 0 or minimum_share > 1:
            raise RaidContributionError("RAID_CONTRIBUTION_POLICY_INVALID", "Contribution minimum share is outside [0,1].", 422)

        material = [
            {
                "seq": int(row.seq), "tick": int(row.tick), "time_ms": int(row.time_ms),
                "phase": str(row.phase), "event_type": str(row.event_type),
                "event_schema_version": int(row.event_schema_version),
                "actor": row.actor_combatant_id, "target": row.primary_target_combatant_id,
                "targets": row.target_ids_json or [], "payload": row.payload_json or {},
            }
            for row in events
        ]
        canonical_bytes = _canonical({
            "battle_uuid": battle.battle_uuid,
            "engine_version": battle.engine_version,
            "sim_version": battle.sim_version,
            "event_schema_version": battle.event_schema_version,
            "replay_schema_version": battle.replay_schema_version,
            "checkpoint_schema_version": battle.checkpoint_schema_version,
            "arena_id": battle.arena_id,
            "arena_checksum": battle.arena_checksum,
            "lock_snapshot_checksum": lock.snapshot_checksum,
            "policy_version": policy_version,
            "manifest_id": str(manifest.id),
            "manifest_schema_version": manifest.schema_version,
            "events": material,
            "checkpoints": [int(row.tick) for row in checkpoints],
        })
        source_checksum = _sha(canonical_bytes)
        projection_key = f"raid-contribution:{room.id}:{battle.battle_uuid}:{policy_version}:{source_checksum}"

        existing = list((await self.session.scalars(select(RaidContributionSnapshot).where(RaidContributionSnapshot.combat_linkage_id == linkage.id))).all())
        if existing:
            if any(str(row.source_checksum or "") != source_checksum for row in existing):
                raise RaidContributionError("RAID_CONTRIBUTION_CHECKSUM_CONFLICT", "Finalized contribution source checksum changed.", 409, quarantine=True)
            return ContributionProjection(str(linkage.id), str(room.id), str(battle.battle_uuid), projection_key, source_checksum, policy_version, len(events), tuple(sorted(existing, key=lambda row: str(row.contribution_key))), canonical_bytes)

        boss_ids = {str(row.combatant_id) for row in participants if str(row.team_id) == "b"}
        if len(boss_ids) != 1:
            raise RaidContributionError("RAID_CONTRIBUTION_BOSS_INVALID", "Exactly one dedicated boss participant is required.", 422, quarantine=True)
        boss_id = next(iter(boss_ids))
        lock_participants = {str(item.get("hero_id")): item for item in (lock_payload.get("participants") or []) if isinstance(item, Mapping)}
        heroes = [row for row in participants if str(row.team_id) == "a"]
        if not heroes:
            raise RaidContributionError("RAID_CONTRIBUTION_HEROES_MISSING", "No player heroes are present in the authoritative battle.", 422)
        by_id: dict[str, dict[str, Any]] = {
            str(row.combatant_id): {
                "combatant_id": str(row.combatant_id), "hero_id": int(row.hero_id), "user_id": int(row.user_id),
                "clan_id": lock_participants.get(str(row.hero_id), {}).get("clan_id"),
                "components": {key: Decimal("0") for key in weights}, "meaningful": False,
            }
            for row in heroes
        }

        for event in events:
            event_type = str(event.event_type or "").upper()
            payload = dict(event.payload_json or {})
            actor_id = str(event.actor_combatant_id) if event.actor_combatant_id is not None else ""
            target_ids = {str(value) for value in (event.target_ids_json or [])}
            if event.primary_target_combatant_id:
                target_ids.add(str(event.primary_target_combatant_id))
            payload_target = payload.get("target_id")
            if payload_target is not None:
                target_ids.add(str(payload_target))
            actor = by_id.get(actor_id)
            valid = not _bool(payload, "invalid", "rejected", "missed", "dodged", "resisted", "immune", "blocked_without_effect")
            if actor is None:
                # Boss-originated attacks can still provide bounded tanking
                # attribution, but never player damage/heal credit.
                if actor_id == boss_id and valid:
                    targets = [by_id[item] for item in sorted(target_ids) if item in by_id]
                    for target in targets[:1]:
                        target["components"]["tanking"] += Decimal("0.25")
                        target["meaningful"] = True
                continue
            if event_type in {"DAMAGE", "COUNTER_DAMAGE", "HAZARD_DAMAGE"} and valid and boss_id in target_ids:
                amount = _num(payload, "effective_amount", "final_damage", "amount", "damage")
                if amount > 0:
                    actor["components"]["damage"] += amount
                    actor["meaningful"] = True
            elif event_type == "HEAL" and valid:
                amount = _num(payload, "effective_amount", "restored", "actual_amount", "amount", "healing")
                if amount > 0 and any(item in by_id for item in target_ids):
                    actor["components"]["healing"] += amount
                    actor["meaningful"] = True
            elif event_type in {"DAMAGE_PREVENTED", "DAMAGE_ABSORBED", "SHIELD_ABSORBED", "REDIRECTED_DAMAGE", "GUARD_DAMAGE"} and valid:
                amount = _num(payload, "effective_amount", "absorbed_amount", "prevented_amount", "amount")
                if amount > 0:
                    actor["components"]["prevented"] += amount
                    actor["meaningful"] = True
            elif event_type in {"CONTROL_APPLIED", "CONTROL_REFRESHED", "DEBUFF_APPLIED"} and valid and not _bool(payload, "redundant", "duplicate"):
                duration = _num(payload, "effective_duration_ticks", "duration_ticks", "duration_ms", "duration")
                if duration > 0:
                    actor["components"]["control"] += min(duration, Decimal("600")) / Decimal("10")
                    actor["meaningful"] = True
            elif event_type in {"BUFF_APPLIED", "BUFF_REFRESHED"} and valid:
                amount = _num(payload, "effective_amount", "duration_ticks", "magnitude", "amount")
                if amount > 0:
                    actor["components"]["buff"] += min(amount, Decimal("600"))
                    actor["meaningful"] = True
            elif "RESURRECT" in event_type or "REVIVE" in event_type:
                if valid:
                    actor["components"]["resurrection"] += Decimal("1")
                    actor["meaningful"] = True
            elif event_type in {"TARGET_LOCKED", "TARGET_SPOTTED", "ATTACK", "BASIC_ATTACK_START", "SKILL_CAST_COMMIT", "PROJECTILE_IMPACT"} and valid:
                if target_ids or event_type in {"BASIC_ATTACK_START", "SKILL_CAST_COMMIT"}:
                    actor["meaningful"] = True

        # Survival is a small bounded bonus and never creates meaningful
        # action credit on its own.
        final_states: dict[str, Mapping[str, Any]] = {}
        if checkpoints:
            for state in (checkpoints[-1].combatant_states_json or []):
                if isinstance(state, Mapping) and state.get("combatant_id") is not None:
                    final_states[str(state["combatant_id"])] = state
        for combatant_id, item in by_id.items():
            if str(final_states.get(combatant_id, {}).get("state", "dead")) not in {"dead", "defeated"}:
                item["components"]["survival"] = Decimal("1")

        def score(item: Mapping[str, Any]) -> Decimal:
            return sum((Decimal(value) * weights[key] for key, value in item["components"].items()), Decimal("0")).quantize(_MONEY_QUANT, ROUND_HALF_UP)

        for item in by_id.values():
            item["score"] = score(item)
        team_total = sum((Decimal(item["score"]) for item in by_id.values()), Decimal("0"))
        if team_total <= 0:
            raise RaidContributionError("RAID_CONTRIBUTION_ZERO_TEAM", "Authoritative events produced zero meaningful team contribution.", 422, quarantine=True)

        rows_data: list[dict[str, Any]] = []
        def add_row(scope: str, owner: str, *, item: Mapping[str, Any], user_id: int | None = None, hero_id: int | None = None, clan_id: int | None = None, score_value: Decimal | None = None, meaningful: bool | None = None, eligible: bool | None = None):
            amount = Decimal(score_value if score_value is not None else item["score"])
            share = (amount / team_total).quantize(_SHARE_QUANT, ROUND_HALF_UP)
            meaningful_value = bool(item.get("meaningful") if meaningful is None else meaningful)
            eligible_value = bool(meaningful_value and share >= minimum_share) if eligible is None else bool(eligible)
            # The schema intentionally caps contribution_key at 160 chars.
            # Keep the full projection identity in source_checksum while using
            # a bounded deterministic key for the row-level uniqueness key.
            key = f"raid-contribution:{room.id}:{source_checksum[:32]}:{scope}:{owner}"
            rows_data.append({
                "id": str(uuid5(NAMESPACE_URL, key)), "room_id": room.id, "combat_linkage_id": linkage.id,
                "contribution_key": key, "scope_type": scope, "user_id": user_id, "hero_id": hero_id,
                "clan_id": clan_id, "policy_version": policy_version, "score": amount,
                "normalized_share": share, "meaningful_action": meaningful_value, "eligible": eligible_value,
                "source_event_start": int(events[0].seq) if events else None, "source_event_end": int(events[-1].seq) if events else None,
                "source_checksum": source_checksum, "finalized_at": now_utc(),
                "raw_components": {name: str(value) for name, value in item.get("components", {}).items()},
            })
        for item in sorted(by_id.values(), key=lambda value: (int(value["user_id"]), int(value["hero_id"]), str(value["combatant_id"]))):
            add_row("HERO", str(item["hero_id"]), item=item, user_id=int(item["user_id"]), hero_id=int(item["hero_id"]))

        players: dict[int, list[dict[str, Any]]] = {}
        for item in by_id.values():
            players.setdefault(int(item["user_id"]), []).append(item)
        player_items: dict[int, dict[str, Any]] = {}
        for user_id, items in sorted(players.items()):
            aggregate = {"components": {key: sum((item["components"][key] for item in items), Decimal("0")) for key in weights}, "score": sum((Decimal(item["score"]) for item in items), Decimal("0")), "meaningful": any(item["meaningful"] for item in items)}
            player_items[user_id] = aggregate
            add_row("PLAYER", str(user_id), item=aggregate, user_id=user_id)

        clans: dict[int, list[dict[str, Any]]] = {}
        for item in by_id.values():
            if item.get("clan_id") is not None:
                clans.setdefault(int(item["clan_id"]), []).append(item)
        for clan_id, items in sorted(clans.items()):
            aggregate = {"components": {key: sum((item["components"][key] for item in items), Decimal("0")) for key in weights}, "score": sum((Decimal(item["score"]) for item in items), Decimal("0")), "meaningful": any(item["meaningful"] for item in items)}
            add_row("CLAN", str(clan_id), item=aggregate, clan_id=clan_id)
        room_item = {"components": {}, "score": team_total, "meaningful": True}
        add_row("ROOM", str(room.id), item=room_item, eligible=True)

        rows: list[RaidContributionSnapshot] = []
        linkage_key = str(linkage.id)
        room_key = str(room.id)
        battle_key = str(battle.battle_uuid)
        for data in rows_data:
            raw_components = data.pop("raw_components")
            data["component_snapshot"] = {
                "components": raw_components,
                "battle_uuid": str(battle.battle_uuid),
                "engine_version": battle.engine_version,
                "sim_version": battle.sim_version,
                "replay_schema_version": battle.replay_schema_version,
                "arena_id": battle.arena_id,
                "arena_checksum": battle.arena_checksum,
                "lock_snapshot_checksum": lock.snapshot_checksum,
                "replay_manifest_id": str(manifest.id),
                "incarnation_id": str(incarnation.id),
                "checkpoint_ticks": [int(row.tick) for row in checkpoints],
            }
            row = RaidContributionSnapshot(**data)
            # JSON provenance is retained in the source checksum; the model
            # has no extra component column in migration 0032.
            rows.append(row)
            self.session.add(row)
        try:
            await self.session.flush()
        except IntegrityError as exc:
            await self.session.rollback()
            existing = list((await self.session.scalars(select(RaidContributionSnapshot).where(RaidContributionSnapshot.combat_linkage_id == linkage_key))).all())
            if existing and all(str(row.source_checksum or "") == source_checksum for row in existing):
                return ContributionProjection(linkage_key, room_key, battle_key, projection_key, source_checksum, policy_version, len(events), tuple(sorted(existing, key=lambda row: str(row.contribution_key))), canonical_bytes)
            raise RaidContributionError("RAID_CONTRIBUTION_PERSISTENCE_CONFLICT", "Contribution snapshot could not be persisted with the required ownership references.", 422, quarantine=True) from exc
        phase2h_fault_inject("contribution_calculation_claim")
        if commit:
            await self.session.commit()
        return ContributionProjection(str(linkage.id), str(room.id), str(battle.battle_uuid), projection_key, source_checksum, policy_version, len(events), tuple(rows), canonical_bytes)

    async def _load(self, linkage_id: str):
        context = (await self.session.execute(
            select(RaidCombatLinkage, CanonicalRaidRoom, RaidRoomLockSnapshot, RaidBossIncarnation)
            .join(CanonicalRaidRoom, CanonicalRaidRoom.id == RaidCombatLinkage.room_id)
            .outerjoin(RaidRoomLockSnapshot, RaidRoomLockSnapshot.room_id == CanonicalRaidRoom.id)
            .join(RaidBossIncarnation, RaidBossIncarnation.id == CanonicalRaidRoom.incarnation_id)
            .where(RaidCombatLinkage.id == linkage_id)
        )).first()
        if context is None:
            raise RaidContributionError("RAID_LINKAGE_NOT_FOUND", "Raid combat linkage was not found.", 404)
        linkage, room, lock, incarnation = context
        if not linkage.combat_battle_uuid:
            raise RaidContributionError("RAID_CONTRIBUTION_BATTLE_MISSING", "Combat battle identity is missing.", 422)
        battle = await self.session.scalar(select(CombatV2Battle).where(CombatV2Battle.battle_uuid == linkage.combat_battle_uuid))
        manifest = await self.session.scalar(select(CombatV2ReplayManifest).where(CombatV2ReplayManifest.battle_id == battle.id)) if battle is not None else None
        participants = list((await self.session.scalars(select(CombatV2BattleParticipant).where(CombatV2BattleParticipant.battle_id == battle.id).order_by(CombatV2BattleParticipant.team_id, CombatV2BattleParticipant.slot_index, CombatV2BattleParticipant.combatant_id))).all()) if battle is not None else []
        events = list((await self.session.scalars(select(CombatV2BattleEvent).where(CombatV2BattleEvent.battle_id == battle.id).order_by(CombatV2BattleEvent.seq))).all()) if battle is not None else []
        checkpoints = list((await self.session.scalars(select(CombatV2BattleCheckpoint).where(CombatV2BattleCheckpoint.battle_id == battle.id).order_by(CombatV2BattleCheckpoint.tick))).all()) if battle is not None else []
        return linkage, room, lock, incarnation, battle, manifest, participants, events, checkpoints


__all__ = ["RaidContributionError", "ContributionProjection", "RaidContributionService"]
