"""Atomic normal-1v1 DEV reward adapter; BattleResult is the durable receipt.

Only durable admission captures an entitlement. Finalization is caller-owned;
result/inventory reads never call this module. The existing legacy distributor
and closed production economy are deliberately independent.
"""
from __future__ import annotations

from datetime import timezone
import os
from pathlib import Path
from uuid import UUID

from sqlalchemy import cast, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import make_url

from app.core.config import settings
from app.core.pvp_reward_policy import (BONUS_FIELDS, COMMITMENT_VERSION, PROFILE,
    QUOTA_SCOPE, RECEIPT_VERSION, digest, validate_commitment)
from app.database.models.battle_room import BattleResult, BattleRoomMode
from app.database.models.craft import CraftRecipe, CraftRecipeResource
from app.database.models.models import Item
from app.database.models.user import User
from app.services.battle_execution.contract import ExecutionError


def _fail(detail):
    return ExecutionError("MVP_REWARD_POLICY_REJECTED", detail)


async def _owned_admission(session, room_id):
    """Explicit test-environment capability bound to the actual owned server."""
    from app.services.combat_v2.authority_mode import resolve_combat_v2_authority_decision
    decision = resolve_combat_v2_authority_decision(room_id)
    if (settings.APP_ENV != "testing" or not decision.configuration_valid
            or not decision.full_authority_required):
        raise _fail("DEV profile requires testing/full_authority")
    url = make_url(settings.DATABASE_URL)
    databases = {"arena_gate2ec_" + name + "_test" for name in ("demo", "unit", "clean", "staged")}
    if (url.get_backend_name() != "postgresql" or url.host != "127.0.0.1"
            or url.port != 55465 or url.username != "arenaecdemo" or url.database not in databases
            or session.get_bind().dialect.name != "postgresql"):
        raise _fail("owned PostgreSQL binding required")
    expected = Path(__file__).resolve().parents[3] / "artifacts/playable-client-sponsorship/demo-runtime/pgdata"
    normalize = lambda p: os.path.normcase(str(Path(p).resolve()))
    if not settings.MVP_PVP_REWARD_OWNED_DATA_DIRECTORY or normalize(settings.MVP_PVP_REWARD_OWNED_DATA_DIRECTORY) != normalize(expected):
        raise _fail("owned data directory binding required")
    row = (await session.execute(select(func.current_database(), func.current_user(),
        func.inet_server_port(), func.current_setting("data_directory")))).one()
    if (row[0] != url.database or row[1] != url.username or row[2] != url.port
            or normalize(row[3]) != normalize(expected)):
        raise _fail("live PostgreSQL identity mismatch")
    try:
        activation = str(UUID(settings.MVP_PVP_REWARD_ACTIVATION_ID))
    except (ValueError, TypeError, AttributeError) as exc:
        raise _fail("explicit activation UUID required") from exc
    if activation != settings.MVP_PVP_REWARD_ACTIVATION_ID:
        raise _fail("canonical activation UUID required")
    return url.database, activation


async def _material_identity(session, template_id, *, recipe_id=None):
    template = await session.get(Item, template_id, with_for_update=True, populate_existing=True)
    if (template is None or str(getattr(template.type, "value", template.type)) != "material"
            or template.combat_metadata is not None or any(getattr(template, key) != 0 for key in BONUS_FIELDS)):
        raise _fail("zero-stat physical material required")
    query = (select(CraftRecipe).join(CraftRecipeResource, CraftRecipeResource.recipe_id == CraftRecipe.id)
        .where(CraftRecipeResource.item_template_id == template_id, CraftRecipeResource.quantity > 0,
               CraftRecipe.result_item_id.is_not(None)).order_by(CraftRecipe.id).with_for_update(of=CraftRecipe))
    if recipe_id is not None:
        query = query.where(CraftRecipe.id == recipe_id)
    recipe = (await session.execute(query.limit(1).execution_options(populate_existing=True))).scalars().first()
    if recipe is None:
        raise _fail("existing usable physical recipe required")
    inputs = (await session.scalars(select(CraftRecipeResource).where(CraftRecipeResource.recipe_id == recipe.id)
        .order_by(CraftRecipeResource.id).with_for_update().execution_options(populate_existing=True))).all()
    recipe_fields = ("id", "name", "item_type", "grade", "boss_id", "drop_chance", "craft_time_sec", "result_item_id")
    input_fields = ("id", "resource_id", "item_template_id", "quantity", "type")
    evidence = {key: getattr(recipe, key) for key in recipe_fields}
    evidence["inputs"] = [{key: getattr(row, key) for key in input_fields} for row in inputs]
    return dict(template_item_id=template.id, name=template.name, description=template.description,
        type="material", slot_type=template.slot_type, bonuses={key: getattr(template, key) for key in BONUS_FIELDS},
        combat_metadata=template.combat_metadata, recipe=evidence)


