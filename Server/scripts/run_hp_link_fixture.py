"""Local A1.1 diagnostics only; never creates a public replay or durable battle.

Run with an explicit unused --output directory. The six accounting examples
execute the real kernel tick with actors held in a declared reaction window;
the bounded fights use the ordinary unmodified decision/attack loop.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys


def fixture_initial_state(*, hp_a=40, hp_c=40, stamina_b=50, defense=0, attack=12):
    from app.schemas.combat_v2_replay import InitialBattleState
    from app.services.combat_v2.runtime_models import CombatantSnapshot, CompiledEffect, CompiledSkill

    actors = []
    for index, (cid, team, x, z) in enumerate([
        ("a0", "a", -2000, -1200), ("b0", "a", -1850, -1200),
        ("c0", "a", -1700, -1200), ("e0", "b", 1800, 1000),
    ]):
        origin = CompiledSkill(
            skill_instance_id=1001 + index, catalog_skill_id=2001 + index,
            skill_code=f"fixture_origin_{cid}", name=f"Fixture source {cid}",
            family="support", source_type="hp_link_fixture", target_type="SELF",
            target_team="ALLY", cast_type="INSTANT", base_power=0,
            effects=[CompiledEffect(effect_row_id=3001 + index,
                effect_type="hp_link_fixture_origin", effect_target="health", magnitude=0)],
        )
        actors.append(CombatantSnapshot(
            combatant_id=cid, hero_id=index + 1, user_id=index + 101, team_id=team,
            slot_index=index if team == "a" else 0, display_name=f"Fixture {cid}",
            primary_role="STRIKER", health_base=100, stamina_base=50,
            defense_base=defense, vision_base=20, speed_base=10, agility_base=10,
            luck_base=0, willpower_base=5, max_hp=100,
            starting_hp=hp_a if cid == "a0" else hp_c if cid == "c0" else 100,
            starting_stamina=stamina_b if cid == "b0" else 50,
            accuracy=80, evasion=0, critical_chance_pct=0, critical_resistance_pct=0,
            armor_efficiency=0.9 if defense else 0, trauma_resistance_pct=0,
            recovery_speed=999, attack_power=attack, move_speed_cm_per_tick=100,
            basic_attack_range_cm=100, basic_attack_interval_ticks=6,
            preferred_range_cm=100, occupancy_radius_cm=40,
            spawn_x_cm=x, spawn_z_cm=z, spawn_facing_deg=0 if team == "a" else 180,
            order_stance="attack", order_primary_action="basic_attack", skills=[origin],
        ))
    return InitialBattleState(
        battle_uuid="00000000-0000-4000-8000-00000000a111", room_id=1,
        mode="one_v_one", arena_id="arena_skirmish_v2", tick_rate=10,
        sim_version="hp-link-fixture-a1-1", snapshot_checksum="hp-link-fixed-snapshot-v1",
        seed_fingerprint="hp-link-fixed-seed-v1", team_a_user_ids=[101, 102, 103],
        team_b_user_ids=[104], team_directives={"a": {}, "b": {}}, participants=actors,
    )


def fixture_commands(*, budget=20, fraction=600000, upkeep=5, with_link=True,
                     expiry=5, interval=1, diagnostics=True):
    from app.services.combat_v2.hp_link_runtime import (
        CreateRedirect, CreateSource, HpLinkCommand, HpLinkFixture, HpRedirectSpec, HpSourceSpec,
    )
    source = HpSourceSpec("source:a", "a0", 1001, budget, 0, 1, expiry, interval)
    commands = [HpLinkCommand("create:source:a", 0, 0, CreateSource(source))]
    if with_link:
        link = HpRedirectSpec("link:abc", "source:a", "b0", "c0", fraction, upkeep,
                              0, expiry, 1000, 1000, True)
        commands.append(HpLinkCommand("create:link:abc", 0, 1, CreateRedirect(link)))
    return HpLinkFixture(tuple(commands), diagnostics_enabled=diagnostics)


def held_context(initial=None):
    """Declare an existing reaction/regen window, without replacing kernel phases."""
    from app.services.combat_v2.simulation_context import SimulationContext
    context = SimulationContext.from_initial_state(initial or fixture_initial_state())
    for actor in context.combatants_by_id.values():
        actor.hit_stagger_until_tick = 100
        actor.stamina_regen_blocked_until_tick = 100
    return context


def resource_view(context):
    return {cid: {"hp": actor.hp, "stamina": actor.stamina}
            for cid, actor in sorted(context.combatants_by_id.items())}


def accounting_examples():
    from app.services.combat_v2.hp_link_runtime import install_fixture
    from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel

    cases = [
        ("split_20", {}, {}), ("full_donor", {"hp_a": 100}, {}),
        ("recipient_missing_3", {"hp_c": 97}, {}),
        ("cannot_pay", {"stamina_b": 4}, {}),
        ("odd_budget", {}, {"budget": 7, "fraction": 500000}),
        ("source_only", {}, {"with_link": False}),
    ]
    output = []
    for name, actor_options, source_options in cases:
        context = held_context(fixture_initial_state(**actor_options))
        install_fixture(context, fixture_commands(**source_options))
        before = resource_view(context)
        kernel = CombatV2SimulationKernel(max_ticks=2)
        for tick in range(2):
            context.current_tick = tick
            kernel._process_tick(context)
        records = [record.to_dict() for record in context.hp_link_state.diagnostics]
        pulse = next(record for record in records if record["kind"] == "pulse")
        after = resource_view(context)
        reconciled = (
            after["a0"]["hp"] - before["a0"]["hp"] == pulse["donor_restored"]
            and after["c0"]["hp"] - before["c0"]["hp"] == pulse["recipient_restored"]
            and before["b0"]["stamina"] - after["b0"]["stamina"] == pulse["paid_stamina"]
            and after["b0"]["hp"] == before["b0"]["hp"]
            and pulse["source_raw"] == sum(pulse[key] for key in (
                "donor_restored", "donor_overheal", "recipient_restored", "recipient_overheal"))
        )
        if not reconciled:
            raise AssertionError(f"Ledger/runtime divergence in {name}")
        output.append({"case": name, "before": before, "after": after,
                       "pulse": pulse, "diagnostics": records, "reconciled": reconciled})
    return output


def bounded_fights():
    from app.services.combat_v2.hp_link_runtime import CreateSource, HpLinkCommand, HpLinkFixture, HpSourceSpec
    from app.services.combat_v2.simulation_kernel import run_battle

    rows = []
    tick_cap = 32
    for name, defense, budget in [("healing_heavy", 0, 40),
                                  ("high_defense", 500, 7),
                                  ("healing_high_defense", 500, 40)]:
        initial = fixture_initial_state(defense=defense)
        # Begin within immediate melee contact on the same open arena side.
        # This exercises ordinary decisions without a long search/path workload.
        initial = initial.model_copy(update={"participants": [
            actor.model_copy(update={"spawn_x_cm": -2000, "spawn_z_cm": -1100})
            if actor.combatant_id == "e0" else actor for actor in initial.participants]})
        base = fixture_commands(budget=budget, upkeep=0, expiry=tick_cap)
        enemy = HpSourceSpec("source:enemy", "e0", 1004, budget, 0, 1, tick_cap, 1)
        fixture = HpLinkFixture(base.commands + (HpLinkCommand(
            "create:source:enemy", 0, 2, CreateSource(enemy)),))
        result = run_battle(initial, max_ticks=tick_cap, hp_link_fixture=fixture)
        rows.append({"case": name, "tick_cap": tick_cap, "total_ticks": result.total_ticks,
            "end_reason": result.end_reason, "winner_team": result.winner_team,
            "fixture_experiment": result.fixture_experiment,
            "final_combatant_states": result.final_combatant_states,
            "hp_link_diagnostics": result.hp_link_diagnostics,
            "hp_link_state": result.hp_link_state})
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True,
                        help="Explicit unused directory for diagnostic JSON; never a public replay")
    args = parser.parse_args(argv)
    output = args.output.resolve()
    if output.exists():
        parser.error("--output must be an unused directory; evidence is never overwritten")
    # Do not import config from a personal .env or enable ordinary trace writers.
    os.environ["APP_ENV"] = "testing"
    os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"
    os.environ["JWT_SECRET_KEY"] = "hp-link-local-fixture-not-a-deployed-secret"
    os.environ["REDIS_URL"] = ""
    os.environ["RUN_ALEMBIC_ON_STARTUP"] = "false"
    os.environ["COMBAT_V2_TRACE_EXPORT_ENABLED"] = "false"
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app.services.combat_v2.hp_link_runtime import HP_LINK_FIXTURE_MARKER
    payload = {"fixture_experiment": HP_LINK_FIXTURE_MARKER,
        "format": "hp_link_diagnostics_v1", "public_replay": False,
        "boundary": "after legacy periodic deaths; before projectiles, hazards and actor stamina regeneration",
        "rounding": "floor per pulse in ppm; fractional residue favors donor; no carry",
        "limits": "Subsystem evidence only; no kernel resume, client seek or balance certification",
        "examples": accounting_examples(), "bounded_fights": bounded_fights()}
    output.mkdir(parents=True, exist_ok=False)
    path = output / "hp-link-diagnostics.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    print(f"Wrote diagnostic evidence: {path}; examples={len(payload['examples'])}; fights={len(payload['bounded_fights'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
