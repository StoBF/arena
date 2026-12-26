from app.core.config import (
    _default_combat_v2_authority_mode_for_env,
    _default_combat_v2_require_allowlist_for_env,
)
from app.services.combat_v2.authority_mode import (
    AuthorityReasonCode,
    CombatV2AuthorityMode,
    parse_combat_v2_room_allowlist,
    parse_combat_v2_room_allowlist_result,
    resolve_combat_v2_authority_decision,
    resolve_combat_v2_room_mode,
)


def test_parse_combat_v2_room_allowlist_reports_invalid_tokens():
    result = parse_combat_v2_room_allowlist_result("5, 7, nope, , -1, 0, 7")

    assert result.entries == frozenset({5, 7})
    assert result.malformed_count == 4
    assert result.duplicate_count == 1
    try:
        parse_combat_v2_room_allowlist("5, nope")
    except ValueError:
        pass
    else:
        raise AssertionError("malformed allowlist must fail closed")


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


def test_canonical_decision_exposes_full_authority_contract():
    decision = resolve_combat_v2_authority_decision(
        55,
        configured_mode=" full_authority ",
        room_allowlist="55,55",
        require_allowlist_for_authority=True,
        fallback_to_legacy=False,
        environment="testing",
    )

    assert decision.effective_mode is CombatV2AuthorityMode.FULL_AUTHORITY
    assert decision.allowlist_match is True
    assert decision.allowlist_entry_count == 1
    assert decision.allowlist_duplicate_count == 1
    assert decision.full_authority_required is True
    assert decision.replay_required is True
    assert decision.fallback_allowed is False
    assert decision.reason_code is AuthorityReasonCode.AUTHORITY_ALLOWLIST_MATCH


def test_canonical_decision_rejects_empty_required_allowlist():
    decision = resolve_combat_v2_authority_decision(
        55,
        configured_mode="full_authority",
        room_allowlist="",
        require_allowlist_for_authority=True,
        environment="production",
    )

    assert decision.effective_mode is CombatV2AuthorityMode.DISABLED
    assert decision.reason_code is AuthorityReasonCode.AUTHORITY_ALLOWLIST_REJECTED
    assert decision.configuration_valid is True


def test_canonical_decision_rejects_malformed_allowlist_and_invalid_mode():
    malformed = resolve_combat_v2_authority_decision(
        55,
        configured_mode="full_authority",
        room_allowlist="55,not-a-room",
        require_allowlist_for_authority=True,
        environment="production",
    )
    invalid_mode = resolve_combat_v2_authority_decision(
        55,
        configured_mode="unknown_mode",
        room_allowlist="55",
        require_allowlist_for_authority=False,
        environment="production",
    )

    assert malformed.effective_mode is CombatV2AuthorityMode.DISABLED
    assert malformed.reason_code is AuthorityReasonCode.AUTHORITY_INVALID_CONFIGURATION
    assert malformed.configuration_valid is False
    assert invalid_mode.effective_mode is CombatV2AuthorityMode.DISABLED
    assert invalid_mode.reason_code is AuthorityReasonCode.AUTHORITY_INVALID_CONFIGURATION


def test_canonical_decision_marks_fallback_policy_explicit():
    allowed = resolve_combat_v2_authority_decision(
        55,
        configured_mode="authority_with_legacy_fallback",
        room_allowlist="55",
        require_allowlist_for_authority=True,
        fallback_to_legacy=True,
        environment="production",
    )
    forbidden = resolve_combat_v2_authority_decision(
        55,
        configured_mode="authority_with_legacy_fallback",
        room_allowlist="55",
        require_allowlist_for_authority=True,
        fallback_to_legacy=False,
        environment="production",
    )

    assert allowed.fallback_allowed is True
    assert forbidden.fallback_allowed is False
    assert forbidden.reason_code is AuthorityReasonCode.AUTHORITY_FALLBACK_FORBIDDEN
