"""Generate isolated Godot fixtures from live, validated HP-link executions."""
from __future__ import annotations

import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
import sys


CASE_LABELS = {
    "standard_20_60_5": "20 HP / 60% redirect / 5 upkeep",
    "full_donor": "Full donor: recipient still receives HP",
    "recipient_missing_3": "Recipient missing 3 HP: 9 HP overheal",
    "full_recipient": "Full recipient: raw output is overheal",
    "insufficient_upkeep": "Insufficient upkeep: terminal cancellation",
    "exact_upkeep": "Exactly sufficient upkeep, then unpaid maintenance",
    "zero_fraction": "Zero fraction: linked donor-only allocation",
    "zero_cost": "Zero upkeep: linked pulse with no debit",
    "simultaneous_mutual": "Independent mutual sources: A and C",
    "successive_links": "Cancel then create successor on the same tick",
    "controller_missing": "Controller disappears before a pulse",
    "recipient_missing": "Recipient disappears before a pulse",
    "source_missing": "Source owner disappears before a pulse",
    "link_expiry": "Redirect expires before the source",
    "team_changed": "Controller changes team: terminal redirect",
}


def build_case(case_id: str, *, diagnostics: bool = True):
    """Return actual context and observations, without projecting raw packets."""
    from scripts.run_hp_link_fixture import fixture_initial_state, held_context
    from app.services.combat_v2.hp_link_events import HpLinkEventCollector
    from app.services.combat_v2.hp_link_presentation import HpLinkPresentationCapture
    from app.services.combat_v2.hp_link_runtime import (
        CancelRedirect, CreateRedirect, CreateSource, HpLinkCommand, HpLinkFixture,
        HpRedirectSpec, HpSourceSpec, install_fixture, process_hp_links,
    )

    if case_id not in CASE_LABELS:
        raise ValueError("Unknown presentation fixture case")
    options = ({"hp_a": 100} if case_id == "full_donor" else
               {"hp_c": 97} if case_id == "recipient_missing_3" else
               {"hp_c": 100} if case_id == "full_recipient" else
               {"stamina_b": 4} if case_id == "insufficient_upkeep" else
               {"stamina_b": 5} if case_id == "exact_upkeep" else {})
    initial = fixture_initial_state(**options)
    # The inert enemy remains in the real encounter, outside presentation roles.
    if case_id == "successive_links":
        initial = initial.model_copy(update={"participants": [
            actor.model_copy(update={"starting_hp": 60}) if actor.combatant_id == "b0" else actor
            for actor in initial.participants]})
    context = held_context(initial)
    source = HpSourceSpec("source:a", "a0", 1001, 20, 10, 20, 80, 20)
    link = HpRedirectSpec("link:abc", source.source_id, "b0", "c0",
                          0 if case_id == "zero_fraction" else 600000,
                          0 if case_id == "zero_cost" else 5,
                          10, 50 if case_id == "link_expiry" else 80, 1000, 1000, True)
    commands = [HpLinkCommand("create:source:a", 10, 0, CreateSource(source)),
                HpLinkCommand("create:link:abc", 10, 1, CreateRedirect(link))]
    if case_id == "simultaneous_mutual":
        other_source = replace(source, source_id="source:c", owner_id="c0", origin_skill_id=1003)
        other_link = replace(link, link_id="link:cba", source_id="source:c", recipient_id="a0")
        commands.extend([HpLinkCommand("create:source:c", 10, 2, CreateSource(other_source)),
                         HpLinkCommand("create:link:cba", 10, 3, CreateRedirect(other_link))])
    if case_id == "successive_links":
        successor = replace(link, link_id="link:acb", controller_id="c0", recipient_id="b0", activation_tick=40)
        commands.extend([HpLinkCommand("cancel:link:abc", 40, 0, CancelRedirect("link:abc")),
                         HpLinkCommand("create:link:acb", 40, 1, CreateRedirect(successor))])
    install_fixture(context, HpLinkFixture(tuple(commands), diagnostics_enabled=diagnostics))
    collector = HpLinkEventCollector()
    collector.attach(context)
    presentation = HpLinkPresentationCapture(context)
    for tick in range(81):
        context.current_tick = tick
        if tick == 40:
            missing = {"controller_missing": "b0", "recipient_missing": "c0", "source_missing": "a0"}.get(case_id)
            if missing is not None:
                del context.combatants_by_id[missing]
            elif case_id == "team_changed":
                actor = context.combatants_by_id["b0"]
                actor.snapshot = actor.snapshot.model_copy(update={"team_id": "b"})
        # Existing authoritative boundary; no helper calculates healing/payment.
        # Other battle phases are outside this explicitly isolated fixture.
        process_hp_links(context)
        presentation.observe_boundary(context)
    return context, presentation


def presentation_cases() -> dict:
    from app.services.combat_v2.hp_link_presentation import HP_LINK_PRESENTATION_BUNDLE_VERSION
    from app.services.combat_v2.hp_link_runtime import HP_LINK_FIXTURE_MARKER

    cases = []
    for case_id, label in CASE_LABELS.items():
        context, presentation = build_case(case_id)
        cases.append(presentation.project(context, case_id=case_id, label=label))
    return {"bundle_version": HP_LINK_PRESENTATION_BUNDLE_VERSION,
            "fixture_experiment": HP_LINK_FIXTURE_MARKER, "cases": cases}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True,
                        help="Explicit unused directory for isolated presentation fixtures")
    args = parser.parse_args(argv)
    output = args.output.resolve()
    if output.exists():
        parser.error("--output must be unused")
    os.environ.update(APP_ENV="testing", DATABASE_URL="sqlite+aiosqlite:///:memory:",
                      JWT_SECRET_KEY="hp-link-presentation-local-synthetic-secret", REDIS_URL="",
                      RUN_ALEMBIC_ON_STARTUP="false", COMBAT_V2_TRACE_EXPORT_ENABLED="false",
                      COMBAT_V2_REPLAY_DEBUG_EXPORT="false")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    bundle = presentation_cases()
    output.mkdir(parents=True, exist_ok=False)
    (output / "presentation_cases.json").write_text(
        json.dumps(bundle, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False), encoding="utf-8")
    print(json.dumps({"cases": len(bundle["cases"]), "complete_history": True,
                      "start_tick": 0, "end_tick": 80, "output": str(output)}))


if __name__ == "__main__":
    main()
