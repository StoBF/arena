"""Private fixture-bound candidate evaluation; no production settlement adapter."""
from app.services.combat_v2.causal_validator import _certificate_batch, fail
from app.services.combat_v2.precision_evidence import SubjectBinding, shadow_decision, SHADOW_POLICY
from app.services.combat_v2.precision_numeric import checksum
from app.services.combat_v2.causal_validation_state import detached


def evaluate_fixture(graph, *, initial, events, receipt, trusted_source_checksum, bindings):
    return evaluate_fixture_with_certificates(graph, initial=initial, events=events, receipt=receipt,
        trusted_source_checksum=trusted_source_checksum, bindings=bindings)[1]


def evaluate_fixture_with_certificates(graph, *, initial, events, receipt, trusted_source_checksum, bindings):
    """One validated batch for both views; callers cannot inject certificates."""
    if any(type(b) is not SubjectBinding for b in bindings):
        fail("trusted fixture binding object required")
    initial = detached(initial)
    battle_uuid, initial_checksum = initial["battle_uuid"], checksum(initial)
    required = {p["combatant_id"] for p in initial["participants"] if p["team_id"] == "a"}
    # Frozen dataclasses can still be altered through object.__setattr__ by
    # their owner. Retain new checked values, not caller-owned binding objects.
    admitted_bindings = tuple(SubjectBinding(b.actor,b.subject,b.epoch,b.revision,b.lock_checksum) for b in bindings)
    bound = {b.actor:b for b in admitted_bindings}
    if set(bound) != required or len(bound) != len(admitted_bindings):
        fail("missing/duplicate/foreign fixture subject")
    for b in admitted_bindings:
        if b.lock_checksum != initial_checksum:
            fail("fixture frozen-lock binding")
    certificate_rows, logical = _certificate_batch(graph,initial=initial,events=events,receipt=receipt,trusted_source_checksum=trusted_source_checksum)
    result = []
    for certificate in certificate_rows:
        if certificate["target"] not in bound:
            continue
        b = bound[certificate["target"]]
        contact = logical["nodes"][certificate["contact_node"]]["payload"]["contact"]
        outcome = shadow_decision(contact) if certificate["qualified"] else certificate["shadow"]
        body = dict(version="causal_shadow_fixture_v1", policy=SHADOW_POLICY, battle_uuid=battle_uuid,
                    initial_checksum=initial_checksum, graph_checksum=logical["checksum"], source_checksum=trusted_source_checksum,
                    certificate_checksum=certificate["checksum"], contact=contact, subject=b.subject, life_epoch=str(b.epoch),
                    life_revision=str(b.revision), lock_checksum=b.lock_checksum, binding_authority="ISOLATED_TEST_FIXTURE",
                    outcome=outcome, authoritative=False, settlement_eligible=False)
        result.append({**body,"checksum":checksum(body)})
    return certificate_rows, result
