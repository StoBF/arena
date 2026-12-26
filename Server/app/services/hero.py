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
from app.database.models.hero import Hero, HeroCondition, HeroSkill
from app.database.models.models import AuctionLot
from app.core.enums import AuctionStatus
from app.database.models.user import User
from app.services.base_service import BaseService
from app.services.equipment import EquipmentService
from app.services.hero_operational_state import validate_hero_for_deletion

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
    ):
        """Retrieve a hero, optionally eager-loading relationships."""
        query = select(Hero).where(Hero.id == hero_id)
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
            query = query.where(owner_filter)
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
            .order_by(Hero.deleted_at.desc())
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

    async def update_hero(self, hero_id: int, name: str, user_id: int):
        uid = int(user_id)
        hero = await self.get_hero(hero_id)
        if not hero or int(hero.owner_id) != uid:
            raise HTTPException(status_code=404, detail="Hero not found")
        hero.name = name
        await self.commit_or_rollback()
        await self.session.refresh(hero)
        await emit("cache_invalidate", f"heroes:{uid}*")
        return hero

    async def delete_hero(self, hero_id: int, user_id: int):
        uid = int(user_id)
        hid = int(hero_id)
        async with self._txn():
            # Hero.stats uses lazy="joined"; SELECT ... FOR UPDATE must not include a
            # LEFT OUTER JOIN to nullable hero_stats (PostgreSQL: FeatureNotSupported).
            hero_result = await self.session.execute(
                select(Hero)
                .where(Hero.id == hid, Hero.is_deleted == False)
                .options(noload(Hero.stats))
                .with_for_update()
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
            await validate_hero_for_deletion(self.session, hero)
            await EquipmentService(self.session).strip_entire_loadout_to_owner(hid, uid)
            hero.is_deleted = True
            hero.deleted_at = datetime.utcnow()
        await self.session.refresh(hero)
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

    async def restore_hero(self, hero_id: int, user_id: int):
        from sqlalchemy import delete as sql_delete

        from app.database.models.battle import BattleQueueEntry

        uid = int(user_id)
        hid = int(hero_id)
        async with self._txn():
            hero_result = await self.session.execute(
                select(Hero)
                .where(Hero.id == hid)
                .options(noload(Hero.stats))
                .with_for_update()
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
            cutoff = datetime.utcnow() - timedelta(days=7)
            if not hero.deleted_at or hero.deleted_at < cutoff:
                raise HTTPException(status_code=400, detail="Restore period expired")
            # Defensive: stale queue rows should not survive restore
            await self.session.execute(sql_delete(BattleQueueEntry).where(BattleQueueEntry.hero_id == hid))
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
        await emit("cache_invalidate", f"heroes:{uid}*")
        logger.info("hero.restore ok hero_id=%s auth_user_id=%s", hid, uid)
        return hero


    async def heal_hero(self, hero_id: int, user_id: int):
        """Restore hero to full HP and HEALTHY condition."""
        uid = int(user_id)
        hero = await self.get_hero(hero_id, only_active=True)
        if not hero or int(hero.owner_id) != uid:
            raise HTTPException(status_code=404, detail="Hero not found")
        if hero.is_dead or hero.is_permadead:
            raise HTTPException(status_code=400, detail="Cannot heal a dead hero")
        derived = compute_derived_for_hero(hero)
        hero.current_hp = derived.max_hp
        hero.condition = HeroCondition.HEALTHY
        await self.commit_or_rollback()
        await self.session.refresh(hero)
        await emit("cache_invalidate", f"heroes:{uid}*")
        return hero

    # ── Generation ───────────────────────────────────────────────

    async def generate_and_store(self, owner_id: int, req: HeroGenerateRequest):
        """Generate and store hero with atomic transaction.

        Locks the user row, checks hero limit, optionally deducts boost
        currency, generates the hero, and commits atomically.
        """
        from decimal import Decimal
        from app.core.generation_config import BOOST_MAX_SPEND

        boost_amount: int = max(0, min(int(req.boost_amount), BOOST_MAX_SPEND))

        tx = self._txn()
        async with tx:
            # Lock user row to prevent concurrent hero creation
            user_result = await self.session.execute(
                select(User)
                .where(User.id == owner_id)
                .with_for_update()
            )
            user = user_result.scalars().first()
            if not user:
                raise HTTPException(404, "User not found")

            # Deduct boost cost before generation
            if boost_amount > 0:
                if user.balance < Decimal(str(boost_amount)):
                    raise HTTPException(
                        400,
                        f"Insufficient balance: need {boost_amount}, have {user.balance}",
                    )
                user.balance = user.balance - Decimal(str(boost_amount))

            # Check hero limit (active + soft-deleted within retention; see hero_lifecycle)
            oid = int(owner_id)
            cutoff = retention_cutoff_utc()
            slot_pred = expr_hero_counts_toward_account_slot(cutoff)
            res = await self.session.execute(
                select(func.count()).select_from(Hero).where(Hero.owner_id == oid, slot_pred)
            )
            (count,) = res.one()
            if count >= MAX_HEROES:
                audit = await self.session.execute(
                    select(
                        Hero.id,
                        Hero.is_deleted,
                        Hero.deleted_at,
                        Hero.is_on_auction,
                    ).where(Hero.owner_id == oid)
                )
                for row in audit.all():
                    logger.warning(
                        "hero.generate blocked slot_audit user_id=%s hero_id=%s is_deleted=%s "
                        "deleted_at=%s is_on_auction=%s slot_count=%s",
                        oid,
                        row[0],
                        row[1],
                        row[2],
                        row[3],
                        count,
                    )
                raise HTTPException(400, "Maximum heroes limit reached")

            # Generate hero (v2 engine) — pass boost so layers use improved rates
            new_hero = await generate_hero(
                self.session,
                owner_id,
                locale=req.locale,
                seed=req.seed,
                boost_amount=boost_amount,
            )
            # Transaction auto-commits on success

        await self.session.refresh(new_hero)
        await emit("cache_invalidate", f"heroes:{owner_id}*")
        return new_hero

    # ── Read with relationships ──────────────────────────────────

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
            max_hp=derived.max_hp,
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
        hero_dict["stats"] = stats_out
        hero_dict["skills"] = skills_out
        hero_dict["tags"] = tags_out
        hero_dict["body_parts"] = body_parts_out
        hero_dict["titles"] = titles_out
        hero_dict["history"] = history_out
        hero_dict["derived_stats"] = derived_out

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

    async def get_hero_full(self, hero_id: int, *, only_active: bool = True) -> HeroRead:
        """Return a hero with all related data and derived stats.

        ``only_active=False`` is used right after soft-delete so the response can still
        serialize the deleted row (GET /heroes filters ``is_deleted`` by default).
        """
        hero = await self.get_hero(
            hero_id,
            only_active=only_active,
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
