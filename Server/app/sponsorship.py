"""First-party, contextual, nonbillable presentation service.

This module can read room membership. It never imports gameplay services,
changes a room, or writes economy, hero, healing or replay tables.
"""
from datetime import timedelta, timezone
import hashlib
import hmac
import json
from pathlib import Path
import secrets
from urllib.parse import urlsplit

from fastapi import HTTPException
from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.core.config import settings
from app.core.time import utcnow_naive
from app.database.models.battle_room import BattleRoom
from app.database.models.user import User
from app.database.models.sponsorship import (
    Sponsor, SponsorAdminAction, SponsorCampaign, SponsorContextBinding,
    SponsorCreative, SponsorDailyAggregate, SponsorDisplay, SponsorPlacement,
    SponsorPresentation,
)
from app.domain.sponsorship import (
    ALLOWED_CATEGORIES, CONTEXT_PLACEMENTS, DEMO_DISCLOSURES, DISCLOSURES,
    PLACEMENTS, TRANSITIONS,
)

ASSET_ROOT = Path(__file__).resolve().parents[1] / "sponsor_assets"
NONCE_LIFETIME = timedelta(minutes=5)
RAW_RETENTION = timedelta(hours=24)
PRESENTATIONS_PER_MINUTE = 30


def reject(code, status=409):
    raise HTTPException(status, detail={"code": code})


def asset_catalog():
    data = json.loads((ASSET_ROOT / "catalog.json").read_text(encoding="utf-8"))
    result = {}
    for key, entry in data.items():
        path = (ASSET_ROOT / entry["file"]).resolve()
        if path.parent != ASSET_ROOT.resolve() or path.suffix != ".png":
            continue
        if not path.is_file() or path.stat().st_size > 262144:
            continue
        body = path.read_bytes()
        if hashlib.sha256(body).hexdigest() != entry["sha256"] or not body.startswith(b"\x89PNG\r\n\x1a\n"):
            continue
        if not 1 <= entry["width"] <= 1024 or not 1 <= entry["height"] <= 256:
            continue
        result[key] = dict(entry, path=path)
    from app.services.sponsor_asset_storage import uploaded_catalog
    result.update(uploaded_catalog())
    return result


def public_asset(entry):
    return {key: value for key, value in entry.items() if key not in {"path", "file", "license", "uploaded_by_admin_user_id"}}


def _insert(db, model):
    return pg_insert(model) if db.bind.dialect.name == "postgresql" else sqlite_insert(model)


async def ensure_placement_catalog(db):
    """Explicit bootstrap for seed/tests. GET delivery never creates rows."""
    for values in PLACEMENTS.values():
        # Arena identity is catalog metadata, not a column in the legacy table.
        persisted = {key: values[key] for key in ("code", "surface", "formats", "display_rules", "fallback", "max_concurrent")}
        await db.execute(_insert(db, SponsorPlacement).values(**persisted).on_conflict_do_nothing(index_elements=["code"]))


