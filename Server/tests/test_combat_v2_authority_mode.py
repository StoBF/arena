from app.core.config import (
    _default_combat_v2_authority_mode_for_env,
    _default_combat_v2_require_allowlist_for_env,
)
from app.services.combat_v2.authority_mode import (
    CombatV2AuthorityMode,
    parse_combat_v2_room_allowlist,
    resolve_combat_v2_room_mode,
)


def test_parse_combat_v2_room_allowlist_ignores_invalid_tokens():
    allowed = parse_combat_v2_room_allowlist("5, 7, nope, , -1, 0, 7")

    assert allowed == frozenset({5, 7})


def test_default_combat_v2_authority_is_enabled_for_local_development():
    assert _default_combat_v2_authority_mode_for_env("development") == "full_authority"
    assert _default_combat_v2_authority_mode_for_env("local") == "full_authority"
    assert _default_combat_v2_require_allowlist_for_env("development") == "false"


def test_default_combat_v2_authority_stays_opt_in_for_production():
    assert _default_combat_v2_authority_mode_for_env("production") == "disabled"
    assert _default_combat_v2_require_allowlist_for_env("production") == "true"


def test_resolve_combat_v2_room_mode_invalid_mode_falls_back_to_disabled():
    mode = resolve_combat_v2_room_mode(
        55,
        configured_mode="not_a_real_mode",
        room_allowlist="55",
        require_allowlist_for_authority=False,
    )

    assert mode == CombatV2AuthorityMode.DISABLED


def test_resolve_combat_v2_room_mode_allowlist_rejection_falls_back_to_disabled():
    mode = resolve_combat_v2_room_mode(
        55,
        configured_mode="prepare_only",
        room_allowlist="99, 100",
        require_allowlist_for_authority=True,
    )

    assert mode == CombatV2AuthorityMode.DISABLED


def test_resolve_combat_v2_room_mode_allowlist_accepts_prepare_only():
    mode = resolve_combat_v2_room_mode(
        55,
        configured_mode="prepare_only",
        room_allowlist="55, 100",
        require_allowlist_for_authority=True,
    )

    assert mode == CombatV2AuthorityMode.PREPARE_ONLY


def test_resolve_combat_v2_room_mode_allowlist_accepts_dual_run_compare():
    mode = resolve_combat_v2_room_mode(
        55,
        configured_mode="dual_run_compare",
        room_allowlist="55, 100",
        require_allowlist_for_authority=True,
    )

    assert mode == CombatV2AuthorityMode.DUAL_RUN_COMPARE


def test_resolve_combat_v2_room_mode_allowlist_accepts_authority_with_legacy_fallback():
    mode = resolve_combat_v2_room_mode(
        55,
        configured_mode="authority_with_legacy_fallback",
        room_allowlist="55, 100",
        require_allowlist_for_authority=True,
    )

    assert mode == CombatV2AuthorityMode.AUTHORITY_WITH_LEGACY_FALLBACK


def test_resolve_combat_v2_room_mode_allowlist_accepts_full_authority():
    mode = resolve_combat_v2_room_mode(
        55,
        configured_mode="full_authority",
        room_allowlist="55, 100",
        require_allowlist_for_authority=True,
    )

    assert mode == CombatV2AuthorityMode.FULL_AUTHORITY
