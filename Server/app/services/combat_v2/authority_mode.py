"""Combat V2 room-level authority mode resolution."""

from __future__ import annotations

from enum import Enum

from app.core.config import settings


class CombatV2AuthorityMode(str, Enum):
    """Supported Combat V2 rollout modes for the current control-plane slice."""

    DISABLED = "disabled"
    PREPARE_ONLY = "prepare_only"
    DUAL_RUN_COMPARE = "dual_run_compare"
    AUTHORITY_WITH_LEGACY_FALLBACK = "authority_with_legacy_fallback"
    FULL_AUTHORITY = "full_authority"


def parse_combat_v2_room_allowlist(raw_allowlist: str | None) -> frozenset[int]:
    """Parse a comma-separated allowlist into a stable set of positive room ids."""

    allowed_room_ids: set[int] = set()
    for token in str(raw_allowlist or "").split(","):
        token = token.strip()
        if not token:
            continue
        try:
            room_id = int(token)
        except (TypeError, ValueError):
            continue
        if room_id > 0:
            allowed_room_ids.add(room_id)
    return frozenset(allowed_room_ids)


def resolve_combat_v2_room_mode(
    room_id: int,
    *,
    configured_mode: str | CombatV2AuthorityMode | None = None,
    room_allowlist: str | None = None,
    require_allowlist_for_authority: bool | None = None,
) -> CombatV2AuthorityMode:
    """Resolve the effective Combat V2 mode for one room.

    Only ``disabled``, ``prepare_only``, ``dual_run_compare``,
    ``authority_with_legacy_fallback``, and ``full_authority`` are valid in
    this slice.
    Any other configured value falls back to ``disabled``.
    """

    raw_mode = configured_mode
    if raw_mode is None:
        raw_mode = settings.COMBAT_V2_AUTHORITY_MODE
    if isinstance(raw_mode, CombatV2AuthorityMode):
        mode = raw_mode
    else:
        try:
            mode = CombatV2AuthorityMode(str(raw_mode or "").strip().lower())
        except ValueError:
            return CombatV2AuthorityMode.DISABLED

    if mode == CombatV2AuthorityMode.DISABLED:
        return mode

    require_allowlist = settings.COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY
    if require_allowlist_for_authority is not None:
        require_allowlist = bool(require_allowlist_for_authority)
    if not require_allowlist:
        return mode

    raw_allowlist = settings.COMBAT_V2_ROOM_ALLOWLIST
    if room_allowlist is not None:
        raw_allowlist = room_allowlist
    allowed_room_ids = parse_combat_v2_room_allowlist(raw_allowlist)
    if int(room_id) in allowed_room_ids:
        return mode
    return CombatV2AuthorityMode.DISABLED


__all__ = [
    "CombatV2AuthorityMode",
    "parse_combat_v2_room_allowlist",
    "resolve_combat_v2_room_mode",
]