class SponsorshipService:
    def __init__(self, db):
        self.db = db
        self._raid_reference = None
        self._raid_completed_at = None

    async def require_admin(self, user):
        # The legacy auth dependency returns the JWT role. Recheck current DB
        # authority here so revoked administrators cannot keep using that claim.
        row = await self.db.get(User, int(user["user_id"]))
        if row is None or not row.is_active or row.role != "admin":
            reject("SPONSOR_ADMIN_REQUIRED", 403)
        return row.id

    def audit(self, actor_id, action, row):
        self.db.add(SponsorAdminAction(actor_user_id=actor_id, action=action,
            target_type=row.__tablename__, target_id=row.id, target_version=row.version))

    async def sponsor(self, sponsor_id, *, lock=False):
        query = select(Sponsor).where(Sponsor.id == sponsor_id).execution_options(populate_existing=True)
        row = await self.db.scalar(query.with_for_update() if lock else query)
        if row is None:
            reject("SPONSOR_NOT_FOUND", 404)
        return row

    async def campaign(self, campaign_id, *, lock=False):
        query = select(SponsorCampaign).where(SponsorCampaign.id == campaign_id).execution_options(populate_existing=True)
        row = await self.db.scalar(query.with_for_update() if lock else query)
        if row is None:
            reject("SPONSOR_CAMPAIGN_NOT_FOUND", 404)
        return row

    async def create_sponsor(self, actor_id, payload):
        if await self.db.scalar(select(Sponsor.id).where(Sponsor.code == payload.code)):
            reject("SPONSOR_CODE_EXISTS")
        row = Sponsor(**payload.model_dump())
        self.db.add(row)
        await self.db.flush()
        self.audit(actor_id, "create_sponsor", row)
        return self.sponsor_admin(row)

    async def set_sponsor_status(self, actor_id, sponsor_id, payload):
        row = await self.sponsor(sponsor_id, lock=True)
        if row.version != payload.expected_version:
            reject("SPONSOR_VERSION_STALE")
        if row.status != payload.status:
            row.status = payload.status
            row.version += 1
            self.audit(actor_id, "sponsor_" + row.status, row)
        return self.sponsor_admin(row)

    async def create_campaign(self, actor_id, payload):
        sponsor = await self.sponsor(payload.sponsor_id)
        if payload.destination_url and urlsplit(payload.destination_url).hostname not in sponsor.approved_domains:
            reject("SPONSOR_DESTINATION_DOMAIN_NOT_APPROVED", 422)
        if await self.db.scalar(select(SponsorCampaign.id).where(SponsorCampaign.code == payload.code)):
            reject("SPONSOR_CAMPAIGN_CODE_EXISTS")
        row = SponsorCampaign(**payload.model_dump())
        self.db.add(row)
        await self.db.flush()
        self.audit(actor_id, "create_campaign", row)
        return self.campaign_admin(row)

    async def create_creative(self, actor_id, payload):
        campaign = await self.campaign(payload.campaign_id, lock=True)
        if campaign.status != "draft":
            reject("SPONSOR_CAMPAIGN_NOT_DRAFT")
        if payload.locale not in campaign.locales:
            reject("SPONSOR_CREATIVE_LOCALE_NOT_ALLOWED", 422)
        values = payload.model_dump()
        if payload.format == "image":
            entry = asset_catalog().get(payload.asset_key)
            if entry is None:
                reject("SPONSOR_ASSET_NOT_APPROVED", 422)
            sponsor = await self.sponsor(campaign.sponsor_id)
            if entry.get("demo") and not sponsor.demo:
                reject("SPONSOR_DEMO_ASSET_REQUIRES_DISCLOSURE", 422)
            values.update(width=entry["width"], height=entry["height"],
                          media_type=entry["media_type"], content_hash=entry["sha256"])
        else:
            values.update(width=1024, height=256, media_type="text/plain",
                          content_hash=hashlib.sha256(payload.text.encode("utf-8")).hexdigest())
        row = SponsorCreative(**values)
        self.db.add(row)
        await self.db.flush()
        self.audit(actor_id, "create_creative", row)
        return self.creative_admin(row)

    async def review_creative(self, actor_id, creative_id, payload):
        row = await self.db.scalar(select(SponsorCreative).where(SponsorCreative.id == creative_id).with_for_update())
        if row is None:
            reject("SPONSOR_CREATIVE_NOT_FOUND", 404)
        campaign = await self.campaign(row.campaign_id)
        if campaign.status not in {"draft", "pending_review"}:
            reject("SPONSOR_CREATIVE_REVIEW_CLOSED")
        if row.version != payload.expected_version:
            reject("SPONSOR_VERSION_STALE")
        if row.moderation_status != "pending_review":
            reject("SPONSOR_CREATIVE_ALREADY_REVIEWED")
        row.moderation_status = payload.status
        row.review_note = payload.review_note
        row.version += 1
        self.audit(actor_id, "creative_" + payload.status, row)
        return self.creative_admin(row)

    async def transition(self, actor_id, campaign_id, payload):
        row = await self.campaign(campaign_id, lock=True)
        if row.version != payload.expected_version:
            reject("SPONSOR_VERSION_STALE")
        if payload.status not in TRANSITIONS[row.status]:
            reject("SPONSOR_CAMPAIGN_TRANSITION_INVALID")
        creatives = (await self.db.scalars(select(SponsorCreative).where(SponsorCreative.campaign_id == row.id))).all()
        sponsor = await self.sponsor(row.sponsor_id)
        if payload.status == "pending_review" and not creatives:
            reject("SPONSOR_CREATIVE_REQUIRED")
        if payload.status in {"approved", "active"}:
            if sponsor.status != "active" or sponsor.category not in ALLOWED_CATEGORIES or row.ends_at <= utcnow_naive():
                reject("SPONSOR_CAMPAIGN_NOT_ELIGIBLE")
            for locale in row.locales:
                if not any(c.locale == locale and c.moderation_status == "approved" and self.creative_valid(c) for c in creatives):
                    reject("SPONSOR_APPROVED_CREATIVE_REQUIRED")
        if payload.status == "draft" and not payload.review_note:
            reject("SPONSOR_REVIEW_NOTE_REQUIRED", 422)
        row.status = payload.status
        row.version += 1
        self.audit(actor_id, "campaign_" + row.status, row)
        return self.campaign_admin(row)

    @staticmethod
    def creative_valid(row, catalog=None):
        if row.format == "text":
            return bool(row.text) and hashlib.sha256(row.text.encode("utf-8")).hexdigest() == row.content_hash
        entry = (catalog if catalog is not None else asset_catalog()).get(row.asset_key)
        return bool(entry and entry["sha256"] == row.content_hash and row.width == entry["width"] and row.height == entry["height"])

    async def _authorize_raid_context(self, user, payload):
        from app.database.models.raid_canonical import (
            RaidCanonicalRoom, RaidBossIncarnation, RaidBossIdentity, RaidCombatLinkage)
        from app.services.raid_room_access import canonical_room_principal
        room = await self.db.get(RaidCanonicalRoom, payload.raid_room_id)
        if room is None:
            reject("SPONSOR_RAID_ROOM_NOT_FOUND", 404)
        principal = await canonical_room_principal(self.db, room, user)
        if not principal["participant"] and principal["role"] != "admin":
            reject("SPONSOR_RAID_ROOM_PRIVATE", 403)
        incarnation = await self.db.get(RaidBossIncarnation, room.incarnation_id)
        identity = await self.db.get(RaidBossIdentity, incarnation.boss_identity_id) if incarnation else None
        if incarnation is None or identity is None:
            reject("SPONSOR_RAID_IDENTITY_INVALID", 409)
        linkage = await self.db.scalar(select(RaidCombatLinkage).where(RaidCombatLinkage.room_id == room.id))
        self._raid_reference = {"raid_room_id": room.id, "incarnation_id": incarnation.id,
            "boss_identity_id": identity.id, "battle_uuid": linkage.combat_battle_uuid if linkage else None}
        self._raid_completed_at = linkage.completed_at if linkage else None
        return "raid:" + room.id

    async def authorize_context(self, user, payload, now):
        if payload.context == "raid":
            return await self._authorize_raid_context(user, payload)
        if payload.context == "match":
            room = await self.db.get(BattleRoom, payload.room_id)
            if room is None:
                reject("SPONSOR_ROOM_NOT_FOUND", 404)
            if int(user["user_id"]) not in list(room.team_a_ids or []) + list(room.team_b_ids or []):
                await self.require_admin(user)
            return "match:" + str(room.id)
        return ":".join(("daily", now.date().isoformat(), payload.context, payload.locale))

    async def eligible(self, now, locale):
        rows = (await self.db.execute(select(SponsorCampaign, Sponsor).join(Sponsor, Sponsor.id == SponsorCampaign.sponsor_id).where(
            SponsorCampaign.status == "active", SponsorCampaign.starts_at <= now,
            SponsorCampaign.ends_at > now, Sponsor.status == "active"))).all()
        rows = [(campaign, sponsor) for campaign, sponsor in rows
                if locale in campaign.locales and sponsor.category in ALLOWED_CATEGORIES
                and (not campaign.destination_url or urlsplit(campaign.destination_url).hostname in sponsor.approved_domains)]
        ids = [campaign.id for campaign, sponsor in rows]
        creatives = (await self.db.scalars(select(SponsorCreative).where(
            SponsorCreative.campaign_id.in_(ids), SponsorCreative.locale == locale,
            SponsorCreative.moderation_status == "approved").order_by(SponsorCreative.id))).all() if ids else []
        catalog = asset_catalog()
        by_campaign = {}
        for creative in creatives:
            if self.creative_valid(creative, catalog):
                by_campaign.setdefault(creative.campaign_id, creative)
        return [(campaign, sponsor, by_campaign[campaign.id]) for campaign, sponsor in rows if campaign.id in by_campaign]

    @staticmethod
    def choose(rows, context_key, placement):
        candidates = [row for row in rows if placement in row[0].placement_codes]
        return min(candidates, key=lambda row: (-row[0].priority,
            hashlib.sha256((context_key + ":" + str(row[0].id)).encode()).hexdigest())) if candidates else None

    async def context_binding(self, user, payload, *, create=False, force_campaign=None):
        now = utcnow_naive()
        key = await self.authorize_context(user, payload, now)
        if create and self.db.bind.dialect.name == "postgresql":
            lock_key = int.from_bytes(hashlib.sha256(("sponsor-context:" + key).encode()).digest()[:8], "big", signed=True)
            await self.db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock_key})
        binding = await self.db.scalar(select(SponsorContextBinding).where(SponsorContextBinding.context_key == key))
        if binding is not None and binding.assignments and force_campaign is not None:
            reject("SPONSOR_CONTEXT_ALREADY_PINNED")
        if create and (binding is None or not binding.assignments):
            rows = await self.eligible(now, payload.locale)
            if force_campaign is not None:
                rows = [row for row in rows if row[0].id == force_campaign]
                if not rows:
                    reject("SPONSOR_CAMPAIGN_NOT_ELIGIBLE")
            assignments = {}
            for placement in CONTEXT_PLACEMENTS[payload.context]:
                selected = self.choose(rows, key, placement)
                if selected:
                    assignments[placement] = selected[0].id
            if force_campaign is not None and not assignments:
                reject("SPONSOR_CAMPAIGN_PLACEMENT_NOT_ALLOWED")
            if binding is None:
                binding = SponsorContextBinding(context_key=key, context=payload.context,
                    room_id=payload.room_id, assignments=assignments)
                self.db.add(binding)
            elif assignments:
                # A neutral fallback is not an advertiser binding. Permit its
                # first assignment after approval; a nonempty binding is never
                # reallocated, including while paused or after expiry.
                binding.assignments = assignments
                if payload.context == "raid":
                    # For this explicit new namespace, created_at records the
                    # first actual advertiser association, not an earlier
                    # neutral reservation. Existing match history is unchanged.
                    binding.created_at = utcnow_naive()
            await self.db.flush()
        return key, binding

    async def delivery(self, user, payload, *, binding=None, key=None):
        if key is None:
            key, binding = await self.context_binding(user, payload)
        rows = await self.eligible(utcnow_naive(), payload.locale)
        placements = []
        assignments = binding.assignments if binding else {}
        for code in CONTEXT_PLACEMENTS[payload.context]:
            selected = next((row for row in rows if row[0].id == assignments.get(code) and code in row[0].placement_codes), None)
            if selected is None:
                placements.append({"code": code, "fallback": True, "sponsor_name": "ARENA // HERO MANAGER",
                    "disclosure": "", "demo": False, "creative": None, "destination_url": None})
                continue
            campaign, sponsor, creative = selected
            disclosure = DISCLOSURES[payload.locale] + " · " + sponsor.display_name
            if sponsor.demo:
                disclosure += " · " + DEMO_DISCLOSURES[payload.locale]
            placements.append({"code": code, "fallback": False, "campaign_id": campaign.id,
                "creative_id": creative.id, "sponsor_name": sponsor.display_name,
                "advertiser_identity": sponsor.legal_identity or sponsor.display_name,
                "disclosure": disclosure, "demo": sponsor.demo,
                "creative": {"format": creative.format,
                    "asset_url": "/sponsorship/assets/" + creative.content_hash + ".png" if creative.format == "image" else None,
                    "sha256": creative.content_hash, "width": creative.width, "height": creative.height,
                    "alt_text": creative.alt_text, "text": creative.text},
                "destination_url": campaign.destination_url})
        result = {"schema_version": 1, "context_key": key, "context_pinned": binding is not None,
                "placements": placements, "billable": False}
        if payload.context == "raid":
            created = binding.created_at if binding is not None else None
            completed = self._raid_completed_at
            # Advertising assignment keeps its real timestamp. No Raid row or
            # replay is rewritten to pretend an old encounter was sponsored.
            after = False
            if created and completed:
                created_utc = created.replace(tzinfo=timezone.utc) if created.tzinfo is None else created.astimezone(timezone.utc)
                completed_utc = completed.replace(tzinfo=timezone.utc) if completed.tzinfo is None else completed.astimezone(timezone.utc)
                after = created_utc >= completed_utc
            result.update(raid_battle_uuid=self._raid_reference["battle_uuid"],
                raid_reference=dict(self._raid_reference), binding_id=binding.id if binding else None,
                binding_created_at=created.isoformat() + "Z" if created else None,
                raid_assignment_after_combat=after, postcombat_assignment=after,
                created_at=created.isoformat() + "Z" if created else None)
        return result

    @staticmethod
    def subject(user_id, day):
        return hmac.new(settings.JWT_SECRET_KEY.encode(), ("sponsorship-subject-v1:" + day + ":" + str(user_id)).encode(), hashlib.sha256).hexdigest()

    async def prepare(self, user, payload):
        now = utcnow_naive()
        subject = self.subject(user["user_id"], now.date().isoformat())
        if self.db.bind.dialect.name == "postgresql":
            lock_key = int.from_bytes(hashlib.sha256(("sponsor-rate:" + subject).encode()).digest()[:8], "big", signed=True)
            await self.db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock_key})
        recent = await self.db.scalar(select(func.count()).select_from(SponsorPresentation).where(
            SponsorPresentation.subject_hash == subject, SponsorPresentation.created_at >= now - timedelta(minutes=1)))
        if recent >= PRESENTATIONS_PER_MINUTE:
            reject("SPONSOR_PRESENTATION_RATE_LIMIT", 429)
        key, binding = await self.context_binding(user, payload, create=True)
        result = await self.delivery(user, payload, binding=binding, key=key)
        nonce = secrets.token_urlsafe(32)
        assignments = {item["code"]: {"campaign_id": item["campaign_id"], "creative_id": item["creative_id"]}
                       for item in result["placements"] if not item["fallback"]}
        self.db.add(SponsorPresentation(nonce_hash=hashlib.sha256(nonce.encode()).hexdigest(),
            subject_hash=subject, binding_id=binding.id, assignments=assignments,
            expires_at=now + NONCE_LIFETIME, created_at=now))
        for code, assignment in assignments.items():
            await self.aggregate(assignment["campaign_id"], code, now.date().isoformat(), "presentations")
        # Retain only 24h of raw reports/tickets; daily aggregates survive. On
        # quiet servers this is also callable from protected maintenance.
        await self.prune(now)
        result.update(presentation_nonce=nonce, expires_at=(now + NONCE_LIFETIME).isoformat() + "Z",
                      measurement="untrusted_nonbillable", raw_retention_hours=24)
        return result

    async def aggregate(self, campaign_id, placement, day, field):
        statement = _insert(self.db, SponsorDailyAggregate).values(campaign_id=campaign_id,
            placement_code=placement, day=day, presentations=int(field == "presentations"),
            untrusted_displays=int(field == "untrusted_displays"))
        await self.db.execute(statement.on_conflict_do_update(
            index_elements=["campaign_id", "placement_code", "day"],
            set_={field: getattr(SponsorDailyAggregate, field) + 1}))

    async def report(self, user, payload):
        nonce_hash = hashlib.sha256(payload.presentation_nonce.encode()).hexdigest()
        ticket = await self.db.scalar(select(SponsorPresentation).where(
            SponsorPresentation.nonce_hash == nonce_hash).with_for_update())
        if ticket is None or not hmac.compare_digest(ticket.subject_hash,
                self.subject(user["user_id"], ticket.created_at.date().isoformat())):
            reject("SPONSOR_PRESENTATION_INVALID", 403)
        if ticket.expires_at <= utcnow_naive():
            reject("SPONSOR_PRESENTATION_EXPIRED", 410)
        assignment = ticket.assignments.get(payload.placement_code)
        if not assignment:
            reject("SPONSOR_PLACEMENT_NOT_ISSUED", 422)
        values = dict(presentation_id=ticket.id, placement_code=payload.placement_code,
            campaign_id=assignment["campaign_id"], creative_id=assignment["creative_id"],
            validity="untrusted_client_report", billable=False)
        inserted = await self.db.scalar(_insert(self.db, SponsorDisplay).values(**values)
            .on_conflict_do_nothing(index_elements=["presentation_id", "placement_code"]).returning(SponsorDisplay.id))
        if inserted is not None:
            await self.aggregate(assignment["campaign_id"], payload.placement_code,
                ticket.created_at.date().isoformat(), "untrusted_displays")
        return {"accepted": True, "duplicate": inserted is None, "billable": False,
                "validity": "untrusted_client_report"}

    async def prune(self, now=None):
        cutoff = (now or utcnow_naive()) - RAW_RETENTION
        old = select(SponsorPresentation.id).where(SponsorPresentation.created_at < cutoff)
        # Explicit child delete also preserves SQLite fixture behaviour when
        # its connection does not enable foreign-key cascades.
        deleted = await self.db.execute(delete(SponsorDisplay).where(SponsorDisplay.presentation_id.in_(old)))
        tickets = await self.db.execute(delete(SponsorPresentation).where(SponsorPresentation.created_at < cutoff))
        return {"raw_displays_deleted": deleted.rowcount, "raw_presentations_deleted": tickets.rowcount,
                "retention_hours": 24}

    async def stats(self):
        rows = (await self.db.scalars(select(SponsorDailyAggregate).order_by(
            SponsorDailyAggregate.day.desc(), SponsorDailyAggregate.id).limit(1000))).all()
        return {"measurement": "untrusted_client_reports", "billable_impressions": 0,
            "raw_retention_hours": 24, "rows": [{"campaign_id": row.campaign_id,
                "placement_code": row.placement_code, "day": row.day,
                "presentations": row.presentations, "untrusted_displays": row.untrusted_displays} for row in rows]}

    @staticmethod
    def sponsor_admin(row):
        return {name: getattr(row, name) for name in ("id", "code", "display_name", "legal_identity", "category", "status", "approved_domains", "contact_metadata", "demo", "version")}

    @staticmethod
    def campaign_admin(row):
        data = {name: getattr(row, name) for name in ("id", "sponsor_id", "code", "name", "status", "placement_codes", "locales", "priority", "allocation_policy", "destination_url", "contract_reference", "version")}
        data.update(starts_at=row.starts_at.isoformat() + "Z", ends_at=row.ends_at.isoformat() + "Z")
        return data

    @staticmethod
    def creative_admin(row):
        return {name: getattr(row, name) for name in ("id", "campaign_id", "format", "asset_key", "width", "height", "media_type", "content_hash", "alt_text", "text", "locale", "moderation_status", "review_note", "version")}


