"""Read-only combat reference and immutable, nonbillable board presentations.

A best-effort post-commit task attempts pre-fight binding. Failures never affect a
battle; after the QUEUED boundary an absent binding always stays neutral.
"""
import hashlib

from sqlalchemy import select, text

from app.core.time import utcnow_naive
from app.database.models.combat_execution import CombatExecutionJob
from app.database.models.sponsorship import Sponsor, SponsorBoardBinding, SponsorCampaign, SponsorCreative
from app.domain.sponsorship import BOARD_ARENAS, BOARD_CATALOG_VERSION, DEMO_DISCLOSURES, DISCLOSURES
from app.services.sponsorship import SponsorshipService, asset_catalog

ROTATION_INTERVAL_MS = 15000
MAX_ROTATION_CREATIVES = 4


class SponsorBoards:
    def __init__(self, db):
        self.db = db

    async def _job(self, user, payload, lock=False):
        service = SponsorshipService(self.db)
        key = await service.authorize_context(user, payload, utcnow_naive())
        if payload.context == "match":
            query = select(CombatExecutionJob).where(CombatExecutionJob.room_id == payload.room_id).order_by(CombatExecutionJob.created_at.desc()).limit(1)
        else:
            battle = service._raid_reference["battle_uuid"]
            if not battle:
                return key, None
            query = select(CombatExecutionJob).where(CombatExecutionJob.battle_uuid == battle)
        if lock:
            query = query.with_for_update()
        return key, await self.db.scalar(query.execution_options(populate_existing=True))

    @staticmethod
    def _identity(job):
        if not job or not isinstance(job.payload, dict):
            return None, None, None
        initial = job.payload.get("initial_state", {})
        arena_id = initial.get("arena_id")
        try:
            version = int(initial.get("arena_version"))
        except (TypeError, ValueError):
            return arena_id, None, None
        definition = BOARD_ARENAS.get(arena_id)
        if not definition or version != definition["revision"]:
            definition = None
        return arena_id, version, definition

    async def _available(self):
        # Compatible old installations have no board table and stay neutral.
        if self.db.bind.dialect.name != "postgresql":
            return True
        return bool(await self.db.scalar(text("SELECT to_regclass('public.sponsor_board_bindings')")))

    async def freeze_admitted(self, battle_uuid):
        if not await self._available():
            return False
        # SKIP LOCKED ensures sponsorship never delays the worker's claim.
        job = await self.db.scalar(select(CombatExecutionJob).where(
            CombatExecutionJob.battle_uuid == battle_uuid).with_for_update(skip_locked=True))
        arena_id, version, definition = self._identity(job)
        if not job or not definition or job.state != "QUEUED":
            return False
        existing = await self.db.get(SponsorBoardBinding, job.battle_uuid)
        if existing is not None:
            return True
        now = utcnow_naive()
        rows = (await self.db.execute(select(SponsorCampaign, Sponsor).join(Sponsor, Sponsor.id == SponsorCampaign.sponsor_id).where(
            SponsorCampaign.status == "active", SponsorCampaign.starts_at <= now,
            SponsorCampaign.ends_at > now, Sponsor.status == "active"))).all()
        rows.sort(key=lambda row: (-row[0].priority, hashlib.sha256((job.battle_uuid + ":" + str(row[0].id)).encode()).hexdigest(), row[0].id))
        ids = [campaign.id for campaign, _ in rows]
        creatives = (await self.db.scalars(select(SponsorCreative).where(
            SponsorCreative.campaign_id.in_(ids), SponsorCreative.format == "image",
            SponsorCreative.moderation_status == "approved").order_by(SponsorCreative.id))).all() if ids else []
        catalog = asset_catalog()
        variants = {}
        for creative in creatives:
            if creative.width == 4 * creative.height and SponsorshipService.creative_valid(creative, catalog):
                choices = variants.setdefault(creative.campaign_id, {}).setdefault(creative.locale, [])
                if len(choices) < MAX_ROTATION_CREATIVES:
                    choices.append(creative.id)
        assignments, used = {}, set()
        for slot in definition["slots"]:
            for campaign, sponsor in rows:
                choices = variants.get(campaign.id, {})
                if (campaign.id not in used and slot in campaign.placement_codes and
                        all(locale in choices for locale in campaign.locales)):
                    assignments[slot] = {"campaign_id": campaign.id,
                        "creatives": {locale: ids[0] for locale, ids in choices.items()},
                        "playlists": choices, "rotation_interval_ms": ROTATION_INTERVAL_MS}
                    used.add(campaign.id)
                    break
            else:
                assignments[slot] = None
        self.db.add(SponsorBoardBinding(battle_uuid=job.battle_uuid, arena_id=arena_id,
            arena_revision=version, catalog_version=BOARD_CATALOG_VERSION, assignments=assignments))
        await self.db.flush()
        return True

    async def delivery(self, user, payload):
        key, job = await self._job(user, payload)
        return await self._delivery(key, job, payload.locale)

    async def _delivery(self, key, job, locale):
        arena_id, version, definition = self._identity(job)
        binding = await self.db.get(SponsorBoardBinding, job.battle_uuid) if job and await self._available() else None
        if binding and (binding.arena_id != arena_id or binding.arena_revision != version or
                        binding.catalog_version != BOARD_CATALOG_VERSION):
            binding = None
        now = utcnow_naive()
        catalog = asset_catalog() if binding else {}
        boards = []
        ttl = 60
        for slot in definition["slots"] if definition else ():
            item = {"slot_id": slot, "fallback": True, "creative": None,
                    "sponsor_name": "ARENA // HERO MANAGER", "disclosure": "", "demo": False}
            frozen = (binding.assignments or {}).get(slot) if binding else None
            if frozen:
                # Keeping frozen identity visible makes withdrawal auditable; no
                # later campaign can ever replace it in this encounter.
                item["campaign_id"] = frozen["campaign_id"]
                campaign = await self.db.get(SponsorCampaign, frozen["campaign_id"], populate_existing=True)
                sponsor = await self.db.get(Sponsor, campaign.sponsor_id, populate_existing=True) if campaign else None
                variants = frozen.get("playlists", frozen.get("creatives", {}))
                selected_locale = next((name for name in (locale, "en", "uk", "pl") if name in variants), None)
                ids = variants.get(selected_locale, [])
                if isinstance(ids, int):
                    ids = [ids]  # Existing immutable 0056 bindings remain valid.
                eligible = bool(campaign and sponsor and campaign.status == "active" and sponsor.status == "active"
                    and campaign.starts_at <= now < campaign.ends_at)
                if eligible:
                    remaining = int((campaign.ends_at - now).total_seconds())
                    if remaining > 0:
                        ttl = min(ttl, remaining)
                        disclosure = DISCLOSURES[locale] + " | " + sponsor.display_name
                        if sponsor.demo:
                            disclosure += " | " + DEMO_DISCLOSURES[locale]
                        playlist = []
                        for creative_id in ids[:MAX_ROTATION_CREATIVES]:
                            creative = await self.db.get(SponsorCreative, creative_id, populate_existing=True)
                            if not (creative and creative.campaign_id == campaign.id and creative.moderation_status == "approved"
                                    and creative.format == "image" and creative.width == 4 * creative.height
                                    and SponsorshipService.creative_valid(creative, catalog)):
                                # Preserve position: a failed member is neutral during its
                                # interval, never a different image or a shifted schedule.
                                playlist.append(None)
                                continue
                            playlist.append({"asset_url": "/sponsorship/assets/" + creative.content_hash + ".png",
                                "sha256": creative.content_hash, "width": creative.width, "height": creative.height,
                                "media_type": "image/png", "alt_text": creative.alt_text, "locale": selected_locale})
                        if playlist and any(playlist):
                            item.update(fallback=False, sponsor_name=sponsor.display_name, disclosure=disclosure, demo=sponsor.demo,
                                creative=playlist[0], rotation={"rule": "battle_clock_v1", "interval_ms": ROTATION_INTERVAL_MS,
                                    "creatives": playlist})
            boards.append(item)
        return {"schema_version": 1, "catalog_version": BOARD_CATALOG_VERSION, "context_key": key,
            "arena_id": arena_id, "arena_revision": version, "bound": binding is not None,
            "validity_seconds": ttl, "boards": boards, "billable": False}


