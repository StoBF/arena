"""Fail-closed guards for every raid mutation boundary.

The gate is deliberately small and synchronous so routers, background
workers, and service methods can share exactly the same typed errors.  No
database access is performed by these guards.
"""
from __future__ import annotations

from enum import StrEnum
from typing import Any

from fastapi import HTTPException

from app.core.config import settings


class RaidGateCode(StrEnum):
    FEATURE_DISABLED = "RAID_FEATURE_DISABLED"
    LEGACY_API_RETIRED = "RAID_LEGACY_API_RETIRED"
    ADMIN_OPERATION_DISABLED = "RAID_ADMIN_OPERATION_DISABLED"
    CANONICAL_AUTHORITY_NOT_READY = "RAID_CANONICAL_AUTHORITY_NOT_READY"
    ADMIN_REQUIRED = "RAID_ADMIN_REQUIRED"
    USER_IMPERSONATION_FORBIDDEN = "RAID_USER_IMPERSONATION_FORBIDDEN"
    HERO_OWNERSHIP_FORBIDDEN = "RAID_HERO_OWNERSHIP_FORBIDDEN"
    PRIVATE_ACCESS_FORBIDDEN = "RAID_PRIVATE_ACCESS_FORBIDDEN"


def _deny(status_code: int, code: RaidGateCode, message: str) -> None:
    raise HTTPException(
        status_code=status_code,
        detail={"code": code.value, "message": message},
    )


def require_legacy_write_enabled() -> None:
    """Retire legacy raid writes permanently at this compatibility boundary."""
    # `RAID_WRITES_ENABLED` controls only a future canonical writer.  It must
    # never be interpreted as permission to resurrect a duplicate legacy
    # simulator or reward authority.
    _deny(410, RaidGateCode.LEGACY_API_RETIRED,
          "Legacy raid mutation APIs are retired while the canonical authority is pending.")


def require_v2_write_enabled() -> None:
    """Guard candidate V2 writes; 503 communicates temporary unavailability."""
    if not settings.RAID_V2_ENABLED:
        _deny(503, RaidGateCode.FEATURE_DISABLED,
              "Raid V2 is disabled by the safety freeze.")
    if not settings.RAID_WRITES_ENABLED:
        _deny(503, RaidGateCode.CANONICAL_AUTHORITY_NOT_READY,
              "The canonical raid authority is not ready for writes.")
    if settings.RAID_V2_DRAIN_ONLY_MODE:
        _deny(503, RaidGateCode.FEATURE_DISABLED,
              "Raid V2 is in drain-only mode; new player work is unavailable.")


def require_admin_operation_enabled(user: Any) -> None:
    """Require an admin principal before checking the admin feature switch."""
    role = user.get("role") if isinstance(user, dict) else getattr(user, "role", None)
    if role != "admin":
        _deny(403, RaidGateCode.ADMIN_REQUIRED,
              "Raid seed/spawn operations require an administrator principal.")
    if not settings.RAID_ADMIN_ENABLED:
        _deny(503, RaidGateCode.ADMIN_OPERATION_DISABLED,
              "Raid administrative operations are disabled by the safety freeze.")
    if not settings.RAID_V2_ENABLED or not settings.RAID_WRITES_ENABLED:
        _deny(503, RaidGateCode.CANONICAL_AUTHORITY_NOT_READY,
              "The canonical raid authority is not ready for administrative writes.")


def require_worker_enabled() -> None:
    if not settings.RAID_WORKER_ENABLED:
        _deny(503, RaidGateCode.FEATURE_DISABLED,
              "Raid scheduler/worker operations are disabled by the safety freeze.")
    if not settings.RAID_V2_ENABLED or not settings.RAID_WRITES_ENABLED:
        _deny(503, RaidGateCode.CANONICAL_AUTHORITY_NOT_READY,
              "The canonical raid authority is not ready for worker operations.")


def require_compat_encounter_enabled() -> None:
    """The parallel /raid-rooms model never persisted epoch or a shared claim.

    Enabling canonical raids is not consent to run that second simulator, even
    outside the local profile. Keep the existing disabled-mode response.
    """
    require_v2_write_enabled()
    _deny(410, RaidGateCode.LEGACY_API_RETIRED,
          "Legacy encounters lack committed hero authority. Use /raid-v2/rooms.")


def require_compat_v2_write_enabled() -> None:
    """Keep the older parallel Raid writer closed in the named local slice."""
    require_v2_write_enabled()
    if settings.MVP_RAID_PROFILE:
        _deny(410, RaidGateCode.LEGACY_API_RETIRED,
              "Compatibility Raid writers are unavailable in the canonical nonfatal local profile.")


def require_compat_worker_enabled() -> None:
    require_worker_enabled()
    if settings.MVP_RAID_PROFILE:
        _deny(410, RaidGateCode.LEGACY_API_RETIRED,
              "Compatibility Raid workers are unavailable in the canonical nonfatal local profile.")


def require_actor_user(actor_user_id: int, target_user_id: int) -> None:
    """Reject request-body user impersonation at a reusable boundary."""
    if int(actor_user_id) != int(target_user_id):
        _deny(403, RaidGateCode.USER_IMPERSONATION_FORBIDDEN,
              "The authenticated principal cannot act for another user.")
