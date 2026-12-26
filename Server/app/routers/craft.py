from fastapi import APIRouter, Depends, HTTPException, Header
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.services.craft import CraftService
from app.services.crafting_completion import CraftCommandError
from app.services.item_ownership import retired_item_api_error
from app.services.item_commands import ItemCommand
from app.schemas.craft import (
    CraftRecipeOut, CraftStartIn, CraftFinishIn,
    CraftQueueOut, CraftedItemOut, DisenchantIn, DisenchantOut, CraftCancelIn,
    CraftAdminActionIn, CraftMetricsOut,
)
from app.database.models.craft import CraftQueue, CraftRecipe, CraftRecipeResource
from app.database.session import get_session
from app.auth import get_current_user_info
from app.services.crafting_metrics import snapshot as metrics_snapshot

router = APIRouter(prefix="/craft", tags=["craft"])


def _intent(body, header):
    if body is not None and header is not None and body != header:
        raise CraftCommandError("CRAFT_IDEMPOTENCY_CONFLICT", "The operation keys do not agree", 409)
    return body if body is not None else header


async def _terminal_command(db, actor, action, payload, header):
    """A stable command receipt is separate from the one effect per job."""
    intent = _intent(payload.operation_key, header)
    service = CraftService(db)
    operation = {"finish": service.finish_craft, "retry": service.retry_craft, "cancel": service.cancel_craft}[action]
    if intent is None:
        return await operation(actor, payload.queue_id)
    command = ItemCommand(db, actor, "craft_" + action, intent, [payload.queue_id])
    failure = None
    async with db.begin():
        prior = await command.prior()
        if prior is not None:
            return prior
        try:
            result = await operation(actor, payload.queue_id)
        except CraftCommandError as error:
            if error.code not in {"CRAFT_JOB_QUARANTINED", "CRAFT_COMPLETION_FAILED"}:
                raise
            # The mutation savepoint rolled back; preserve its independent
            # retry/quarantine marker, without a successful command receipt.
            failure = error
        else:
            schema = CraftQueueOut if action == "cancel" else CraftedItemOut
            response = schema.model_validate(result, from_attributes=True).model_dump(mode="json")
            # CraftOutbox already has the authoritative job effect.
            return await command.save(response, payload.queue_id, notify=False)
    raise failure

@router.get("/recipes", response_model=List[CraftRecipeOut])
async def list_recipes(db: AsyncSession = Depends(get_session)):
    """Return all craft recipes."""
    result = await db.execute(
        select(CraftRecipe)
        .options(
            joinedload(CraftRecipe.result_item),
            joinedload(CraftRecipe.resources).joinedload(CraftRecipeResource.resource),
            joinedload(CraftRecipe.resources).joinedload(CraftRecipeResource.item_template),
        )
        .order_by(CraftRecipe.id.asc())
    )
    from app.services.crafting_completion import CanonicalCraftingService
    return [CraftRecipeOut.model_validate(recipe).model_copy(update={
        "craft_policy": CanonicalCraftingService.recipe_policy(recipe)})
        for recipe in result.unique().scalars().all()]

