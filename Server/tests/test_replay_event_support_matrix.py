"""Contract guard for the server event enum and client replay policy."""

from __future__ import annotations

import re
from pathlib import Path

from app.schemas.combat_v2_events import CombatV2EventType
from app.services.combat_v2.replay_versioning import (
    CRITICAL_EVENT_TYPES,
    NON_CRITICAL_EVENT_TYPES,
)


ROOT = Path(__file__).resolve().parents[2]
MATRIX = ROOT / "REPLAY_EVENT_SUPPORT_MATRIX.md"
CLIENT_POLICY = ROOT / "client" / "scripts" / "combat_replay" / "ReplayCompatibility.gd"


def _matrix_events() -> set[str]:
    rows = MATRIX.read_text(encoding="utf-8").splitlines()
    return {
        match.group(1)
        for line in rows
        if (match := re.match(r"^\| ([A-Z][A-Z0-9_]+) \|", line))
    }


def _client_policy_events() -> set[str]:
    source = CLIENT_POLICY.read_text(encoding="utf-8")
    start = source.index("const EVENT_POLICY := {")
    end = source.index("}\n\n\nstatic func ok", start)
    return set(re.findall(r'"([A-Z][A-Z0-9_]+)"\s*:', source[start:end]))


def test_active_server_events_have_client_policy_and_matrix_row() -> None:
    server_events = {item.value for item in CombatV2EventType}
    assert server_events == _matrix_events()
    assert server_events == _client_policy_events()
    assert server_events == CRITICAL_EVENT_TYPES | NON_CRITICAL_EVENT_TYPES


def test_generated_matrix_matches_authoritative_sources() -> None:
    from scripts.generate_replay_event_matrix import render

    assert MATRIX.read_text(encoding="utf-8") == render()


def test_policies_match_applier_and_critical_type_inventory() -> None:
    from scripts.generate_replay_event_matrix import CLIENT, gd_dictionary, handlers, policies

    policy, applied = policies(), handlers()
    assert set(policy) == set(applied)
    assert set(policy.values()) <= {"state", "visual", "defer"}
    for event, mode in policy.items():
        no_op = "no-op" in applied[event] or "no event-specific mutation" in applied[event]
        assert (mode == "defer") == no_op, (event, mode, applied[event])
    source = (CLIENT / "ReplayCompatibility.gd").read_text()
    assert set(gd_dictionary(source, "CRITICAL_EVENT_TYPES")) == CRITICAL_EVENT_TYPES
    for event in ("TRAUMA_CHANGED", "INJURY_APPLIED", "INJURY_WORSENED"):
        assert policy[event] == "state"
        assert applied[event] == "apply_trauma_state"

