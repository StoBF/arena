"""Explicit owned-disposable nonfatal Raid slice; no production approval."""
from __future__ import annotations

import os
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.engine import make_url

from app.core.config import settings

PROFILE = "mvp_raid_nonfatal_v1"
OWNED_PORT = 55465
OWNED_ROLE = "arenaecdemo"
SCHEMA = "0050_raid_sponsorship_context"
VERIFIED_SCHEMAS = frozenset({SCHEMA, "0053_recipe_widget_policy", "0054_bounded_arena_scheduling", "0055_fixed_coin_betting", "0056_sponsor_board_bindings", "0057_chat_contacts", "0061_stage1_finality", "0062_dodge_lesson", "0063_hero_hp_recovery"})
DATABASES = frozenset("arena_gate2ec_" + name + "_test" for name in ("demo", "unit", "clean", "staged"))
OWNED_DATA = Path(__file__).resolve().parents[3] / "artifacts/playable-client-sponsorship/demo-runtime/pgdata"


def marker() -> dict:
    return dict(profile=PROFILE, version=1, nonfatal=True, permanent_death=False,
                absorption=False, boss_progression=False, currency_rewards=False)


def matches_policy(policy) -> bool:
    value = policy.get("local_profile") if isinstance(policy, dict) else None
    expected = marker()
    return (type(value) is dict and set(value) == set(expected)
            and all(type(value[key]) is type(want) and value[key] == want for key, want in expected.items()))


def _reject(message):
    raise HTTPException(503, detail={"code": "MVP_RAID_PROFILE_REJECTED", "message": message})


def configured() -> bool:
    """Cheap discovery hint only. Authority additionally verifies the live DB."""
    if getattr(settings, "MVP_RAID_PROFILE", "") != PROFILE or settings.APP_ENV != "testing":
        return False
    try:
        url = make_url(settings.DATABASE_URL)
        normalize = lambda value: os.path.normcase(str(Path(value).resolve()))
        return (url.get_backend_name() == "postgresql" and url.host == "127.0.0.1"
                and url.port == OWNED_PORT and url.username == OWNED_ROLE and url.database in DATABASES
                and bool(settings.MVP_RAID_OWNED_DATA_DIRECTORY)
                and normalize(settings.MVP_RAID_OWNED_DATA_DIRECTORY) == normalize(OWNED_DATA)
                and str(UUID(settings.MVP_RAID_ACTIVATION_ID)) == settings.MVP_RAID_ACTIVATION_ID
                and type(settings.MVP_RAID_MATERIAL_TEMPLATE_ID) is int and settings.MVP_RAID_MATERIAL_TEMPLATE_ID > 0)
    except (ValueError, TypeError, AttributeError):
        return False


def selected() -> bool:
    """A rejected local profile must never fall back to unrestricted workers."""
    if not settings.MVP_RAID_PROFILE:
        return False
    if not configured():
        _reject("Invalid local Raid profile or database identity; refusing general Raid scope")
    return True


async def require_owned(session) -> dict:
    from app.services.combat_v2.authority_mode import resolve_combat_v2_authority_decision
    decision = resolve_combat_v2_authority_decision(None)
    if not configured() or not decision.configuration_valid or not decision.full_authority_required:
        _reject("Explicit testing/full-authority owned Raid profile required")
    if session.get_bind().dialect.name != "postgresql":
        _reject("Owned PostgreSQL required")
    url = make_url(settings.DATABASE_URL)
    row = (await session.execute(text("SELECT current_database(),current_user,inet_server_port(),current_setting('data_directory')"))).one()
    normalize = lambda value: os.path.normcase(str(Path(value).resolve()))
    if (tuple(row[:3]) != (url.database, url.username, url.port) or normalize(row[3]) != normalize(OWNED_DATA)):
        _reject("Live owned PostgreSQL identity mismatch")
    revision = await session.scalar(text("SELECT version_num FROM alembic_version"))
    if revision not in VERIFIED_SCHEMAS:
        _reject("Explicitly verified additive schema required")
    return dict(profile=PROFILE, activation_id=settings.MVP_RAID_ACTIVATION_ID,
                database=url.database, schema_revision=revision,
                material_template_id=settings.MVP_RAID_MATERIAL_TEMPLATE_ID,
                development_only=True, production_launch_approved=False,
                whole_combat_proven=False)


async def material_snapshot(session) -> dict:
    """Reuse semantic validation only; never enable or call PvP reward issuance."""
    context = await require_owned(session)
    from app.services.pvp_material_reward import _material_identity
    return await _material_identity(session, context["material_template_id"])
