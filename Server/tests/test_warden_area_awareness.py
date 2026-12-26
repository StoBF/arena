"""Raid-only awareness uses the very same frozen r2 threat geometry."""
import pytest

from app.services.combat_v2.guard_runtime import choose_active_defense
from app.services.combat_v2.raid_profile_contract import RAID_FULL
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.skill_runtime import SkillActionSelection, classify_skill, start_skill_cast
from app.services.combat_v2.vault_warden_kit_v2 import prototype_warden_specials
from tests.test_combat_v2_movement_runtime import _initial_state, _participant


def context_for(key):
    boss = _participant(combatant_id="boss", team_id="b", hero_id=9, user_id=9,
        role="VANGUARD", spawn_x_cm=0, spawn_z_cm=0).model_copy(update={"snapshot_diagnostics": {
            "actor_type": "raid_boss", "canonical_boss_code": "mvp_vault_warden", "content_revision": "mvp-vault-warden-r2"}})
    boss = prototype_warden_specials(boss)
    heroes = [_participant(combatant_id=cid, team_id="a", hero_id=index, user_id=index,
        role="STRIKER", spawn_x_cm=x, spawn_z_cm=z) for cid, index, x, z in
        [("primary", 1, 100, 0), ("other", 2, 100, 50), ("rear", 3, -100, 0), ("outside", 4, 300, 0), ("hidden", 5, 100, 25)]]
    context = SimulationContext.from_initial_state(_initial_state(battle_uuid="area-awareness", seed_fingerprint="fixed", participants=[boss, *heroes]))
    context.combat_profile = RAID_FULL
    context.arena_runtime = None
    source = context.combatants_by_id["boss"]
    source.facing_deg = 0
    for hero in heroes:
        actor = context.combatants_by_id[hero.combatant_id]
        actor.visible_target_ids = [] if hero.combatant_id == "hidden" else ["boss"]
    skill = next(s for s in source.snapshot.skills if s.skill_code == key)
    start_skill_cast(context=context, caster=source,
        selection=SkillActionSelection(skill, classify_skill(skill), "primary"))
    return context


@pytest.mark.parametrize("key,expected", [("stone_sweep", {"primary", "other"}),
                                          ("fault_slam", {"primary", "other", "rear"})])
def test_visible_non_targets_in_area_observe_without_moving_or_teleporting(key, expected):
    context = context_for(key)
    context.current_tick = 1
    before = {cid: (a.position_x_cm, a.position_z_cm) for cid, a in context.combatants_by_id.items()}
    for cid in ("primary", "other", "rear", "outside", "hidden"):
        choose_active_defense(context=context, actor=context.combatants_by_id[cid])
    observed = {cid for cid in ("primary", "other", "rear", "outside", "hidden")
                if context.combatants_by_id[cid].incoming_attack_observed}
    assert observed == expected
    assert all((a.position_x_cm, a.position_z_cm) == before[cid] for cid, a in context.combatants_by_id.items())
    assert context.combatants_by_id["other"].incoming_attack_observed == {"boss:0": 1}
    context.current_tick = 2
    choose_active_defense(context=context, actor=context.combatants_by_id["other"])
    assert context.combatants_by_id["other"].incoming_attack_observed["boss:0"] == 1


def test_unrelated_profile_does_not_get_area_awareness():
    context = context_for("fault_slam")
    context.combat_profile = None
    context.current_tick = 1
    other = context.combatants_by_id["other"]
    choose_active_defense(context=context, actor=other)
    assert other.incoming_attack_observed == {}
