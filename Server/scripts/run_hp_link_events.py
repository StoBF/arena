"""Explicit local A1.2 event-contract evidence; never a public replay writer."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys


def capture_examples():
    from scripts.run_hp_link_fixture import (
        fixture_commands, fixture_initial_state, held_context, resource_view,
    )
    from app.services.combat_v2.hp_link_events import HpLinkEventCollector
    from app.services.combat_v2.hp_link_runtime import install_fixture
    from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel, run_battle

    examples = []
    for name, actor_options, fixture_options in (
        ('split_20', {}, {}),
        ('full_donor', {'hp_a': 100}, {}),
        ('recipient_missing_3', {'hp_c': 97}, {}),
        ('full_recipient', {'hp_c': 100}, {}),
        ('insufficient_upkeep', {'stamina_b': 4}, {}),
        ('exact_upkeep', {'stamina_b': 5}, {}),
        ('zero_fraction', {}, {'fraction': 0}),
        ('zero_cost', {}, {'upkeep': 0}),
        ('odd_budget', {}, {'budget': 7, 'fraction': 500000}),
    ):
        context = held_context(fixture_initial_state(**actor_options))
        install_fixture(context, fixture_commands(expiry=2, **fixture_options))
        collector = HpLinkEventCollector()
        collector.attach(context)
        before = resource_view(context)
        kernel = CombatV2SimulationKernel(max_ticks=3)
        for tick in range(3):
            context.current_tick = tick
            kernel._process_tick(context)
        after = resource_view(context)
        packet = collector.export(context)
        pulse = next(row.to_dict() for row in context.hp_link_state.diagnostics if row.kind == 'pulse')
        assert after['a0']['hp'] - before['a0']['hp'] == pulse['donor_restored']
        assert after['c0']['hp'] - before['c0']['hp'] == pulse['recipient_restored']
        assert before['b0']['stamina'] - after['b0']['stamina'] == pulse['paid_stamina']
        assert before['b0']['hp'] == after['b0']['hp']
        assert pulse['source_raw'] == sum(pulse[key] for key in (
            'donor_restored', 'donor_overheal', 'recipient_restored', 'recipient_overheal'))
        examples.append({'case': name, 'before': before, 'after': after,
                         'reconciled': True, 'pulse': pulse, 'contract': packet})

    initial = fixture_initial_state()
    initial = initial.model_copy(update={'participants': [
        actor.model_copy(update={'spawn_x_cm': -2000, 'spawn_z_cm': -1100})
        if actor.combatant_id == 'e0' else actor for actor in initial.participants]})
    collector = HpLinkEventCollector()
    result = run_battle(initial, max_ticks=6, hp_link_fixture=fixture_commands(expiry=3),
                        hp_link_event_capture=collector)
    assert collector.packet is not None
    baseline = run_battle(initial, max_ticks=6, hp_link_fixture=fixture_commands(expiry=3))
    serialized = result.model_dump(mode='json', exclude={'decision_trace'})
    assert serialized == baseline.model_dump(mode='json', exclude={'decision_trace'})
    return {'accounting_examples': examples, 'authoritative_battle': {
        'tick_cap': 6, 'total_ticks': result.total_ticks,
        'end_reason': result.end_reason, 'winner_team': result.winner_team,
        'capture_on_off_exact_result_equal': True,
        'contract': collector.packet,
        'result': serialized,
    }}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True,
                        help='Unused directory for detached experimental JSON only')
    args = parser.parse_args(argv)
    output = args.output.resolve()
    if output.exists():
        parser.error('--output must be unused')
    os.environ.update(APP_ENV='testing', DATABASE_URL='sqlite+aiosqlite:///:memory:',
                      JWT_SECRET_KEY='hp-link-events-local-synthetic-secret', REDIS_URL='',
                      RUN_ALEMBIC_ON_STARTUP='false', COMBAT_V2_TRACE_EXPORT_ENABLED='false',
                      COMBAT_V2_REPLAY_DEBUG_EXPORT='false')
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    data = capture_examples()
    output.mkdir(parents=True, exist_ok=False)
    (output / 'hp-link-event-contracts.json').write_text(
        json.dumps(data, indent=2, sort_keys=True), encoding='utf-8')
    print(json.dumps({'accounting_examples': len(data['accounting_examples']),
                      'all_reconciled': True,
                      'battle_ticks': data['authoritative_battle']['total_ticks'],
                      'output': str(output)}))


if __name__ == '__main__':
    main()
