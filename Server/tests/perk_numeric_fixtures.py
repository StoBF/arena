"""Fixed R1.5 inputs shared by the parity capture and regression tests."""
import hashlib
import json
from types import SimpleNamespace as NS

from app.services.combat_v2.perk_modifiers import build_perk_modifier_totals
from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.simulation_kernel import run_battle
from app.services.combat_v2.simulation_persistence import CombatV2SimulationPersistenceService
from app.services.combat_v2.anatomy_policy import ZONES


def row(modifiers, *, level=1, payload=None, ident=1, active=True):
    return NS(id=ident, perk_id=ident, level=level, is_active=active,
              payload_json=payload, perk=NS(id=ident, max_level=5, modifiers=modifiers))


def hero_fixture(perks=(), *, ident=1, equipment=False):
    return NS(id=ident, owner_id=ident, name=f'Numeric fixture {ident}',
              primary_role='STRIKER', secondary_role=None, hero_generation_level=2,
              stats=NS(health=120, stamina=90, defense=20, vision=11,
                       speed=12, agility=13, luck=7, willpower=8),
              equipment_items=[NS(item=NS(bonus_health=12, bonus_defense=7,
                                          combat_metadata={'coverage_zones': ['TORSO']}))] if equipment else [],
              perks=list(perks), skills=[], tags=[])


def participant(hero, *, team='a'):
    return CombatSnapshotBuilder(None)._build_participant_snapshot(
        room=NS(id=71, mode='one_v_one'), hero=hero, team_id=team, slot_index=0,
        team_hero_ids=[hero.id], order=None, team_directive={}, trust_map={},
        combatant_id_by_hero_id={hero.id: f'{team}-0-hero-{hero.id}'}, build_warnings=[])


def valid_cases():
    return {
        'plain': [],
        'equipment_stacking_override': [
            row({'health': 10, 'health_pct': .1, 'stamina': 5, 'attack_pct': .2}, level=2),
            row({'health': -2, 'health_pct': -.05, 'attack': 0, 'defense_pct': .1},
                ident=2, payload='{"health": 3, "attack": 5}'),
        ],
        'legacy_levels': [row({'health': 2}, level=101),
                          row({'stamina': -1, 'attack_pct': .05}, level=-1, ident=2),
                          row({'speed': 0, 'agility': 1}, level=0, ident=3)],
    }


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def valid_outputs():
    results = {}
    for label, perks in valid_cases().items():
        totals = build_perk_modifier_totals(perks, hero_id=1)
        left = participant(hero_fixture(perks, equipment=label.startswith('equipment')))
        right = participant(hero_fixture(ident=2), team='b')
        state = InitialBattleState(
            schema_version=2, replay_schema_version=2, event_schema_version=2,
            checkpoint_schema_version=2, anatomy_version=2, zone_order=list(ZONES),
            battle_uuid=f'r15-numeric-{label}', room_id=71, mode='one_v_one',
            arena_id='arena_skirmish_v2', tick_rate=10, sim_version='combat_v2_phase1',
            snapshot_checksum=digest([left.model_dump(mode='json'), right.model_dump(mode='json')]),
            seed_fingerprint='r15-fixed-valid-parity', team_a_user_ids=[1], team_b_user_ids=[2],
            team_directives={'a': {}, 'b': {}}, participants=[left, right], build_warnings=[])
        result = run_battle(state, max_ticks=180)
        checkpoints = CombatV2SimulationPersistenceService(None)._build_checkpoints(
            initial_state=state, simulation_result=result)
        results[label] = dict(
            flat=totals.flat_totals, percent=totals.percent_multipliers,
            snapshot=state.model_dump(mode='json'),
            events_sha256=digest([e.model_dump(mode='json') for e in result.events]),
            checkpoints_sha256=digest([c.model_dump(mode='json') for c in checkpoints]),
            event_count=len(result.events), checkpoint_count=len(checkpoints),
            total_ticks=result.total_ticks, winner=result.winner_team)
    return results
