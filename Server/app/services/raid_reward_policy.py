"""Immutable lock-time reward policy parsing and deterministic lottery helpers."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Mapping

from app.services.raid_lifecycle import RaidLifecycleError


class RaidRewardPolicyError(RaidLifecycleError):
    def __init__(self, code: str, message: str, status_code: int = 422):
        super().__init__(code, message, status_code)


@dataclass(frozen=True, slots=True)
class RewardEntry:
    key: str
    scope: str
    effect_type: str
    guaranteed: bool
    chance: Decimal
    base_amount: Decimal
    min_quantity: int
    max_quantity: int
    contribution_scaled: bool
    resource_code: str | None
    item_template_id: int | None
    ticket_type: str
    ultra_rare: bool
    payload: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class RewardPolicySnapshot:
    version: str
    schema_version: int
    entries: tuple[RewardEntry, ...]
    contribution_probability_cap: Decimal
    raw: Mapping[str, Any]

    def preview(self) -> list[dict[str, Any]]:
        return [
            {
                "key": entry.key,
                "scope": entry.scope,
                "effect_type": entry.effect_type,
                "guaranteed": entry.guaranteed,
                "base_chance": str(entry.chance),
                "min_quantity": entry.min_quantity,
                "max_quantity": entry.max_quantity,
                "contribution_scaled": entry.contribution_scaled,
                "ultra_rare": entry.ultra_rare,
                **({"item_template_id": entry.item_template_id,
                    "display_name": entry.payload.get("display_name"),
                    "allocation": entry.payload.get("allocation"),
                    "minimum_share": "0.01", "meaningful_action_required": True}
                   if self.raw.get("local_profile") else {}),
            }
            for entry in self.entries
        ]


def deterministic_unit(namespace: str) -> Decimal:
    digest = hashlib.sha256(namespace.encode("utf-8")).digest()
    return Decimal(int.from_bytes(digest[:8], "big")) / Decimal(2**64)


def deterministic_int(namespace: str, minimum: int, maximum: int) -> int:
    if maximum < minimum:
        raise RaidRewardPolicyError("RAID_REWARD_QUANTITY_INVALID", "Reward quantity range is invalid.")
    if maximum == minimum:
        return int(minimum)
    digest = hashlib.sha256(namespace.encode("utf-8")).digest()
    return int(minimum) + int.from_bytes(digest[8:16], "big") % (int(maximum) - int(minimum) + 1)


def validate_local_material_policy(raw: Mapping[str, Any]) -> None:
    """The named local fallback cannot authorize currency or another reward."""
    from app.core.mvp_raid_profile import matches_policy
    from app.services.mvp_raid_input import digest
    material = raw.get("local_material")
    if (not matches_policy(raw) or raw.get("schema_version") != 1
            or raw.get("version") != "mvp-raid-material-v1" or type(material) is not dict
            or type(material.get("template_item_id")) is not int or material["template_item_id"] <= 0
            or material.get("type") != "material" or not isinstance(material.get("name"), str)):
        raise RaidRewardPolicyError("MVP_RAID_REWARD_POLICY_REJECTED", "Invalid frozen local physical-material policy.")
    try:
        checksum = digest(material)
    except (TypeError, ValueError) as exc:
        raise RaidRewardPolicyError("MVP_RAID_REWARD_POLICY_REJECTED", "Invalid frozen local material semantics.") from exc
    entry = dict(key="participant_alloy", scope="PERSONAL", effect_type="PHYSICAL_ITEM",
        item_template_id=material["template_item_id"], quantity=1, min_quantity=1, max_quantity=1,
        guaranteed=True, chance=1, contribution_scaled=False, display_name=material["name"],
        allocation="one_per_distinct_eligible_committed_account")
    if raw.get("material_sha256") != checksum or raw.get("entries") != [entry]:
        raise RaidRewardPolicyError("MVP_RAID_REWARD_POLICY_REJECTED", "Local rewards must be exactly one physical unit per eligible committed account.")


class RaidRewardPolicyResolver:
    """Parse only the immutable reward policy embedded in a lock snapshot."""

    def resolve(self, lock: Any) -> RewardPolicySnapshot:
        snapshot = lock.snapshot_json if isinstance(lock.snapshot_json, Mapping) else {}
        raw = snapshot.get("reward_policy")
        if not isinstance(raw, Mapping):
            raise RaidRewardPolicyError("RAID_REWARD_POLICY_MISSING", "Immutable lock-time reward policy is missing.")
        if "local_profile" in raw:
            validate_local_material_policy(raw)
        boss_state = snapshot.get("boss_state")
        if not isinstance(boss_state, Mapping) or not boss_state.get("identity_id") or not boss_state.get("incarnation_id"):
            raise RaidRewardPolicyError("RAID_REWARD_POLICY_BOSS_SNAPSHOT_MISSING", "Immutable boss identity/incarnation snapshot is missing.")
        schema_version = int(raw.get("schema_version", 0) or 0)
        version = str(raw.get("version") or lock.reward_policy_version or "")
        if schema_version != 1 or not version or str(lock.reward_policy_version) != version:
            raise RaidRewardPolicyError("RAID_REWARD_POLICY_INVALID", "Reward policy schema/version is unsupported.")
        entries_raw = raw.get("entries")
        if not isinstance(entries_raw, list) or not entries_raw:
            raise RaidRewardPolicyError("RAID_REWARD_POLICY_EMPTY", "Reward policy has no reward entries.")
        entries: list[RewardEntry] = []
        seen: set[str] = set()
        allowed_scopes = {"PERSONAL", "CLAN", "COALITION", "ROOM", "ULTRA_RARE"}
        allowed_effects = {"CURRENCY", "RESOURCE", "TICKET", "PHYSICAL_ITEM", "CLAN", "COALITION"}
        for item in entries_raw:
            if not isinstance(item, Mapping):
                raise RaidRewardPolicyError("RAID_REWARD_ENTRY_INVALID", "Reward entry must be an object.")
            key = str(item.get("key") or "").strip()
            scope = str(item.get("scope") or "PERSONAL").upper()
            effect_type = str(item.get("effect_type") or item.get("type") or "").upper()
            if not key or len(key) > 64 or key in seen or scope not in allowed_scopes or effect_type not in allowed_effects:
                raise RaidRewardPolicyError("RAID_REWARD_ENTRY_INVALID", "Reward entry key, scope or effect type is invalid.")
            seen.add(key)
            try:
                chance = Decimal(str(item.get("chance", 1 if item.get("guaranteed", False) else 0)))
                base_amount = Decimal(str(item.get("base_amount", item.get("amount", item.get("quantity", 0)))))
                minimum = int(item.get("min_quantity", item.get("quantity", 1 if effect_type in {"TICKET", "PHYSICAL_ITEM"} else 0)))
                maximum = int(item.get("max_quantity", item.get("quantity", minimum)))
            except Exception as exc:
                raise RaidRewardPolicyError("RAID_REWARD_ENTRY_INVALID", "Reward amount or quantity is invalid.") from exc
            if chance < 0 or chance > 1 or base_amount < 0 or minimum < 0 or maximum < minimum:
                raise RaidRewardPolicyError("RAID_REWARD_ENTRY_INVALID", "Reward amount, chance or quantity is outside policy bounds.")
            resource_code = item.get("resource_code", item.get("resource"))
            resource_code = str(resource_code) if resource_code is not None else None
            template_id = item.get("item_template_id")
            try:
                template_id = int(template_id) if template_id is not None else None
            except Exception as exc:
                raise RaidRewardPolicyError("RAID_REWARD_ENTRY_INVALID", "Physical reward template id is invalid.") from exc
            entries.append(RewardEntry(
                key=key, scope=scope, effect_type=effect_type,
                guaranteed=bool(item.get("guaranteed", False)), chance=chance,
                base_amount=base_amount, min_quantity=minimum, max_quantity=maximum,
                contribution_scaled=bool(item.get("contribution_scaled", False)),
                resource_code=resource_code, item_template_id=template_id,
                ticket_type=str(item.get("ticket_type", "raid_reward")),
                ultra_rare=bool(item.get("ultra_rare", False) or scope == "ULTRA_RARE"),
                payload=dict(item),
            ))
        try:
            cap = Decimal(str(raw.get("contribution_probability_cap", "0.75")))
        except Exception as exc:
            raise RaidRewardPolicyError("RAID_REWARD_POLICY_INVALID", "Contribution probability cap is invalid.") from exc
        if cap <= 0 or cap > 1:
            raise RaidRewardPolicyError("RAID_REWARD_POLICY_INVALID", "Contribution probability cap must be within (0,1].")
        return RewardPolicySnapshot(version, schema_version, tuple(sorted(entries, key=lambda entry: entry.key)), cap, dict(raw))


__all__ = [
    "RaidRewardPolicyError", "RewardEntry", "RewardPolicySnapshot",
    "RaidRewardPolicyResolver", "deterministic_unit", "deterministic_int",
]
