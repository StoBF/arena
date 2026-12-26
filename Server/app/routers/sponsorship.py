"""Optional sponsorship transport. No game endpoint depends on this router."""
import asyncio
import re
from pathlib import Path

from fastapi import APIRouter, Depends, Query, Request, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from starlette.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from slowapi import Limiter
from slowapi.util import get_remote_address

from app.auth import get_current_user_info
from app.database.session import get_session
from app.database.models.sponsorship import Sponsor, SponsorAdminAction, SponsorCampaign, SponsorCreative, SponsorPlacement
from app.domain.sponsorship import BOARD_ARENAS, BOARD_CATALOG_VERSION, PLACEMENTS
from app.schemas.sponsorship import (
    BindingIn, CampaignIn, CreativeIn, DisplayIn, PresentationIn, ReviewIn,
    SponsorIn, SponsorStatusIn, TransitionIn,
)
from app.services.sponsorship import (
    SponsorshipService, asset_catalog, public_asset, reject,
)

from app.services.sponsor_asset_storage import AssetError, MAX_UPLOAD_BYTES, register_upload, decoder_failure_details

router = APIRouter(prefix="/sponsorship", tags=["Sponsorship"])
limiter = Limiter(key_func=get_remote_address)
_upload_slots = asyncio.Semaphore(2)


@router.get("/status")
async def status(db: AsyncSession = Depends(get_session)):
    from app.services.sponsor_readiness import advertising_readiness
    return await advertising_readiness(db)


async def admin(user=Depends(get_current_user_info), db: AsyncSession = Depends(get_session)):
    return await SponsorshipService(db).require_admin(user)


async def commit(db, operation):
    try:
        result = await operation
        await db.commit()
        return result
    except IntegrityError:
        await db.rollback()
        reject("SPONSOR_COMMAND_CONFLICT")
    except Exception:
        await db.rollback()
        raise


@router.get("/placements")
@limiter.limit("60/minute")
async def placements(request: Request, context: str = Query(...), locale: str = "en",
        room_id: int | None = None, raid_room_id: str | None = None, user=Depends(get_current_user_info), db: AsyncSession = Depends(get_session)):
    # Explicit Pydantic validation on query data provides the same strict
    # context/room/locale contract as preparation without creating any rows.
    from fastapi.exceptions import RequestValidationError
    from pydantic import ValidationError
    try:
        payload = PresentationIn(context=context, locale=locale, room_id=room_id, raid_room_id=raid_room_id)
    except ValidationError as exc:
        raise RequestValidationError(exc.errors()) from exc
    return await SponsorshipService(db).delivery(user, payload)


@router.get("/boards")
@limiter.limit("60/minute")
async def boards(request: Request, context: str, locale: str = "en", room_id: int | None = None,
        raid_room_id: str | None = None, user=Depends(get_current_user_info), db: AsyncSession = Depends(get_session)):
    from fastapi.exceptions import RequestValidationError
    from pydantic import ValidationError
    from app.services.sponsor_boards import SponsorBoards
    try:
        payload = PresentationIn(context=context, locale=locale, room_id=room_id, raid_room_id=raid_room_id)
    except ValidationError as exc:
        raise RequestValidationError(exc.errors()) from exc
    if payload.context not in ("match", "raid"):
        reject("SPONSOR_BOARD_CONTEXT_INVALID", 422)
    return await SponsorBoards(db).delivery(user, payload)


@router.post("/presentations")
@limiter.limit("60/minute")
async def prepare(request: Request, payload: PresentationIn, user=Depends(get_current_user_info), db: AsyncSession = Depends(get_session)):
    return await commit(db, SponsorshipService(db).prepare(user, payload))


@router.post("/displays")
@limiter.limit("120/minute")
async def display(request: Request, payload: DisplayIn, user=Depends(get_current_user_info), db: AsyncSession = Depends(get_session)):
    return await commit(db, SponsorshipService(db).report(user, payload))


@router.get("/assets/{filename}")
async def asset(filename: str, db: AsyncSession = Depends(get_session)):
    if not re.fullmatch(r"[0-9a-f]{64}\.png", filename):
        reject("SPONSOR_ASSET_NOT_FOUND", 404)
    entry = next((entry for entry in asset_catalog().values() if entry["sha256"] + ".png" == filename), None)
    if entry is None:
        reject("SPONSOR_ASSET_NOT_FOUND", 404)
    if entry.get("uploaded"):
        reviewed = await db.scalar(select(SponsorCreative.id).join(SponsorCampaign,
            SponsorCampaign.id == SponsorCreative.campaign_id).where(
                SponsorCreative.content_hash == entry["sha256"],
                SponsorCreative.asset_key == entry["sha256"],
                SponsorCreative.moderation_status == "approved",
                SponsorCampaign.status.in_(("approved", "active", "paused", "expired"))).limit(1))
        if reviewed is None:
            reject("SPONSOR_ASSET_NOT_FOUND", 404)
    return FileResponse(entry["path"], media_type="image/png", headers={
        "Cache-Control": "public, max-age=86400, immutable", "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'"})