@router.post("/start", response_model=CraftQueueOut)
async def start_craft(
    payload: CraftStartIn,
    current_user=Depends(get_current_user_info),
    db: AsyncSession = Depends(get_session),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    """Begin crafting a recipe."""
    if not payload.inputs:
        raise retired_item_api_error(
            "LEGACY_CRAFT_TEMPLATE_INPUT_RETIRED",
            "Craft mutations require explicit physical item_instance_id and expected_version inputs.",
            "POST /craft/start with recipe_id and inputs[]",
        )
    try:
        return await CraftService(db).start_craft(
            current_user["user_id"], payload.recipe_id,
            inputs=[item.model_dump() for item in payload.inputs],
            operation_key=_intent(payload.operation_key, idempotency_key),
        )
    except CraftCommandError:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/finish", response_model=CraftedItemOut)
async def finish_craft(
    payload: CraftFinishIn,
    current_user=Depends(get_current_user_info),
    db: AsyncSession = Depends(get_session),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    """Complete a craft once ready."""
    try:
        return await _terminal_command(db, current_user["user_id"], "finish", payload, idempotency_key)
    except CraftCommandError:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/disenchant", response_model=DisenchantOut)
async def disenchant_item(
    payload: DisenchantIn,
    current_user=Depends(get_current_user_info),
    db: AsyncSession = Depends(get_session),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    """Disenchant a crafted item for resources."""
    if payload.item_instance_id is None or payload.expected_version is None:
        raise retired_item_api_error(
            "LEGACY_CRAFT_ITEM_ID_RETIRED",
            "Disenchant input must identify a physical item instance and expected_version.",
            "POST /craft/disenchant with item_instance_id and expected_version",
        )
    try:
        return await CraftService(db).disenchant_item(
            current_user["user_id"], item_instance_id=payload.item_instance_id,
            expected_version=payload.expected_version,
            operation_key=_intent(payload.operation_key, idempotency_key),
        )
    except CraftCommandError:
        raise


@router.post("/cancel", response_model=CraftQueueOut)
async def cancel_craft(
    payload: CraftCancelIn,
    current_user=Depends(get_current_user_info),
    db: AsyncSession = Depends(get_session),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    try:
        return await _terminal_command(db, current_user["user_id"], "cancel", payload, idempotency_key)
    except CraftCommandError:
        raise


@router.post("/retry", response_model=CraftedItemOut)
async def retry_craft(
    payload: CraftFinishIn,
    current_user=Depends(get_current_user_info),
    db: AsyncSession = Depends(get_session),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    try:
        return await _terminal_command(db, current_user["user_id"], "retry", payload, idempotency_key)
    except CraftCommandError:
        raise

@router.get("/available", response_model=List[CraftRecipeOut])
async def available_recipes(
    db: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user_info)
):
    """List recipes the user currently has materials for."""
    service = CraftService(db)
    result = await db.execute(
        select(CraftRecipe)
        .options(
            joinedload(CraftRecipe.result_item),
            joinedload(CraftRecipe.resources).joinedload(CraftRecipeResource.resource),
            joinedload(CraftRecipe.resources).joinedload(CraftRecipeResource.item_template),
        )
        .order_by(CraftRecipe.id.asc())
    )
    recipes = result.unique().scalars().all()
    can_list = []
    uid = current_user["user_id"]
    for r in recipes:
        if await service.can_craft(uid, r):
            can_list.append(r)
    return can_list

@router.get("/queue", response_model=List[CraftQueueOut])
async def get_craft_queue(
    db: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user_info)
):
    """Get the user's current craft queue entries."""
    uid = current_user["user_id"]
    result = await db.execute(
        select(CraftQueue)
        .where(CraftQueue.user_id == uid)
        .order_by(CraftQueue.ready_at.asc())
    )
    return result.scalars().all()


@router.get("/reconciliation")
async def craft_reconciliation(
    current_user=Depends(get_current_user_info),
    db: AsyncSession = Depends(get_session),
):
    if str(current_user.get("role", "user")) not in {"admin", "moderator"}:
        raise HTTPException(status_code=403, detail={"code": "ADMIN_REQUIRED", "message": "Craft reconciliation is restricted"})
    return await CraftService(db).canonical.reconcile()


def _require_operator(current_user) -> int:
    if str(current_user.get("role", "user")) not in {"admin", "moderator"}:
        raise HTTPException(status_code=403, detail={"code": "ADMIN_REQUIRED", "message": "Craft operational command is restricted"})
    return int(current_user["user_id"])


@router.get("/metrics", response_model=CraftMetricsOut)
async def craft_metrics(current_user=Depends(get_current_user_info)):
    _require_operator(current_user)
    return metrics_snapshot()


@router.post("/admin/retry")
async def admin_retry_craft(payload: CraftAdminActionIn, current_user=Depends(get_current_user_info), db: AsyncSession = Depends(get_session)):
    return await CraftService(db).canonical.admin_retry(_require_operator(current_user), payload.target_id, payload.action_key)


@router.post("/admin/quarantine")
async def admin_quarantine_craft(payload: CraftAdminActionIn, current_user=Depends(get_current_user_info), db: AsyncSession = Depends(get_session)):
    return await CraftService(db).canonical.admin_quarantine(_require_operator(current_user), payload.target_id, payload.action_key)


@router.post("/admin/outbox/replay")
async def admin_replay_craft_outbox(payload: CraftAdminActionIn, current_user=Depends(get_current_user_info), db: AsyncSession = Depends(get_session)):
    return await CraftService(db).canonical.admin_replay_outbox(_require_operator(current_user), payload.target_id, payload.action_key)

@router.get("/learned")
async def learned_recipes(current_user=Depends(get_current_user_info), db: AsyncSession = Depends(get_session)):
    from app.database.models.craft import LearnedCraftRecipe
    rows = (await db.scalars(select(LearnedCraftRecipe).where(LearnedCraftRecipe.user_id == int(current_user["user_id"])))).all()
    return {"items": [{"recipe_id": row.recipe_id, "registered_at": row.registered_at.isoformat()} for row in rows]}


from app.schemas.craft import RecipeRegistrationIn


@router.post("/register")
async def register_recipe(payload: RecipeRegistrationIn, current_user=Depends(get_current_user_info), db: AsyncSession = Depends(get_session)):
    row = await CraftService(db).canonical.register_recipe(int(current_user["user_id"]),
        payload.recipe_id, payload.item_instance_id, payload.expected_version)
    await db.commit()
    return {"registered": True, "recipe_id": row.recipe_id, "registered_at": row.registered_at.isoformat()}


@router.get("/jobs/{queue_id}")
async def craft_job(queue_id: int, current_user=Depends(get_current_user_info), db: AsyncSession = Depends(get_session)):
    row = await CraftService(db).canonical._locked_queue(int(current_user["user_id"]), queue_id)
    # This read never completes/charges a job. Worker/client completion uses the
    # same canonical idempotent transaction; accepted legacy jobs remain intact.
    from app.schemas.craft import CraftQueueOut
    result = CraftQueueOut.model_validate(row).model_dump(mode="json")
    if row.status == "COMPLETED":
        from app.database.models.craft import CraftedItem
        completed = await db.scalar(select(CraftedItem).where(CraftedItem.source_craft_job_id == row.id))
        if completed:
            result["result"] = CraftedItemOut.model_validate(completed).model_dump(mode="json")
    return result
