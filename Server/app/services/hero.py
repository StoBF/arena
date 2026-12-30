# app/services/hero.py
"""
Hero service — v2 (role-based, skill catalog, no training/XP).

CRUD operations, generation orchestration, and relationship loading.
"""

import logging
from sqlalchemy.future import select
from sqlalchemy import func
from datetime import datetime, timedelta
from fastapi import HTTPException
from app.database.models.hero import BodyPartStatus, Hero, HeroCondition, HeroSkill
from app.database.models.models import AuctionLot
from app.core.enums import AuctionStatus
from app.database.models.user import User
from app.services.base_service import BaseService
from app.services.equipment import EquipmentService
from app.services.hero_operational_state import validate_hero_for_deletion
from app.services.hero_activity import assert_idle, require_owner_epoch

logger = logging.getLogger(__name__)
from app.services.hero_generation import generate_hero
from app.schemas.hero import (
    HeroOut,
    HeroRead,
    HeroGenerateRequest,
    HeroStatsOut,
    SkillDetailOut,
    SkillCatalogOut,
    SkillEffectOut,
    HeroTagOut,
    BodyPartOut,
    HeroTitleOut,
    HeroHistoryOut,
    DerivedStatsOut,
)
from app.domain.management_health import health_reference
from app.core.derived_stats import compute_derived_for_hero
from app.core.hero_config import MAX_HEROES
from app.core.events import emit
from app.domain.hero_lifecycle import (
    expr_active_roster_hero,
    expr_deleted_roster_hero,
    expr_hero_counts_toward_account_slot,
    retention_cutoff_utc,
)
from sqlalchemy.orm import joinedload, noload, selectinload


