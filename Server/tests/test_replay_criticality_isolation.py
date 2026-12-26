"""The API serializer and Godot must use envelope-only protocol criticality."""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.routers.combat_replays import _serialize_event


def row(event_type="DEBUG_FUTURE", importance=0, payload=None):
    return SimpleNamespace(event_type=event_type, importance=importance, payload_json=payload or {},
                           event_schema_version=1, seq=2, tick=3, time_ms=300, phase="ENGAGEMENT",
                           actor_combatant_id="a0", target_ids_json=["b0"], presentation_hints_json={},
                           position_x_cm=10, position_z_cm=20, facing_deg=0, cinematic_tags_json=[])


@pytest.mark.parametrize("payload", [{}, {"critical": True}, {"importance": 100}, {"optional_telemetry": True}])
@pytest.mark.parametrize("importance", [0, 49, 50, 100])
def test_unknown_event_protocol_criticality_uses_envelope(importance, payload):
    if importance >= 50:
        with pytest.raises(HTTPException) as caught:
            _serialize_event("contract", row(importance=importance, payload=payload))
        assert caught.value.detail["code"] == "UNKNOWN_CRITICAL_EVENT"
    else:
        event = _serialize_event("contract", row(importance=importance, payload=payload))
        assert event["payload"] == payload
        assert event["importance"] == importance
        assert event["seq"] == 2 and event["tick"] == 3


@pytest.mark.parametrize("event_type", ["TRAUMA_CHANGED", "INJURY_APPLIED", "INJURY_WORSENED"])
@pytest.mark.parametrize("critical", [False, True])
def test_supported_trauma_serialization_preserves_gameplay_criticality(event_type, critical):
    payload = {"target_id": "b0", "hit_zone": "TORSO", "trauma_after": 55.5,
               "severity": "MODERATE", "critical": critical}
    event = _serialize_event("contract", row(event_type, 100, payload))
    assert event["event_type"] == event_type and event["payload"] == payload
    assert event["importance"] == 100
    assert "critical" not in event