async def capture_reward_commitment(session, room, initial):
    if not settings.MVP_PVP_REWARD_PROFILE:
        return None
    if settings.MVP_PVP_REWARD_PROFILE != PROFILE:
        raise _fail("unknown explicit reward profile")
    if room.mode != BattleRoomMode.one_v_one:
        return None
    database, activation = await _owned_admission(session, room.id)
    template_id = settings.MVP_PVP_REWARD_MATERIAL_TEMPLATE_ID
    if type(template_id) is not int or template_id <= 0:
        raise _fail("explicit material template required")
    material = await _material_identity(session, template_id)
    commitment = dict(version=COMMITMENT_VERSION, profile=PROFILE, activation_id=activation,
        battle_uuid=initial.battle_uuid, room_id=room.id, mode="one_v_one", environment="testing",
        authority="full_authority", owned_database=database,
        participants=sorted([dict(user_id=p.user_id, hero_id=p.hero_id, team=p.team_id)
            for p in initial.participants], key=lambda p: p["team"]),
        quantity=1, daily_limit=3, quota_scope=QUOTA_SCOPE, material=material, material_sha256=digest(material))
    validate_commitment(commitment, initial)
    return commitment


async def rewarded_wins(session, user_id, day):
    receipt = cast(BattleResult.rewards, JSONB)[str(user_id)]
    return int(await session.scalar(select(func.count()).select_from(BattleResult).where(
        receipt["quantity"].astext == "1", receipt["completion_day"].astext == day,
        receipt["quota"]["scope"].astext == QUOTA_SCOPE)))


def validate_saved_receipts(commitment, rewards):
    ids = {str(p["user_id"]) for p in commitment["participants"]}
    if type(rewards) is not dict or set(rewards) != ids:
        raise ExecutionError("EXECUTION_ROOM_RESULT_CONFLICT", "reward recipients")
    for uid in ids:
        row = rewards[uid]
        if (not isinstance(row, dict) or row.get("version") != RECEIPT_VERSION
                or row.get("award_id") != f"pvp-material:{commitment['battle_uuid']}:{uid}"
                or row.get("recipient_user_id") != int(uid) or row.get("status") != "SETTLED"
                or type(row.get("quantity")) is not int or row["quantity"] not in (0, 1)
                or row.get("policy_snapshot") != commitment):
            raise ExecutionError("EXECUTION_ROOM_RESULT_CONFLICT", "reward receipt")


async def settle_reward_receipts(session, job, battle, result):
    commitment = job.payload.get("reward_commitment")
    if commitment is None:
        return {}
    from app.schemas.combat_v2_replay import InitialBattleState
    validate_commitment(commitment, InitialBattleState.model_validate(job.payload["initial_state"]))
    if (job.state not in {"COMPLETED", "TECHNICAL_CANCELLED"} or job.finished_at is None
            or job.finished_at.tzinfo is None or battle.battle_uuid != commitment["battle_uuid"]
            or job.room_id != commitment["room_id"] or job.battle_id != battle.id):
        raise _fail("authoritative terminal identity required")
    # Sorted account locks serialize all receipts/cap checks, including opposing
    # winners on separate battles. Template/physical writers run after these locks.
    users = [p["user_id"] for p in commitment["participants"]]
    locked = (await session.scalars(select(User).where(User.id.in_(users)).order_by(User.id)
        .with_for_update().execution_options(populate_existing=True))).all()
    if len(locked) != len(users):
        raise _fail("committed recipient missing")
    technical = job.state == "TECHNICAL_CANCELLED"
    legal = (not technical and result is not None and result.end_reason in {"elimination", "time_limit"}
             and battle.status == "completed" and battle.winner_team == result.winner_team)
    completed = job.finished_at.astimezone(timezone.utc)
    day = completed.date().isoformat()
    receipts = {}
    for participant in commitment["participants"]:
        uid, team = participant["user_id"], participant["team"]
        count = await rewarded_wins(session, uid, day)
        winner = legal and battle.winner_team == team
        draw = battle.winner_team in {None, "draw"}
        outcome = "technical_cancelled" if technical else ("draw" if draw else "win" if battle.winner_team == team else "loss")
        reason = ("TECHNICAL_CANCELLED" if technical else "INELIGIBLE_OUTCOME" if not legal
                  else "DRAW" if draw else "LOSS" if not winner
                  else "DAILY_CAP_REACHED" if count >= commitment["daily_limit"] else "AWARDED")
        quantity = 1 if reason == "AWARDED" else 0
        award_id = f"pvp-material:{commitment['battle_uuid']}:{uid}"
        transition = None
        if quantity:
            frozen = commitment["material"]
            current = await _material_identity(session, frozen["template_item_id"], recipe_id=frozen["recipe"]["id"])
            if current != frozen or digest(current) != commitment["material_sha256"]:
                raise _fail("committed material/recipe changed; no alternate grant")
            from app.services.item_ownership import ItemOwnershipService
            transition = await ItemOwnershipService(session).create_reward_item(uid, frozen["template_item_id"],
                quantity=1, provenance={"source": PROFILE, "award_id": award_id,
                    "battle_uuid": commitment["battle_uuid"], "policy_snapshot": commitment})
        receipts[str(uid)] = dict(version=RECEIPT_VERSION, award_id=award_id,
            battle_uuid=commitment["battle_uuid"], recipient_user_id=uid, profile=commitment["profile"],
            activation_id=commitment["activation_id"], status="SETTLED", outcome=outcome, reason=reason,
            completed_at=completed.isoformat(), completion_day=day, quantity=quantity,
            material={key: commitment["material"][key] for key in ("template_item_id", "name", "type")},
            delivery=("overflow" if transition.warehouse_x is None else "warehouse") if transition else None,
            item_instance_id=transition.item_instance_id if transition else None,
            ownership_version=transition.version if transition else None,
            quota=dict(limit=commitment["daily_limit"], rewarded_wins_today=count + quantity, scope=QUOTA_SCOPE),
            policy_snapshot=commitment)
    return receipts
