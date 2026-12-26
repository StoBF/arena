"""Canonical typed reward-effect application for Phase 2E settlements."""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Mapping

from sqlalchemy import select

from app.database.models.battle_room import PlayerResourceInventory
from app.database.models.clan import (
    ClanStorageItem, ClanStorageTransaction, RaidTicket, StorageAction,
    TicketOwnerType,
)
from app.database.models.models import ItemOwnership
from app.database.models.resource import GameResource
from app.services.accounting import AccountingService
from app.services.base_service import BaseService
from app.services.raid_phase2h_faults import inject as phase2h_fault_inject
from app.services.item_ownership import ItemOwnershipError, ItemOwnershipService
from app.services.raid_lifecycle import RaidLifecycleError, now_utc


class RaidRewardEffectError(RaidLifecycleError):
    def __init__(self, code: str, message: str, status_code: int = 422, *, retryable: bool = False):
        super().__init__(code, message, status_code)
        self.retryable = retryable


class RaidRewardEffectService(BaseService):
    """Apply one effect inside the caller-owned settlement transaction."""

    async def apply(self, effect: Any, *, provenance: Mapping[str, Any]) -> dict[str, Any]:
        payload = dict(effect.payload_snapshot or {})
        effect_type = str(getattr(effect.effect_type, "value", effect.effect_type)).upper()
        owner = int(effect.user_id) if effect.user_id is not None else None
        amount = payload.get("amount", payload.get("quantity", 0))
        try:
            numeric_amount = Decimal(str(amount))
        except Exception as exc:
            raise RaidRewardEffectError("RAID_REWARD_EFFECT_AMOUNT_INVALID", "Reward effect amount is invalid.") from exc
        if not numeric_amount.is_finite() or numeric_amount <= 0:
            raise RaidRewardEffectError("RAID_REWARD_EFFECT_AMOUNT_INVALID", "Reward effect amount must be positive.")

        if effect_type == "CURRENCY":
            if owner is None:
                raise RaidRewardEffectError("RAID_REWARD_OWNER_MISSING", "Currency effect requires a player owner.")
            await AccountingService(self.session).adjust_balance(
                owner, numeric_amount, "raid_reward", reference_id=None, field="balance", business_id=effect.effect_key
            )
            result = {"effect_key": effect.effect_key, "effect_type": effect_type, "user_id": owner, "amount": str(numeric_amount)}
        elif effect_type == "RESOURCE":
            if owner is None:
                raise RaidRewardEffectError("RAID_REWARD_OWNER_MISSING", "Resource effect requires a player owner.")
            code = str(payload.get("resource_code") or "").strip()
            resource = await self.session.scalar(select(GameResource).where(GameResource.code == code).with_for_update())
            if resource is None:
                raise RaidRewardEffectError("RAID_REWARD_UNKNOWN_RESOURCE", "Reward policy references an unknown resource.")
            row = await self.session.scalar(select(PlayerResourceInventory).where(PlayerResourceInventory.user_id == owner, PlayerResourceInventory.resource_id == resource.id).with_for_update())
            quantity = int(numeric_amount)
            if quantity <= 0:
                raise RaidRewardEffectError("RAID_REWARD_EFFECT_AMOUNT_INVALID", "Resource quantity must be positive.")
            if row is None:
                row = PlayerResourceInventory(user_id=owner, resource_id=resource.id, quantity=0)
                self.session.add(row)
                await self.session.flush()
            row.quantity = int(row.quantity or 0) + quantity
            result = {"effect_key": effect.effect_key, "effect_type": effect_type, "user_id": owner, "resource_code": code, "quantity": quantity}
        elif effect_type == "TICKET":
            if owner is None:
                raise RaidRewardEffectError("RAID_REWARD_OWNER_MISSING", "Reward ticket effect requires a player owner.")
            ticket = RaidTicket(
                owner_type=TicketOwnerType.user, owner_user_id=owner,
                ticket_type=str(payload.get("ticket_type") or "raid_reward"),
                boss_tier=int(payload.get("boss_tier", 1) or 1),
                tradable=bool(payload.get("tradable", False)), created_at=now_utc().replace(tzinfo=None),
            )
            self.session.add(ticket)
            await self.session.flush()
            result = {"effect_key": effect.effect_key, "effect_type": effect_type, "user_id": owner, "ticket_id": int(ticket.id)}
        elif effect_type == "PHYSICAL_ITEM":
            if owner is None:
                raise RaidRewardEffectError("RAID_REWARD_OWNER_MISSING", "Physical reward effect requires a player owner.")
            template_id = payload.get("item_template_id")
            if template_id is None:
                raise RaidRewardEffectError("RAID_REWARD_ITEM_TEMPLATE_MISSING", "Physical reward template is missing.")
            if "local_material" in payload:
                from app.core.mvp_raid_profile import matches_policy
                from app.services.mvp_raid_input import digest
                from app.services.pvp_material_reward import _material_identity
                frozen = payload["local_material"]
                if (not matches_policy(payload) or type(frozen) is not dict
                        or frozen.get("template_item_id") != template_id
                        or numeric_amount != Decimal("1")):
                    raise RaidRewardEffectError("MVP_RAID_REWARD_POLICY_REJECTED", "Invalid frozen local material effect.")
                current = await _material_identity(self.session, int(template_id), recipe_id=frozen["recipe"]["id"])
                if current != frozen or digest(current) != payload.get("material_sha256"):
                    raise RaidRewardEffectError("MVP_RAID_REWARD_MATERIAL_CHANGED", "Committed material/recipe changed; no alternate grant.")
            try:
                transition = await ItemOwnershipService(self.session).create_reward_item(
                    owner, int(template_id), quantity=int(numeric_amount), provenance=provenance
                )
            except ItemOwnershipError as exc:
                raise RaidRewardEffectError(exc.code, exc.message, exc.status_code, retryable=exc.code in {"WAREHOUSE_CELL_OCCUPIED"}) from exc
            effect.physical_item_ownership_id = int((await self.session.scalar(select(ItemOwnership.id).where(ItemOwnership.item_instance_id == transition.item_instance_id))))
            phase2h_fault_inject("physical_item_materialization")
            result = {"effect_key": effect.effect_key, "effect_type": effect_type, "user_id": owner, "item_instance_id": transition.item_instance_id, "ownership_id": effect.physical_item_ownership_id, "warehouse_x": transition.warehouse_x, "warehouse_y": transition.warehouse_y, "ownership_version": transition.version, "quantity": int(numeric_amount), "delivery": "overflow" if transition.warehouse_x is None else "warehouse"}
        elif effect_type in {"CLAN", "COALITION"}:
            clan_id = int(effect.clan_id) if effect.clan_id is not None else None
            if clan_id is None:
                raise RaidRewardEffectError("RAID_REWARD_CLAN_OWNER_MISSING", "Clan reward effect has no canonical clan owner.")
            item_type = str(payload.get("item_type") or "resource")
            item_id = int(payload.get("item_id") or 0)
            if item_id <= 0 and payload.get("resource_code"):
                resource = await self.session.scalar(
                    select(GameResource).where(GameResource.code == str(payload["resource_code"])).with_for_update()
                )
                if resource is None:
                    raise RaidRewardEffectError("RAID_REWARD_UNKNOWN_RESOURCE", "Reward policy references an unknown resource.")
                item_id = int(resource.id)
            if item_id <= 0:
                raise RaidRewardEffectError("RAID_REWARD_CLAN_ITEM_INVALID", "Clan reward item identity is invalid.")
            quantity = int(numeric_amount)
            row = await self.session.scalar(select(ClanStorageItem).where(ClanStorageItem.clan_id == clan_id, ClanStorageItem.item_type == item_type, ClanStorageItem.item_id == item_id).with_for_update())
            if row is None:
                row = ClanStorageItem(clan_id=clan_id, item_type=item_type, item_id=item_id, quantity=0, reserved_quantity=0)
                self.session.add(row)
                await self.session.flush()
            row.quantity = int(row.quantity or 0) + quantity
            self.session.add(ClanStorageTransaction(clan_id=clan_id, actor_user_id=None, action_type=StorageAction.deposit, item_type=item_type, item_id=item_id, quantity=quantity, note=f"raid_reward:{effect.effect_key}"))
            result = {"effect_key": effect.effect_key, "effect_type": effect_type, "clan_id": clan_id, "item_type": item_type, "item_id": item_id, "quantity": quantity}
        else:
            raise RaidRewardEffectError("RAID_REWARD_EFFECT_TYPE_INVALID", "Unsupported reward effect type.")

        effect.state = "APPLIED"
        effect.applied_at = now_utc()
        return result


__all__ = ["RaidRewardEffectError", "RaidRewardEffectService"]
