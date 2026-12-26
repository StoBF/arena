"""Private, account-scoped introductory exercise. No client prices or outcomes."""
from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user_info
from app.database.session import get_session
from app.services import hero_training as lessons
from app.services.transactional_command import run_command


def no_store(response: Response):
    response.headers["Cache-Control"]="private, no-store"


router=APIRouter(tags=["Hero learning"],dependencies=[Depends(no_store)])


class RequestBody(BaseModel):
    model_config=ConfigDict(extra="forbid")


class Accept(RequestBody):
    offer_id: UUID


class SelectRevision(RequestBody):
    owner_epoch: StrictInt = Field(gt=0)
    revision: StrictInt = Field(ge=0,le=2147483647)


class Counts(BaseModel):
    opportunities: int
    successes: int


class Report(Counts):
    attempts: int
    false_reactions: int
    late: int
    insufficient_stamina: int
    mastery: int
    promoted: bool
    reason: str
    before: Counts
    after: Counts


class Lesson(BaseModel):
    schema_id: Literal["lesson_v1"] = Field(alias="schema")
    id: UUID
    hero_id: int
    owner_epoch: int
    state: Literal["QUEUED","LEASED","RUNNING","COMPLETED","CANCELLED","FAILED"]
    wait_reason: str | None
    estimated_start: datetime | None
    started_at: datetime | None
    completed_at: datetime | None
    block: int
    blocks: int
    report: Report | None


class Progress(BaseModel):
    battle_xp: int
    mastery: int
    samples: int
    policy_revision: int
    approved_revisions: list[int]


class Offer(BaseModel):
    id: UUID
    expires_at: datetime
    blocks: int


class Source(BaseModel):
    slot: str
    template_item_id: int
    item_instance_id: int
    ownership_version: int
    property_revision: int
    template_revision: int
    valid_from: datetime | None
    valid_until: datetime | None


class Availability(BaseModel):
    schema_id: Literal["training_v1"] = Field(alias="schema")
    enabled: bool
    eligible: bool
    reason: str
    hero_id: int
    owner_epoch: int
    mode: Literal["one_v_one"]
    capability: Literal["active_dodge"]
    quota: Literal["AVAILABLE","HELD","CONSUMED"]
    sources: list[Source]
    session: Lesson | None
    progress: Progress | None
    offer: Offer | None


@router.get("/heroes/{hero_id}/training",response_model=Availability)
async def available(hero_id:int,db:AsyncSession=Depends(get_session),user=Depends(get_current_user_info)):
    async with db.begin():
        return await lessons.availability(db,user["user_id"],hero_id)


@router.post("/heroes/{hero_id}/training/accept",response_model=Lesson)
async def accept(hero_id:int,body:Accept,request:Request,intent:UUID=Header(alias="Idempotency-Key"),
                 db:AsyncSession=Depends(get_session),user=Depends(get_current_user_info)):
    args=(user["user_id"],hero_id,str(body.offer_id),str(intent))
    result=await run_command(db,lambda s:lessons.accept(s,*args),lambda s:lessons.find_intent(s,*args),intent=str(intent))
    from app.services.battle_execution.planning import wakeup_after_commit
    wakeup_after_commit(request)
    return result


@router.get("/training/{lesson_id}",response_model=Lesson)
async def status(lesson_id:UUID,db:AsyncSession=Depends(get_session),user=Depends(get_current_user_info)):
    return await lessons.session_status(db,user["user_id"],str(lesson_id))


@router.post("/training/{lesson_id}/cancel",response_model=Lesson)
async def cancel(lesson_id:UUID,body:RequestBody,db:AsyncSession=Depends(get_session),user=Depends(get_current_user_info)):
    args=(user["user_id"],str(lesson_id))
    async def lookup(s):
        result=await lessons.session_status(s,*args)
        return result if result["state"]=="CANCELLED" else None
    return await run_command(db,lambda s:lessons.cancel(s,*args),lookup,intent=str(lesson_id))


@router.post("/heroes/{hero_id}/training/policy",response_model=Progress)
async def select_policy(hero_id:int,body:SelectRevision,intent:UUID=Header(alias="Idempotency-Key"),
                        db:AsyncSession=Depends(get_session),user=Depends(get_current_user_info)):
    args=(user["user_id"],hero_id,body.owner_epoch,body.revision,str(intent))
    return await run_command(db,lambda s:lessons.selection(s,*args),
                             lambda s:lessons.selection(s,*args,lookup=True),intent=str(intent))