async def seed_demo_sponsorship(db, admin_user_id):
    """Explicit development/operator command; no startup or player calls.

    Uses the same validation/review transitions as the protected API. Does not
    grant admin, create accounts, overwrite existing campaigns or unpause one.
    The caller owns its transaction and must select a disposable environment.
    """
    from datetime import timezone
    from app.schemas.sponsorship import CampaignIn, CreativeIn, ReviewIn, SponsorIn, TransitionIn
    service = SponsorshipService(db)
    await service.require_admin({"user_id": admin_user_id})
    await ensure_placement_catalog(db)
    specifications = [
        ("nova_circuit", "NOVA CIRCUIT", list(CONTEXT_PLACEMENTS["match"]) + ["hub_banner"]),
        ("forgeworks", "FORGEWORKS STUDIO", ["auction_banner", "hero_generation_banner"]),
        ("restwell", "RESTWELL LAB", ["healing_banner"]),
    ]
    result = []
    now = utcnow_naive().replace(tzinfo=timezone.utc)
    for asset_key, name, placements in specifications:
        code = "demo_" + asset_key
        existing = await db.scalar(select(SponsorCampaign).where(SponsorCampaign.code == code))
        if existing is not None:
            sponsor = await service.sponsor(existing.sponsor_id)
            if not sponsor.demo or sponsor.code != code:
                reject("SPONSOR_DEMO_SEED_CODE_CONFLICT")
            result.append(service.campaign_admin(existing))
            continue
        sponsor = await db.scalar(select(Sponsor).where(Sponsor.code == code))
        if sponsor is None:
            created = await service.create_sponsor(admin_user_id, SponsorIn(
                code=code, display_name=name, category="demo", demo=True))
            sponsor_id = created["id"]
        else:
            if not sponsor.demo:
                reject("SPONSOR_DEMO_SEED_CODE_CONFLICT")
            sponsor_id = sponsor.id
        campaign = await service.create_campaign(admin_user_id, CampaignIn(
            sponsor_id=sponsor_id, code=code, name=name + " / FICTIONAL DEMO",
            starts_at=now - timedelta(minutes=1), ends_at=now + timedelta(days=30),
            placement_codes=list(dict.fromkeys(placements)), locales=["en", "uk", "pl"]))
        for locale in ("en", "uk", "pl"):
            creative = await service.create_creative(admin_user_id, CreativeIn(
                campaign_id=campaign["id"], format="image", asset_key=asset_key,
                alt_text=name + " — " + DEMO_DISCLOSURES[locale], locale=locale))
            await service.review_creative(admin_user_id, creative["id"], ReviewIn(
                expected_version=creative["version"], status="approved",
                review_note="Owned static fictional demo artwork; no commercial contract or gameplay benefit."))
        for status in ("pending_review", "approved", "active"):
            campaign = await service.transition(admin_user_id, campaign["id"], TransitionIn(
                expected_version=campaign["version"], status=status))
        result.append(campaign)
    await db.flush()
    return {"demo": True, "commercial_campaigns_created": 0, "campaigns": result,
            "note": "Fictional demo only. No advertiser account, payment, reward or invoice exists."}
