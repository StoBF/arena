"""Canonical Combat V2 authority configuration and room decision policy.

All room-facing runtime paths and status/health diagnostics must consume the
same :class:`CombatV2AuthorityDecision`.  This module deliberately does not
import or execute a simulator; it only resolves configuration and policy.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import re
from typing import Any

from app.core.config import configuration_source, settings


MAX_TACTICAL_ROOM_ID = 2_147_483_647
_ROOM_ID_TOKEN = re.compile(r"^[0-9]+$")


class CombatV2AuthorityMode(str, Enum):
    """Supported Combat V2 rollout modes."""

    DISABLED = "disabled"
    PREPARE_ONLY = "prepare_only"
    DUAL_RUN_COMPARE = "dual_run_compare"
    AUTHORITY_WITH_LEGACY_FALLBACK = "authority_with_legacy_fallback"
    FULL_AUTHORITY = "full_authority"


class AuthorityReasonCode(str, Enum):
    """Stable machine-readable reasons exposed by status and room diagnostics."""

    AUTHORITY_ENABLED = "AUTHORITY_ENABLED"
    AUTHORITY_DISABLED_BY_MODE = "AUTHORITY_DISABLED_BY_MODE"
    AUTHORITY_DISABLED_BY_ENVIRONMENT = "AUTHORITY_DISABLED_BY_ENVIRONMENT"
    AUTHORITY_ALLOWLIST_MATCH = "AUTHORITY_ALLOWLIST_MATCH"
    AUTHORITY_ALLOWLIST_REJECTED = "AUTHORITY_ALLOWLIST_REJECTED"
    AUTHORITY_INVALID_CONFIGURATION = "AUTHORITY_INVALID_CONFIGURATION"
    AUTHORITY_FALLBACK_ALLOWED = "AUTHORITY_FALLBACK_ALLOWED"
    AUTHORITY_FALLBACK_FORBIDDEN = "AUTHORITY_FALLBACK_FORBIDDEN"


@dataclass(frozen=True, slots=True)
class AllowlistParseResult:
    """Validated allowlist contents without exposing raw operational tokens."""

    entries: frozenset[int]
    malformed_count: int = 0
    duplicate_count: int = 0
    provided: bool = False

    @property
    def valid(self) -> bool:
        return self.malformed_count == 0


@dataclass(frozen=True, slots=True)
class CombatV2AuthorityDecision:
    """One canonical, typed authority decision for a room or status request."""

    requested_mode: str
    effective_mode: CombatV2AuthorityMode
    environment: str
    room_id: int | None
    allowlist_required: bool
    allowlist_match: bool | None
    allowlist_entry_count: int
    allowlist_malformed_count: int
    allowlist_duplicate_count: int
    fallback_allowed: bool
    full_authority_required: bool
    replay_required: bool
    configuration_valid: bool
    reason_code: AuthorityReasonCode
    configuration_source: str
    reason_detail: str

    def as_dict(self) -> dict[str, Any]:
        """Serialize safe diagnostics; never include the actual allowlist."""

        return {
            "requested_mode": self.requested_mode,
            "effective_mode": self.effective_mode.value,
            "environment": self.environment,
            "room_id": self.room_id,
            "allowlist_required": self.allowlist_required,
            "allowlist_match": self.allowlist_match,
            "allowlist_entry_count": self.allowlist_entry_count,
            "allowlist_malformed_count": self.allowlist_malformed_count,
            "allowlist_duplicate_count": self.allowlist_duplicate_count,
            "fallback_allowed": self.fallback_allowed,
            "full_authority_required": self.full_authority_required,
            "replay_required": self.replay_required,
            "configuration_valid": self.configuration_valid,
            "configuration_reason": self.reason_code.value,
            "configuration_source": self.configuration_source,
            "reason_detail": self.reason_detail,
        }


def parse_combat_v2_room_allowlist_result(raw_allowlist: str | None) -> AllowlistParseResult:
    """Parse a comma-separated positive room-ID allowlist.

    Empty/absent input is a valid empty set.  Every non-empty token must be a
    decimal positive 32-bit room ID; malformed tokens are reported rather than
    silently discarded.  Duplicate IDs are accepted and counted because they
    do not create ambiguous matching semantics.
    """

    raw = "" if raw_allowlist is None else str(raw_allowlist)
    if not raw.strip():
        return AllowlistParseResult(entries=frozenset(), provided=False)

    entries: set[int] = set()
    malformed_count = 0
    duplicate_count = 0
    for raw_token in raw.split(","):
        token = raw_token.strip()
        if not token or _ROOM_ID_TOKEN.fullmatch(token) is None:
            malformed_count += 1
            continue
        room_id = int(token)
        if room_id <= 0 or room_id > MAX_TACTICAL_ROOM_ID:
            malformed_count += 1
            continue
        if room_id in entries:
            duplicate_count += 1
        entries.add(room_id)
    return AllowlistParseResult(
        entries=frozenset(entries),
        malformed_count=malformed_count,
        duplicate_count=duplicate_count,
        provided=True,
    )


def parse_combat_v2_room_allowlist(
    raw_allowlist: str | None,
    *,
    strict: bool = True,
) -> frozenset[int]:
    """Return validated room IDs, raising on malformed configuration.

    ``strict=False`` is available for callers that need to inspect valid
    entries while presenting diagnostics, but authority resolution always uses
    the strict result object and fails closed on malformed input.
    """

    result = parse_combat_v2_room_allowlist_result(raw_allowlist)
    if strict and not result.valid:
        raise ValueError("COMBAT_V2_ROOM_ALLOWLIST contains malformed room-id tokens")
    return result.entries


def _normalize_mode(raw_mode: str | CombatV2AuthorityMode | None) -> str:
    if isinstance(raw_mode, CombatV2AuthorityMode):
        return raw_mode.value
    return str(raw_mode or "").strip().lower()


def _decision(
    *,
    requested_mode: str,
    effective_mode: CombatV2AuthorityMode,
    environment: str,
    room_id: int | None,
    allowlist: AllowlistParseResult,
    allowlist_required: bool,
    allowlist_match: bool | None,
    fallback_allowed: bool,
    configuration_valid: bool,
    reason_code: AuthorityReasonCode,
    configuration_source_name: str,
    reason_detail: str,
) -> CombatV2AuthorityDecision:
    return CombatV2AuthorityDecision(
        requested_mode=requested_mode,
        effective_mode=effective_mode,
        environment=environment,
        room_id=room_id,
        allowlist_required=allowlist_required,
        allowlist_match=allowlist_match,
        allowlist_entry_count=len(allowlist.entries),
        allowlist_malformed_count=allowlist.malformed_count,
        allowlist_duplicate_count=allowlist.duplicate_count,
        fallback_allowed=fallback_allowed,
        full_authority_required=effective_mode == CombatV2AuthorityMode.FULL_AUTHORITY,
        replay_required=effective_mode
        in (
            CombatV2AuthorityMode.FULL_AUTHORITY,
            CombatV2AuthorityMode.AUTHORITY_WITH_LEGACY_FALLBACK,
        ),
        configuration_valid=configuration_valid,
        reason_code=reason_code,
        configuration_source=configuration_source_name,
        reason_detail=reason_detail,
    )


def resolve_combat_v2_authority_decision(
    room_id: int | None = None,
    *,
    configured_mode: str | CombatV2AuthorityMode | None = None,
    room_allowlist: str | None = None,
    require_allowlist_for_authority: bool | None = None,
    fallback_to_legacy: bool | None = None,
    environment: str | None = None,
) -> CombatV2AuthorityDecision:
    """Resolve one canonical authority decision.

    Precedence is explicit runtime parameters, then process environment (or
    dotenv-loaded settings), then environment-specific defaults.  Invalid
    values start fail-closed with ``effective_mode=disabled`` and a degraded
    status reason; they are never reported as an active requested mode.
    """

    explicit_runtime = any(
        value is not None
        for value in (
            configured_mode,
            room_allowlist,
            require_allowlist_for_authority,
            fallback_to_legacy,
            environment,
        )
    )
    source_name = "runtime_parameter" if explicit_runtime else configuration_source(
        "COMBAT_V2_AUTHORITY_MODE",
        "COMBAT_V2_ROOM_ALLOWLIST",
        "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY",
        "COMBAT_V2_AUTHORITY_FALLBACK_TO_LEGACY",
    )
    raw_mode = settings.COMBAT_V2_AUTHORITY_MODE if configured_mode is None else configured_mode
    requested_mode = _normalize_mode(raw_mode)
    env = str(environment if environment is not None else settings.APP_ENV).strip().lower() or "unknown"
    require_allowlist = (
        bool(settings.COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY)
        if require_allowlist_for_authority is None
        else bool(require_allowlist_for_authority)
    )
    fallback_policy = (
        bool(settings.COMBAT_V2_AUTHORITY_FALLBACK_TO_LEGACY)
        if fallback_to_legacy is None
        else bool(fallback_to_legacy)
    )
    raw_allowlist = settings.COMBAT_V2_ROOM_ALLOWLIST if room_allowlist is None else room_allowlist
    allowlist = parse_combat_v2_room_allowlist_result(raw_allowlist)
    normalized_room_id: int | None
    try:
        normalized_room_id = None if room_id is None else int(room_id)
    except (TypeError, ValueError):
        normalized_room_id = None
    room_id_invalid = room_id is not None and (
        normalized_room_id is None
        or normalized_room_id <= 0
        or normalized_room_id > MAX_TACTICAL_ROOM_ID
    )
    allowlist_match = (
        None if normalized_room_id is None else normalized_room_id in allowlist.entries
    )

    if not requested_mode or requested_mode not in {item.value for item in CombatV2AuthorityMode}:
        return _decision(
            requested_mode=requested_mode,
            effective_mode=CombatV2AuthorityMode.DISABLED,
            environment=env,
            room_id=normalized_room_id,
            allowlist=allowlist,
            allowlist_required=require_allowlist,
            allowlist_match=allowlist_match,
            fallback_allowed=False,
            configuration_valid=False,
            reason_code=AuthorityReasonCode.AUTHORITY_INVALID_CONFIGURATION,
            configuration_source_name=source_name,
            reason_detail="Unknown or missing COMBAT_V2_AUTHORITY_MODE; authority is disabled.",
        )

    mode = CombatV2AuthorityMode(requested_mode)
    if not allowlist.valid or room_id_invalid:
        return _decision(
            requested_mode=requested_mode,
            effective_mode=CombatV2AuthorityMode.DISABLED,
            environment=env,
            room_id=normalized_room_id,
            allowlist=allowlist,
            allowlist_required=require_allowlist,
            allowlist_match=allowlist_match,
            fallback_allowed=False,
            configuration_valid=False,
            reason_code=AuthorityReasonCode.AUTHORITY_INVALID_CONFIGURATION,
            configuration_source_name=source_name,
            reason_detail="Malformed allowlist or invalid room ID; authority is disabled.",
        )

    if mode == CombatV2AuthorityMode.DISABLED:
        default_disabled = source_name == "default" and env not in (
            "development",
            "dev",
            "local",
            "test",
            "testing",
        )
        return _decision(
            requested_mode=requested_mode,
            effective_mode=mode,
            environment=env,
            room_id=normalized_room_id,
            allowlist=allowlist,
            allowlist_required=require_allowlist,
            allowlist_match=allowlist_match,
            fallback_allowed=False,
            configuration_valid=True,
            reason_code=(
                AuthorityReasonCode.AUTHORITY_DISABLED_BY_ENVIRONMENT
                if default_disabled
                else AuthorityReasonCode.AUTHORITY_DISABLED_BY_MODE
            ),
            configuration_source_name=source_name,
            reason_detail="Combat V2 authority is explicitly disabled.",
        )

    if require_allowlist:
        if not allowlist.entries or normalized_room_id is None or not allowlist_match:
            return _decision(
                requested_mode=requested_mode,
                effective_mode=CombatV2AuthorityMode.DISABLED,
                environment=env,
                room_id=normalized_room_id,
                allowlist=allowlist,
                allowlist_required=True,
                allowlist_match=allowlist_match,
                fallback_allowed=False,
                configuration_valid=True,
                reason_code=AuthorityReasonCode.AUTHORITY_ALLOWLIST_REJECTED,
                configuration_source_name=source_name,
                reason_detail="Room is not admitted by the required authority allowlist.",
            )
        allowlist_reason = AuthorityReasonCode.AUTHORITY_ALLOWLIST_MATCH
    else:
        allowlist_reason = AuthorityReasonCode.AUTHORITY_ENABLED

    fallback_allowed_effective = (
        mode == CombatV2AuthorityMode.AUTHORITY_WITH_LEGACY_FALLBACK and fallback_policy
    )
    if mode == CombatV2AuthorityMode.AUTHORITY_WITH_LEGACY_FALLBACK and not fallback_policy:
        reason = AuthorityReasonCode.AUTHORITY_FALLBACK_FORBIDDEN
        detail = "Legacy fallback is disabled; Combat V2 failure remains non-completing."
    elif mode == CombatV2AuthorityMode.AUTHORITY_WITH_LEGACY_FALLBACK:
        reason = (
            AuthorityReasonCode.AUTHORITY_ALLOWLIST_MATCH
            if require_allowlist
            else AuthorityReasonCode.AUTHORITY_FALLBACK_ALLOWED
        )
        detail = "Combat V2 is authoritative when successful; configured failure classes may fall back."
    else:
        reason = allowlist_reason
        detail = "Combat V2 authority decision is enabled for this room."
    return _decision(
        requested_mode=requested_mode,
        effective_mode=mode,
        environment=env,
        room_id=normalized_room_id,
        allowlist=allowlist,
        allowlist_required=require_allowlist,
        allowlist_match=allowlist_match,
        fallback_allowed=fallback_allowed_effective,
        configuration_valid=True,
        reason_code=reason,
        configuration_source_name=source_name,
        reason_detail=detail,
    )


def resolve_combat_v2_room_mode(
    room_id: int,
    *,
    configured_mode: str | CombatV2AuthorityMode | None = None,
    room_allowlist: str | None = None,
    require_allowlist_for_authority: bool | None = None,
) -> CombatV2AuthorityMode:
    """Backward-compatible mode-only wrapper backed by the canonical resolver."""

    return resolve_combat_v2_authority_decision(
        room_id,
        configured_mode=configured_mode,
        room_allowlist=room_allowlist,
        require_allowlist_for_authority=require_allowlist_for_authority,
    ).effective_mode


__all__ = [
    "AllowlistParseResult",
    "AuthorityReasonCode",
    "CombatV2AuthorityDecision",
    "CombatV2AuthorityMode",
    "MAX_TACTICAL_ROOM_ID",
    "parse_combat_v2_room_allowlist",
    "parse_combat_v2_room_allowlist_result",
    "resolve_combat_v2_authority_decision",
    "resolve_combat_v2_room_mode",
]