def schedule_admission_binding(session, battle_uuid):
    """Post-commit best effort; neither an ad nor a task is required for play."""
    import asyncio
    import logging
    from sqlalchemy import event
    fired = False

    async def work():
        from app.database.session import AsyncSessionLocal
        async with AsyncSessionLocal() as separate:
            await SponsorBoards(separate).freeze_admitted(battle_uuid)
            await separate.commit()

    async def guarded():
        try:
            await asyncio.wait_for(work(), timeout=2.0)
        except Exception:
            logging.getLogger(__name__).warning("Physical sponsor assignment unavailable; using neutral panels", exc_info=True)

    def committed(sync_session):
        nonlocal fired
        if fired or sync_session.in_nested_transaction():
            return
        fired = True
        try:
            asyncio.get_running_loop().create_task(guarded())
        except RuntimeError:
            pass

    event.listen(session.sync_session, "after_commit", committed)


async def freeze_before_claim(session, battle_uuid):
    """Close the post-commit race while the claimant already owns the job lock.

    A savepoint and one-second bound keep optional presentation failure from
    aborting a combat claim. Existing bindings remain immutable on retries.
    """
    import asyncio
    import logging
    try:
        async with session.begin_nested():
            await asyncio.wait_for(SponsorBoards(session).freeze_admitted(battle_uuid), timeout=1.0)
    except Exception:
        logging.getLogger(__name__).warning("Physical sponsor pre-claim assignment unavailable; using neutral panels", exc_info=True)
