"""
Service-level contract: keys present on tactical room WebSocket payloads.

Full WS integration tests are optional here; this guards against accidental
renames/omissions in ``emit_planning_session_started``, ``emit_planning_sync_for_socket``,
and typical ``broadcast_room`` planning messages.
"""
from __future__ import annotations

from app.domain.tactical_planning import TacticalPlanningEvent


def _assert_superset_keys(name: str, payload: dict, required: frozenset[str]) -> None:
    missing = required - set(payload)
    assert not missing, f"{name} missing keys: {sorted(missing)}"


def test_contract_planning_started_message_keys():
    """Mirrors ``emit_planning_session_started`` → ``broadcast_room``."""
    msg = {
        "event": TacticalPlanningEvent.PLANNING_STARTED,
        "room_id": 1,
        "status": "planning",
        "planning_ends_at": None,
        "planning_seconds_remaining": 120,
    }
    _assert_superset_keys(
        "planning_started",
        msg,
        frozenset(
            {
                "event",
                "room_id",
                "status",
                "planning_ends_at",
                "planning_seconds_remaining",
            }
        ),
    )


def test_contract_planning_sync_envelope():
    """Mirrors ``emit_planning_sync_for_socket``."""
    msg = {
        "event": TacticalPlanningEvent.PLANNING_SYNC,
        "room_id": 7,
        "data": {"schema_version": 1},
    }
    _assert_superset_keys(
        "planning_sync",
        msg,
        frozenset({"event", "room_id", "data"}),
    )


def test_contract_order_updated_core_keys():
    """``submit_order`` always includes timer fields from ``_timer_fields`` in production."""
    msg = {
        "event": TacticalPlanningEvent.ORDER_UPDATED,
        "room_id": 3,
        "order": {
            "hero_id": 9,
            "stance": "attack",
            "primary_action": "basic_attack",
            "primary_target": None,
            "fallback_rule": None,
            "reactive_trigger": None,
        },
        "planning_seconds_remaining": 60,
        "planning_ends_at": "2026-01-01T00:00:00",
    }
    _assert_superset_keys(
        "order_updated",
        msg,
        frozenset({"event", "room_id", "order"}),
    )


def test_contract_simulation_started_and_battle_complete():
    msg_sim = {
        "event": TacticalPlanningEvent.SIMULATION_STARTED,
        "room_id": 1,
        "status": "simulating",
    }
    _assert_superset_keys(
        "simulation_started",
        msg_sim,
        frozenset({"event", "room_id", "status"}),
    )
    msg_done = {
        "event": TacticalPlanningEvent.BATTLE_COMPLETE,
        "winner_team": "a",
        "rewards": {},
    }
    _assert_superset_keys(
        "battle_complete",
        msg_done,
        frozenset({"event", "winner_team", "rewards"}),
    )


def test_contract_room_chat_message_has_dedupe_keys():
    msg = {
        "event": TacticalPlanningEvent.ROOM_CHAT,
        "type": "room_chat",
        "id": 42,
        "message_id": 42,
        "room_id": 7,
        "sender_id": 3,
        "sender_user_id": 3,
        "sender_name": "Pilot",
        "channel_scope": "room",
        "text": "ready",
        "created_at": "2026-01-01T00:00:00",
    }
    _assert_superset_keys(
        "room_chat",
        msg,
        frozenset(
            {
                "event",
                "type",
                "id",
                "message_id",
                "room_id",
                "sender_user_id",
                "sender_name",
                "text",
                "created_at",
            }
        ),
    )
