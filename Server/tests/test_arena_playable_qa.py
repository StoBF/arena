"""Independent replay falsification against a real, authorized local recording."""
import copy
import json
from pathlib import Path
import pytest

from tests.arena_playable_acceptance import validate_public


@pytest.fixture
def baseline():
    source=Path(__file__).resolve().parents[2]/"artifacts/arena_playable_ai-20261221-01/baseline-public.json"
    if not source.exists():
        pytest.skip("local baseline evidence must be produced by the real loopback clients")
    return json.loads(source.read_bytes())


def test_authentic_legacy_opened(baseline):
    report=validate_public(baseline,require_policy=False)
    assert report["battle"]=="96a15161-de62-5f35-b6b2-f8c940e43899"
    assert report["events"]==1181 and report["first_damage_tick"]==15
    with pytest.raises(AssertionError,match="missing recorded tactics"):
        validate_public(baseline)


@pytest.mark.parametrize("defect",["wrong_battle","wrong_room","truncated","reordered","substitute_hero",
    "wrong_checkpoint","spoofed_result","missing_contact","wrong_health","duplicate_actor"])
def test_damage_to_ledger_is_detected(baseline,defect):
    package=copy.deepcopy(baseline)
    events=package["events"]
    members=package["manifest"]["initial_state"]["participants"]
    if defect=="wrong_battle":
        events[68]["battle_uuid"]="other"
    elif defect=="wrong_room":
        package["manifest"]["room_id"]+=1
    elif defect=="truncated":
        events.pop()
    elif defect=="reordered":
        events[67],events[68]=events[68],events[67]
    elif defect=="substitute_hero":
        members[1]["hero_id"]=members[0]["hero_id"]
    elif defect=="wrong_checkpoint":
        package["checkpoints"][0]["battle_uuid"]="other"
    elif defect=="spoofed_result":
        package["manifest"]["summary"]["winner_team"]="b"
    elif defect=="missing_contact":
        events.pop(68)
    elif defect=="wrong_health":
        package["checkpoints"][-1]["combatant_states"][0]["hp"]+=1
    elif defect=="duplicate_actor":
        members[1]["combatant_id"]=members[0]["combatant_id"]
    with pytest.raises(AssertionError):
        validate_public(package,require_policy=False)
