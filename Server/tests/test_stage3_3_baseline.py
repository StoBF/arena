"""Source archives are data, never a training set or a database fixture."""
from pathlib import Path
import pytest
from tests.stage3_3_baseline import audit, ledger, resolve, verify


def test_recompute_all_exchange_controls():
    proof = audit(Path(__file__).resolve().parents[2]/"artifacts/stage3_2-20261219-1954")
    verify(proof)
    assert proof["unique_simulations"] == 174 and proof["attack_counts"]["frames"] == 743
    assert {g["key"] for g in proof["groups"] if any(
        c[-1]=="free_at_reaction_then_paid" for c in g.get("last_frame_attack_lock", [])
    )} == {"room-4-0", "room-5-1"}


def test_gross_credit_and_debit_cannot_cancel_out_in_audit():
    rows = [[1,2,-1,"dodge_attempt",6,12,6],[3,4,1,"idle",6,6,12]]
    assert ledger(rows,12,12) == {"-1:dodge_attempt":-6,"+1:idle":6}
    with pytest.raises(AssertionError):
        ledger(rows+rows,12,12)
    with pytest.raises(AssertionError):
        ledger(rows,12,14)


def test_alias_has_no_independent_outcome_or_recursive_fallback():
    assert resolve("reserve",{"reserve":{"alias":"contact"},"contact":{}})=="contact"
    with pytest.raises(ValueError):
        resolve("a",{"a":{"alias":"b"},"b":{"alias":"a"}})
