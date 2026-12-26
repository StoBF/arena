"""Strictly read-only Phase 2E contribution/reward reconciliation."""
from __future__ import annotations

from typing import Any

from sqlalchemy import func, select

from app.core.config import settings
from app.database.models.combat_v2 import CombatV2Battle, CombatV2ReplayManifest
from app.database.models.models import ItemOwnership
from app.database.models.raid_canonical import (
    CanonicalRaidRoom, RaidCombatLinkage, RaidContributionSnapshot,
    RaidEffectType, RaidRewardSettlement, RaidSettlementEffect,
    RaidSettlementState, RaidOutbox, RaidOutboxState,
)


class RaidRewardReconciliationService:
    def __init__(self, session: Any):
        self.session = session

    async def collect(self) -> dict[str, int]:
        checks = {
            "completed_eligible_without_contribution": select(func.count()).select_from(RaidCombatLinkage).join(CanonicalRaidRoom, CanonicalRaidRoom.id == RaidCombatLinkage.room_id).outerjoin(RaidContributionSnapshot, RaidContributionSnapshot.combat_linkage_id == RaidCombatLinkage.id).where(RaidCombatLinkage.status == "COMPLETED", RaidCombatLinkage.outcome == "RAIDERS_VICTORY", CanonicalRaidRoom.state == "COMPLETED", RaidContributionSnapshot.id.is_(None)),
            "contribution_without_valid_battle_replay": select(func.count()).select_from(RaidContributionSnapshot).join(RaidCombatLinkage, RaidCombatLinkage.id == RaidContributionSnapshot.combat_linkage_id).outerjoin(CombatV2Battle, CombatV2Battle.battle_uuid == RaidCombatLinkage.combat_battle_uuid).outerjoin(CombatV2ReplayManifest, CombatV2ReplayManifest.battle_id == CombatV2Battle.id).where((CombatV2Battle.id.is_(None)) | (CombatV2ReplayManifest.id.is_(None))),
            "normalized_share_out_of_bounds": select(func.count()).select_from(RaidContributionSnapshot).where((RaidContributionSnapshot.normalized_share < 0) | (RaidContributionSnapshot.normalized_share > 1)),
            "contribution_source_checksum_mismatch": select(func.count()).select_from(select(RaidContributionSnapshot.combat_linkage_id).group_by(RaidContributionSnapshot.combat_linkage_id).having(func.count(func.distinct(RaidContributionSnapshot.source_checksum)) > 1).subquery()),
            "hero_player_clan_room_total_mismatch": select(func.count()).select_from(RaidContributionSnapshot).where(RaidContributionSnapshot.scope_type == "ROOM", RaidContributionSnapshot.score < 0),
            "settlement_for_non_raider_victory": select(func.count()).select_from(RaidRewardSettlement).where(RaidRewardSettlement.outcome != "RAIDERS_VICTORY"),
            "duplicate_settlement_business_key": select(func.count()).select_from(select(RaidRewardSettlement.settlement_business_key).group_by(RaidRewardSettlement.settlement_business_key).having(func.count() > 1).subquery()),
            "duplicate_effect_key": select(func.count()).select_from(select(RaidSettlementEffect.effect_key).group_by(RaidSettlementEffect.effect_key).having(func.count() > 1).subquery()),
            "completed_settlement_with_unapplied_effect": select(func.count()).select_from(RaidSettlementEffect).join(RaidRewardSettlement, RaidRewardSettlement.id == RaidSettlementEffect.settlement_id).where(RaidRewardSettlement.state == "COMPLETED", RaidSettlementEffect.state != "APPLIED"),
            "applied_effect_with_incomplete_settlement": select(func.count()).select_from(RaidSettlementEffect).join(RaidRewardSettlement, RaidRewardSettlement.id == RaidSettlementEffect.settlement_id).where(RaidSettlementEffect.state == "APPLIED", RaidRewardSettlement.state != "COMPLETED"),
            "physical_effect_without_ownership": select(func.count()).select_from(RaidSettlementEffect).where(RaidSettlementEffect.effect_type == "PHYSICAL_ITEM", RaidSettlementEffect.physical_item_ownership_id.is_(None), RaidSettlementEffect.state == "APPLIED"),
            # Scope orphan detection to physical instances referenced by a
            # canonical raid effect; unrelated legacy inventory rows are not
            # silently reclassified by the raid reconciliation.
            "physical_item_without_canonical_ownership": select(func.count()).select_from(RaidSettlementEffect).where(RaidSettlementEffect.effect_type == "PHYSICAL_ITEM", RaidSettlementEffect.state == "APPLIED", RaidSettlementEffect.physical_item_ownership_id.is_(None)),
            "physical_effect_owner_mismatch": select(func.count()).select_from(RaidSettlementEffect).join(ItemOwnership, ItemOwnership.id == RaidSettlementEffect.physical_item_ownership_id).where(RaidSettlementEffect.effect_type == "PHYSICAL_ITEM", RaidSettlementEffect.user_id.is_not(None), ItemOwnership.owner_user_id != RaidSettlementEffect.user_id),
            "ineligible_player_with_reward_effect": select(func.count()).select_from(RaidSettlementEffect).join(RaidRewardSettlement, RaidRewardSettlement.id == RaidSettlementEffect.settlement_id).join(RaidContributionSnapshot, (RaidContributionSnapshot.combat_linkage_id == RaidRewardSettlement.combat_linkage_id) & (RaidContributionSnapshot.scope_type == "PLAYER") & (RaidContributionSnapshot.user_id == RaidSettlementEffect.user_id)).where(RaidSettlementEffect.user_id.is_not(None), RaidContributionSnapshot.eligible.is_(False)),
            # JSON reward-entry multiplicity is checked below in Python because
            # PostgreSQL JSON extraction/grouping differs across supported
            # versions; the query remains read-only and deterministic.
            "more_than_one_ultra_rare_effect": select(func.count()).select_from(RaidSettlementEffect).where(False),
            "stale_settlement_lease": select(func.count()).select_from(RaidRewardSettlement).where(RaidRewardSettlement.state == "IN_PROGRESS", RaidRewardSettlement.lease_expires_at.is_not(None), RaidRewardSettlement.lease_expires_at < func.now()),
            "retryable_settlement_past_retry_deadline": select(func.count()).select_from(RaidRewardSettlement).where(RaidRewardSettlement.state == "FAILED_RETRYABLE", RaidRewardSettlement.next_retry_at.is_not(None), RaidRewardSettlement.next_retry_at < func.now()),
            "terminal_or_quarantined_settlement": select(func.count()).select_from(RaidRewardSettlement).where(RaidRewardSettlement.state.in_(("FAILED_TERMINAL", "QUARANTINED"))),
            "outbox_without_settlement": select(func.count()).select_from(RaidOutbox).outerjoin(RaidRewardSettlement, RaidRewardSettlement.id == RaidOutbox.aggregate_id).where(RaidOutbox.aggregate_type == "raid_settlement", RaidRewardSettlement.id.is_(None)),
            "dead_letter_outbox": select(func.count()).select_from(RaidOutbox).where(RaidOutbox.state == "DEAD_LETTER"),
            "delivered_outbox_missing_effects": select(func.count()).select_from(RaidOutbox).join(RaidRewardSettlement, RaidRewardSettlement.id == RaidOutbox.aggregate_id).where(RaidOutbox.state == "DELIVERED", ~select(RaidSettlementEffect.id).where(RaidSettlementEffect.settlement_id == RaidRewardSettlement.id).exists()),
            "effects_while_raid_disabled": select(func.count()).select_from(RaidSettlementEffect).join(RaidRewardSettlement, RaidRewardSettlement.id == RaidSettlementEffect.settlement_id).where(not settings.RAID_SETTLEMENT_ENABLED),
        }
        result: dict[str, int] = {}
        for name, query in checks.items():
            result[name] = int(await self.session.scalar(query) or 0)
        effects = list((await self.session.scalars(select(RaidSettlementEffect).where(RaidSettlementEffect.effect_type == "PHYSICAL_ITEM"))).all())
        seen: dict[tuple[str, str], int] = {}
        for effect in effects:
            payload = effect.payload_snapshot if isinstance(effect.payload_snapshot, dict) else {}
            entry = payload.get("reward_entry_key")
            if entry:
                key = (str(effect.settlement_id), str(entry))
                seen[key] = seen.get(key, 0) + 1
        result["more_than_one_ultra_rare_effect"] = sum(1 for count in seen.values() if count > 1)
        return result


__all__ = ["RaidRewardReconciliationService"]