@router.get("/admin", response_class=HTMLResponse, include_in_schema=False)
async def console():
    # The page is a static shell. All data/actions require current DB admin
    # authorization. Tokens are held only in memory and are never in URLs.
    return HTMLResponse((Path(__file__).resolve().parents[1] / "sponsor_assets" / "admin.html").read_text(encoding="utf-8"), headers={
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
        "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"})


@router.get("/admin/console.js", include_in_schema=False)
async def console_script():
    return FileResponse(Path(__file__).resolve().parents[1] / "sponsor_assets" / "admin.js", media_type="text/javascript", headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@router.get("/admin/console.css", include_in_schema=False)
async def console_style():
    return FileResponse(Path(__file__).resolve().parents[1] / "sponsor_assets" / "admin.css", media_type="text/css", headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@router.get("/admin/arena-guides/{arena_id}.png", include_in_schema=False)
async def arena_guide(arena_id: str, actor=Depends(admin)):
    if arena_id not in BOARD_ARENAS:
        reject("SPONSOR_ARENA_GUIDE_NOT_FOUND", 404)
    path = Path(__file__).resolve().parents[1] / "sponsor_assets" / "arena_guides" / (arena_id + ".png")
    if not path.is_file():
        reject("SPONSOR_ARENA_GUIDE_NOT_FOUND", 404)
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@router.get("/admin/catalog")
async def catalog(actor=Depends(admin), db: AsyncSession = Depends(get_session)):
    from app.services.sponsor_readiness import advertising_readiness
    service = SponsorshipService(db)
    sponsors = (await db.scalars(select(Sponsor).order_by(Sponsor.id).limit(500))).all()
    campaigns = (await db.scalars(select(SponsorCampaign).order_by(SponsorCampaign.id).limit(500))).all()
    creatives = (await db.scalars(select(SponsorCreative).order_by(SponsorCreative.id).limit(1000))).all()
    actions = (await db.scalars(select(SponsorAdminAction).order_by(SponsorAdminAction.id.desc()).limit(200))).all()
    return {"readiness": await advertising_readiness(db),
        "sponsors": [service.sponsor_admin(row) for row in sponsors],
        "campaigns": [service.campaign_admin(row) for row in campaigns],
        "creatives": [service.creative_admin(row) for row in creatives],
        "audit_history": [{"action": row.action, "target_type": row.target_type, "target_id": row.target_id,
            "target_version": row.target_version, "actor_user_id": row.actor_user_id,
            "created_at": row.created_at.isoformat() + "Z"} for row in actions],
        "placements": list(PLACEMENTS.values()),
        "board_catalog": {"version": BOARD_CATALOG_VERSION, "arenas": BOARD_ARENAS},
        "assets": {key: public_asset(value) for key, value in asset_catalog().items()},
        "commercial_launch_approved": False, "measurement": "untrusted_nonbillable"}


@router.post("/admin/assets", status_code=201)
@limiter.limit("5/minute")
async def upload_asset(request: Request, actor=Depends(admin), db: AsyncSession = Depends(get_session)):
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "image/png":
        reject("SPONSOR_UPLOAD_PNG_REQUIRED", 415)
    length = request.headers.get("content-length")
    if length is not None and (not length.isascii() or not length.isdecimal()
            or len(length) > len(str(MAX_UPLOAD_BYTES)) or int(length) > MAX_UPLOAD_BYTES):
        reject("SPONSOR_UPLOAD_TOO_LARGE", 413)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_UPLOAD_BYTES:
            reject("SPONSOR_UPLOAD_TOO_LARGE", 413)
        body.extend(chunk)
    try:
        async with _upload_slots:
            result = await run_in_threadpool(register_upload, bytes(body), actor)
    except AssetError as exc:
        raise HTTPException(exc.status, detail={"code": exc.code, **decoder_failure_details(exc.code)}) from None
    async def operation():
        db.add(SponsorAdminAction(actor_user_id=actor, action="upload_asset",
            target_type="sponsor_assets", target_id=int(result["sha256"][:7], 16), target_version=1))
        return result
    return await commit(db, operation())


@router.get("/admin/assets/{filename}")
async def preview_asset(filename: str, actor=Depends(admin)):
    if not re.fullmatch(r"[0-9a-f]{64}\.png", filename):
        reject("SPONSOR_ASSET_NOT_FOUND", 404)
    entry = next((entry for entry in asset_catalog().values() if entry["sha256"] + ".png" == filename), None)
    if entry is None:
        reject("SPONSOR_ASSET_NOT_FOUND", 404)
    return FileResponse(entry["path"], media_type="image/png", headers={
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'"})


@router.post("/admin/sponsors", status_code=201)
async def create_sponsor(payload: SponsorIn, actor=Depends(admin), db: AsyncSession = Depends(get_session)):
    return await commit(db, SponsorshipService(db).create_sponsor(actor, payload))


@router.post("/admin/sponsors/{sponsor_id}/status")
async def sponsor_status(sponsor_id: int, payload: SponsorStatusIn, actor=Depends(admin), db: AsyncSession = Depends(get_session)):
    return await commit(db, SponsorshipService(db).set_sponsor_status(actor, sponsor_id, payload))


@router.post("/admin/campaigns", status_code=201)
async def create_campaign(payload: CampaignIn, actor=Depends(admin), db: AsyncSession = Depends(get_session)):
    return await commit(db, SponsorshipService(db).create_campaign(actor, payload))


@router.post("/admin/creatives", status_code=201)
async def create_creative(payload: CreativeIn, actor=Depends(admin), db: AsyncSession = Depends(get_session)):
    return await commit(db, SponsorshipService(db).create_creative(actor, payload))


@router.post("/admin/creatives/{creative_id}/review")
async def review_creative(creative_id: int, payload: ReviewIn, actor=Depends(admin), db: AsyncSession = Depends(get_session)):
    return await commit(db, SponsorshipService(db).review_creative(actor, creative_id, payload))


@router.post("/admin/campaigns/{campaign_id}/transition")
async def transition(campaign_id: int, payload: TransitionIn, actor=Depends(admin), db: AsyncSession = Depends(get_session)):
    return await commit(db, SponsorshipService(db).transition(actor, campaign_id, payload))


@router.get("/admin/preview/{campaign_id}")
async def preview(campaign_id: int, locale: str = "en", placement_code: str = "prematch_card", actor=Depends(admin), db: AsyncSession = Depends(get_session)):
    if placement_code not in PLACEMENTS or locale not in ("en", "uk", "pl"):
        reject("SPONSOR_PREVIEW_INVALID", 422)
    service = SponsorshipService(db)
    campaign = await service.campaign(campaign_id)
    if placement_code not in campaign.placement_codes or locale not in campaign.locales:
        reject("SPONSOR_PREVIEW_NOT_CONFIGURED", 422)
    creatives = (await db.scalars(select(SponsorCreative).where(SponsorCreative.campaign_id == campaign_id, SponsorCreative.locale == locale))).all()
    return {"preview": True, "not_public_delivery": True, "campaign": service.campaign_admin(campaign),
            "placement": PLACEMENTS[placement_code], "creatives": [service.creative_admin(row) for row in creatives]}


@router.post("/admin/bindings", status_code=201)
async def bind_match(payload: BindingIn, actor=Depends(admin), db: AsyncSession = Depends(get_session)):
    async def operation():
        service = SponsorshipService(db)
        presentation = PresentationIn(context=payload.context, room_id=payload.room_id,
            raid_room_id=payload.raid_room_id, locale=payload.locale)
        key, binding = await service.context_binding({"user_id": actor}, presentation,
            create=True, force_campaign=payload.campaign_id)
        result = {"context_key": key, "assignments": binding.assignments, "immutable": True,
                "combat_input_changed": False, "binding_id": binding.id,
                "binding_created_at": binding.created_at.isoformat() + "Z",
                "created_at": binding.created_at.isoformat() + "Z"}
        if payload.context == "raid":
            delivery = await service.delivery({"user_id": actor}, presentation, binding=binding, key=key)
            result.update({name: delivery[name] for name in ("raid_reference", "raid_battle_uuid", "raid_assignment_after_combat", "postcombat_assignment")})
        return result
    return await commit(db, operation())


@router.get("/admin/statistics")
async def statistics(actor=Depends(admin), db: AsyncSession = Depends(get_session)):
    return await SponsorshipService(db).stats()


@router.post("/admin/retention")
async def retention(actor=Depends(admin), db: AsyncSession = Depends(get_session)):
    return await commit(db, SponsorshipService(db).prune())