class HeroService(BaseService):

    # ── CRUD ──────────────────────────────────────────────────────

    async def get_hero(
        self,
        hero_id: int,
        only_active: bool = True,
        load_skills: bool = False,
        load_equipment: bool = False,
        load_body_parts: bool = False,
        load_titles: bool = False,
        load_history: bool = False,
        load_tags: bool = False,
        owner_id: int | None = None,
    ):
        """Retrieve a hero, optionally eager-loading relationships."""
        # Locking mutations deliberately noload stats to avoid nullable-join
        # FOR UPDATE. A subsequent response must reload that relationship;
        # otherwise the identity map retains None after a successful commit.
        query = select(Hero).where(Hero.id == hero_id).execution_options(populate_existing=True)
        if owner_id is not None:
            # Keep the owner stable while selectin loaders read private children.
            query = query.where(Hero.owner_id == int(owner_id)).with_for_update(read=True, of=Hero)
        if load_skills:
            query = query.options(selectinload(Hero.skills))
        if load_equipment:
            from app.database.models.models import Equipment
            query = query.options(
                joinedload(Hero.equipment_items).joinedload(Equipment.item)
            )
        if load_body_parts:
            query = query.options(selectinload(Hero.body_parts))
        if load_titles:
            query = query.options(selectinload(Hero.titles))
        if load_history:
            query = query.options(selectinload(Hero.history_entries))
        if load_tags:
            query = query.options(selectinload(Hero.tags))
        if only_active:
            query = query.where(Hero.is_deleted == False)
        result = await self.session.execute(query)
        return result.scalars().first()

    async def list_heroes(self, user_id: int = None, limit: int = 10, offset: int = 0):
        """List heroes with pagination support (canonical active roster: not soft-deleted)."""
        limit = max(1, min(limit, 100))
        offset = max(0, offset)
        owner_filter = Hero.owner_id == int(user_id) if user_id is not None else None
        active_pred = expr_active_roster_hero()

        count_query = select(func.count()).select_from(Hero).where(active_pred)
        if owner_filter is not None:
            count_query = count_query.where(owner_filter)
        total_result = await self.session.execute(count_query)
        total = total_result.scalars().first() or 0

        query = (
            select(Hero)
            .where(active_pred)
            .options(
                joinedload(Hero.stats),
                selectinload(Hero.skills).selectinload(HeroSkill.effects),
                selectinload(Hero.skills).joinedload(HeroSkill.catalog_entry),
                selectinload(Hero.tags),
                selectinload(Hero.body_parts),
                selectinload(Hero.titles),
                selectinload(Hero.history_entries),
            )
        )
        if owner_filter is not None:
            query = query.where(owner_filter).order_by(Hero.id).with_for_update(read=True, of=Hero)
        query = query.limit(limit).offset(offset)
        result = await self.session.execute(query)
        items = result.unique().scalars().all()

        return {
            "items": items,
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    async def list_deleted_heroes(self, user_id: int, limit: int = 10, offset: int = 0):
        """List soft-deleted heroes still within the restore window (canonical deleted roster)."""
        limit = max(1, min(limit, 100))
        offset = max(0, offset)
        uid = int(user_id)
        cutoff = retention_cutoff_utc()
        deleted_pred = expr_deleted_roster_hero(cutoff)

        count_query = (
            select(func.count())
            .select_from(Hero)
            .where(Hero.owner_id == uid, deleted_pred)
        )
        total_result = await self.session.execute(count_query)
        total = total_result.scalars().first() or 0

        query = (
            select(Hero)
            .where(Hero.owner_id == uid, deleted_pred)
            .options(
                joinedload(Hero.stats),
                selectinload(Hero.skills),
                selectinload(Hero.tags),
                selectinload(Hero.body_parts),
                selectinload(Hero.titles),
            )
            .order_by(Hero.deleted_at.desc(), Hero.id)
            .with_for_update(read=True, of=Hero)
            .limit(limit)
            .offset(offset)
        )
        result = await self.session.execute(query)
        items = result.unique().scalars().all()

        return {
            "items": items,
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    async def update_hero(self, hero_id: int, name: str, user_id: int, *, expected_owner_epoch=None):
        uid = int(user_id)
        hero = await self.session.scalar(select(Hero).where(Hero.id == hero_id, Hero.is_deleted == False)
            .with_for_update(of=Hero).execution_options(populate_existing=True))
        if not hero or int(hero.owner_id) != uid:
            raise HTTPException(status_code=404, detail="Hero not found")
        require_owner_epoch(hero, expected_owner_epoch)
        from app.services.hero_operational_state import validate_hero_for_loadout_change
        await validate_hero_for_loadout_change(self.session, hero)
        hero.name = name
        await self.commit_or_rollback()
        await self.session.refresh(hero)
        await emit("cache_invalidate", f"heroes:{uid}*")
        return hero

    async def delete_hero(self, hero_id: int, user_id: int, *, expected_owner_epoch=None):
        uid = int(user_id)
        hid = int(hero_id)
        caller_owned = self.session.in_transaction()
        async with self._txn():
            # Hero.stats uses lazy="joined"; SELECT ... FOR UPDATE must not include a
            # LEFT OUTER JOIN to nullable hero_stats (PostgreSQL: FeatureNotSupported).
            hero_result = await self.session.execute(
                select(Hero)
                .where(Hero.id == hid, Hero.is_deleted == False)
                .options(noload(Hero.stats))
                .with_for_update(of=Hero).execution_options(populate_existing=True)
            )
            hero = hero_result.scalars().first()
            if not hero:
                exists = await self.session.scalar(select(Hero.id).where(Hero.id == hid))
                if exists is None:
                    logger.warning(
                        "hero.delete reject reason=no_row hero_id=%s auth_user_id=%s",
                        hid,
                        uid,
                    )
                else:
                    logger.warning(
                        "hero.delete reject reason=already_soft_deleted hero_id=%s auth_user_id=%s",
                        hid,
                        uid,
                    )
                raise HTTPException(status_code=404, detail="Hero not found or not yours")
            if int(hero.owner_id) != uid:
                logger.warning(
                    "hero.delete reject reason=wrong_owner hero_id=%s auth_user_id=%s owner_id=%s",
                    hid,
                    uid,
                    int(hero.owner_id),
                )
                raise HTTPException(status_code=404, detail="Hero not found or not yours")
            require_owner_epoch(hero, expected_owner_epoch)
            await validate_hero_for_deletion(self.session, hero)
            await EquipmentService(self.session).strip_entire_loadout_to_owner(hid, uid)
            hero.is_deleted = True
            hero.deleted_at = datetime.utcnow()
        await self.session.refresh(hero)
        if not caller_owned:
            await emit("cache_invalidate", f"heroes:{uid}*")
            await emit("cache_invalidate", "auctions:active_lots*")
            await emit("cache_invalidate", "auctions:active*")
        logger.info(
            "hero.delete ok hero_id=%s auth_user_id=%s is_on_auction=%s",
            hid,
            uid,
            getattr(hero, "is_on_auction", None),
        )
        return hero

    async def restore_hero(self, hero_id: int, user_id: int, *, expected_owner_epoch=None):
        caller_owned = self.session.in_transaction()
        uid = int(user_id)
        hid = int(hero_id)
        async with self._txn():
            hero_result = await self.session.execute(
                select(Hero)
                .where(Hero.id == hid)
                .options(noload(Hero.stats))
                .with_for_update(of=Hero).execution_options(populate_existing=True)
            )
            hero = hero_result.scalars().first()
            if not hero:
                logger.warning(
                    "hero.restore reject reason=no_row hero_id=%s auth_user_id=%s",
                    hid,
                    uid,
                )
                raise HTTPException(status_code=404, detail="Hero not found or not yours")
            if not bool(hero.is_deleted):
                logger.warning(
                    "hero.restore reject reason=not_deleted hero_id=%s auth_user_id=%s",
                    hid,
                    uid,
                )
                raise HTTPException(status_code=404, detail="Hero not found or not yours")
            if int(hero.owner_id) != uid:
                logger.warning(
                    "hero.restore reject reason=wrong_owner hero_id=%s auth_user_id=%s owner_id=%s",
                    hid,
                    uid,
                    int(hero.owner_id),
                )
                raise HTTPException(status_code=404, detail="Hero not found or not yours")
            require_owner_epoch(hero, expected_owner_epoch)
            cutoff = datetime.utcnow() - timedelta(days=7)
            if not hero.deleted_at or hero.deleted_at < cutoff:
                raise HTTPException(status_code=400, detail="Restore period expired")
            await assert_idle(self.session, hid)
            # Match sale and treatment order: Hero before the capacity/account lock.
            await self.session.execute(select(User.id).where(User.id == uid).with_for_update())
            other_slots = await self.session.scalar(select(func.count()).select_from(Hero).where(
                Hero.owner_id == uid, Hero.id != hid,
                expr_hero_counts_toward_account_slot(retention_cutoff_utc())))
            if int(other_slots or 0) >= MAX_HEROES:
                raise HTTPException(409, "Maximum heroes limit reached. Free an account slot before restoration.")
            from app.services.hero_operational_state import fetch_hero_operational_snapshot
            engagement = await fetch_hero_operational_snapshot(self.session, hid)
            if engagement.in_queue or engagement.active_room_id or engagement.active_raid_room_id:
                raise HTTPException(409, "Hero still has an active engagement. Resolve it before restoration.")
            hero.is_deleted = False
            hero.deleted_at = None
            still_listed = await self.session.execute(
                select(AuctionLot.id).where(
                    AuctionLot.hero_id == hid,
                    AuctionLot.status == AuctionStatus.ACTIVE.value,
                )
            )
            if still_listed.scalars().first() is None:
                hero.is_on_auction = False
        await self.session.refresh(hero)
        if not caller_owned:
            await emit("cache_invalidate", f"heroes:{uid}*")
        logger.info("hero.restore ok hero_id=%s auth_user_id=%s", hid, uid)
        return hero


    async def heal_hero(self, hero_id: int, user_id: int, *, expected_owner_epoch=None):
        """Restore HP while preserving legacy anatomy and paid treatment orders."""
        from app.services.hero_hp import require_free_heal_allowed, utc_now
        require_free_heal_allowed()
        uid = int(user_id)
        hero = await self.session.scalar(select(Hero).where(Hero.id == hero_id, Hero.is_deleted == False)
                                         .with_for_update(of=Hero).execution_options(populate_existing=True))
        if not hero or int(hero.owner_id) != uid:
            raise HTTPException(status_code=404, detail="Hero not found")
        require_owner_epoch(hero, expected_owner_epoch)
        if hero.is_on_auction:
            raise HTTPException(status_code=409, detail="Cannot heal a hero while listed on auction")
        if hero.is_dead or hero.is_permadead:
            raise HTTPException(status_code=400, detail="Cannot heal a dead hero")
        # Restoring management HP is compatible with treatment of a specific
        # body part. It cannot change that treatment, its payer or its clock.
        await assert_idle(self.session, hero_id, allow_healing=True)
        from app.domain.legacy_hero_health import legacy_condition
        from app.database.models.hero import HeroBodyPart
        parts = (await self.session.scalars(select(HeroBodyPart).where(HeroBodyPart.hero_id == hero_id))).all()
        health = health_reference(hero)
        hero.current_hp = health.max_hp
        if hero.battle_hp_ppm is not None:
            # A share left from the time when the HP switch was on.
            hero.battle_hp_ppm, hero.hp_marked_at = None, utc_now()
        hero.condition = legacy_condition(hero, [part.status for part in parts])
        await self.commit_or_rollback()
        await self.session.refresh(hero)
        await emit("cache_invalidate", f"heroes:{uid}*")
        return hero

    # ── Generation ───────────────────────────────────────────────

    async def generate_and_store(self, owner_id: int, req: HeroGenerateRequest, *, operation_id=None):
        """Atomically create one hero, charge available funds and save its receipt.

        The account lock serializes capacity, funds and duplicate intent checks.
        The HTTP boundary commits any caller-owned transaction before success.
        """
        from decimal import Decimal
        import hashlib
        import json
        from uuid import UUID, uuid4
        from app.database.models.hero_generation import HeroGenerationOperation
        from app.services.accounting import AccountingService

        # Validate direct service callers as well as public HTTP requests.
        req = HeroGenerateRequest.model_validate(req.model_dump())
        key = str(UUID(str(operation_id))) if operation_id is not None else str(uuid4())
        request = req.model_dump(mode="json")
        checksum = hashlib.sha256(json.dumps(request, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        amount = Decimal(req.boost_amount).quantize(Decimal("0.01"))
        oid = int(owner_id)
        caller_owned = self.session.in_transaction()
        async with self._txn():
            user = await self.session.scalar(select(User).where(User.id == oid).with_for_update()
                .execution_options(populate_existing=True))
            if user is None:
                raise HTTPException(404, "User not found")
            receipt = await self.session.scalar(select(HeroGenerationOperation).where(
                HeroGenerationOperation.user_id == oid, HeroGenerationOperation.operation_id == key))
            if receipt is not None:
                if receipt.payload_checksum != checksum:
                    raise HTTPException(409, "Generation operation was used with a different payload")
                return HeroRead.model_validate(receipt.result_json)

            count = await self.session.scalar(select(func.count()).select_from(Hero).where(
                Hero.owner_id == oid, expr_hero_counts_toward_account_slot(retention_cutoff_utc())))
            if count >= MAX_HEROES:
                raise HTTPException(400, "Maximum heroes limit reached")
            if Decimal(user.balance or 0) - Decimal(user.reserved or 0) < amount:
                raise HTTPException(400, "Insufficient available balance for generation")

            # Public requests never supply a seed. Keep the existing generator,
            # entropy source, probability weights and random draw order intact.
            hero = await generate_hero(self.session, oid, locale=req.locale, boost_amount=req.boost_amount)
            ledger = None
            if amount:
                ledger = await AccountingService(self.session).adjust_balance(
                    oid, -amount, "hero_generation_boost", reference_id=hero.id)
            snapshot = await self.get_hero_full(hero.id)
            self.session.add(HeroGenerationOperation(user_id=oid, operation_id=key,
                payload_checksum=checksum, request_json=request, hero_id=hero.id,
                currency_transaction_id=ledger.id if ledger else None, amount=amount,
                balance_after=user.balance, slots_after=count + 1,
                result_json=snapshot.model_dump(mode="json")))
            await self.session.flush()
        if not caller_owned:
            await emit("cache_invalidate", f"heroes:{oid}*")
        return snapshot

    async def generation_operation(self, owner_id: int, operation_id):
        """Owner-scoped immutable reconciliation, including after hero cleanup."""
        from app.database.models.hero_generation import HeroGenerationOperation
        from app.schemas.hero import HeroGenerationOperationRead
        receipt = await self.session.scalar(select(HeroGenerationOperation).where(
            HeroGenerationOperation.user_id == int(owner_id),
            HeroGenerationOperation.operation_id == str(operation_id)))
        if receipt is None:
            raise HTTPException(404, "Generation operation not found")
        return HeroGenerationOperationRead(operation_id=receipt.operation_id,
            request=receipt.request_json, hero=receipt.result_json,
            balance_after=receipt.balance_after, slots_after=receipt.slots_after)

    async def build_hero_read_payload(self, hero: Hero) -> dict:
        """Build the ``HeroRead`` dict from an already-loaded ``Hero`` (single round-trip)."""
        hid = int(hero.id)
        stats_out = None
        if hero.stats:
            stats_out = HeroStatsOut.model_validate(hero.stats, from_attributes=True)

        skills_out: list[SkillDetailOut] = []
        for sk in (hero.skills or []):
            catalog_out = None
            if sk.catalog_entry:
                catalog_out = SkillCatalogOut.model_validate(
                    sk.catalog_entry, from_attributes=True,
                )

            effects_out = [
                SkillEffectOut.model_validate(eff, from_attributes=True)
                for eff in (sk.effects or [])
            ]

            skills_out.append(SkillDetailOut(
                id=sk.id,
                skill_code=sk.skill_code,
                slot_index=sk.slot_index,
                is_signature=sk.is_signature,
                source_type=sk.source_type.value if hasattr(sk.source_type, "value") else str(sk.source_type),
                generation_level=sk.generation_level,
                cost_generation_level=sk.cost_generation_level,
                power_value=sk.power_value,
                duration_value=sk.duration_value,
                cooldown_value=sk.cooldown_value,
                stamina_cost_value=sk.stamina_cost_value,
                radius_value=sk.radius_value,
                upgrade_count=sk.upgrade_count,
                payload_json=sk.payload_json,
                catalog=catalog_out,
                effects=effects_out,
            ))
        tags_out = [
            HeroTagOut.model_validate(t, from_attributes=True)
            for t in (hero.tags or [])
        ]
        body_parts_out = [
            BodyPartOut.model_validate(bp, from_attributes=True)
            for bp in (hero.body_parts or [])
        ]
        titles_out = [
            HeroTitleOut.model_validate(t, from_attributes=True)
            for t in (hero.titles or [])
        ]
        history_out = [
            HeroHistoryOut.model_validate(entry, from_attributes=True)
            for entry in (hero.history_entries or [])
        ]

        derived = compute_derived_for_hero(hero)
        derived_out = DerivedStatsOut(
            max_hp=health_reference(hero).max_hp,
            initiative=derived.initiative,
            accuracy=derived.accuracy,
            evasion=derived.evasion,
            critical_chance=derived.critical_chance,
            critical_resistance=derived.critical_resistance,
            armor_efficiency=derived.armor_efficiency,
            recovery_speed=derived.recovery_speed,
            trauma_resistance=derived.trauma_resistance,
        )

        hero_dict = HeroOut.model_validate(hero, from_attributes=True).model_dump()
        hero_dict.update(owner_epoch=hero.owner_epoch, life_version=hero.life_version,
                         state_version=hero.state_version)
        from app.services.hero_hp import hero_view
        hero_dict["hp_recovery"] = hero_view(hero)
        if hero_dict["hp_recovery"] is not None:
            hero_dict["current_hp"] = hero_dict["hp_recovery"]["current_hp"]
        hero_dict["stats"] = stats_out
        hero_dict["skills"] = skills_out
        hero_dict["tags"] = tags_out
        from app.services.hero_healing_service import HeroHealingService
        health = await HeroHealingService(self.session).project(hero)
        hero_dict["is_healing"] = health["is_healing"]
        hero_dict["condition"] = health["condition"]
        effective = {part["part"]: part["status"] for part in health["body_parts"]}
        for part in body_parts_out:
            part.status = BodyPartStatus(effective.get(part.part_name, part.status))
        hero_dict["body_parts"] = body_parts_out
        hero_dict["titles"] = titles_out
        hero_dict["history"] = history_out
        hero_dict["derived_stats"] = derived_out
        from app.services.hero_equipment_stats import build_hero_equipment_stats
        hero_dict["equipment_stats"] = await build_hero_equipment_stats(self.session, hid)

        from app.services.hero_tactical_biography_service import (
            biography_teaser_from_profile,
            build_tactical_biography,
        )
        from app.services.tactical_market_profile_service import get_hero_tactical_context

        hero_dict["tactical_market_profile"] = None
        hero_dict["tactical_biography"] = None
        hero_dict["tactical_biography_teaser"] = None
        try:
            profile, rollup, _, _ = await get_hero_tactical_context(self.session, hero)
            hero_dict["tactical_market_profile"] = profile
        except Exception as exc:
            logger.warning("tactical_market_profile skipped hero_id=%s: %s", hid, exc)
            profile = None
            rollup = None

        if profile is not None and rollup is not None:
            try:
                bio = await build_tactical_biography(self.session, hero, profile, rollup)
                hero_dict["tactical_biography"] = bio
                hero_dict["tactical_biography_teaser"] = biography_teaser_from_profile(
                    profile, bio.overview.career_summary
                )
            except Exception as exc:
                logger.warning("tactical_biography skipped hero_id=%s: %s", hid, exc)

        return hero_dict

    async def get_hero_full(self, hero_id: int, *, only_active: bool = True, owner_id: int | None = None) -> HeroRead:
        """Return a hero with all related data and derived stats.

        ``only_active=False`` is used right after soft-delete so the response can still
        serialize the deleted row (GET /heroes filters ``is_deleted`` by default).
        """
        hero = await self.get_hero(
            hero_id,
            only_active=only_active,
            owner_id=owner_id,
            load_skills=True,
            load_body_parts=True,
            load_titles=True,
            load_history=True,
            load_tags=True,
        )
        if not hero:
            raise HTTPException(status_code=404, detail="Hero not found")
        return HeroRead(**await self.build_hero_read_payload(hero))

    async def list_heroes_read_models(self, user_id: int, limit: int = 10, offset: int = 0) -> dict:
        """Like ``list_heroes`` but each row is serialized from the ORM instance (GET /heroes fast path)."""
        raw = await self.list_heroes(user_id, limit=limit, offset=offset)
        items: list[HeroRead] = []
        for row in raw["items"]:
            try:
                items.append(HeroRead(**await self.build_hero_read_payload(row)))
            except Exception:
                logger.exception("list_heroes_read_models serialize_failed hero_id=%s", getattr(row, "id", "?"))
                raise
        return {
            "items": items,
            "total": raw["total"],
            "limit": raw["limit"],
            "offset": raw["offset"],
        }

    async def get_total_stats(self, hero_id: int):
        """Return core stats + equipment bonuses + derived stats."""
        hero = await self.get_hero(hero_id, load_equipment=True)
        if not hero:
            raise HTTPException(status_code=404, detail="Hero not found")

        from app.core.generation_config import CORE_STATS

        base_stats = {}
        if hero.stats:
            base_stats = {stat: getattr(hero.stats, stat, 0) or 0 for stat in CORE_STATS}
        else:
            base_stats = {stat: 0 for stat in CORE_STATS}

        # Equipment bonuses
        equipment_bonuses: dict[str, int] = {}
        for eq in hero.equipment_items:
            item = eq.item
            for stat in CORE_STATS:
                bonus = getattr(item, f"bonus_{stat}", 0)
                if bonus:
                    equipment_bonuses[stat] = equipment_bonuses.get(stat, 0) + bonus
                    base_stats[stat] += bonus

        # Compute derived
        derived = compute_derived_for_hero(hero, equipment_bonuses)
        result = dict(base_stats)
        result["derived"] = {
            "max_hp": derived.max_hp,
            "initiative": derived.initiative,
            "accuracy": derived.accuracy,
            "evasion": derived.evasion,
            "critical_chance": derived.critical_chance,
            "critical_resistance": derived.critical_resistance,
            "armor_efficiency": derived.armor_efficiency,
            "recovery_speed": derived.recovery_speed,
            "trauma_resistance": derived.trauma_resistance,
        }
        return result

    async def send_offline_messages(self, user_id: int, websocket: str):
        from app.services.notification import NotificationService
        await NotificationService.send_offline_messages(user_id, websocket)
