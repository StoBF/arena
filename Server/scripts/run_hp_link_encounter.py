"""Generate a local combined recording from one unheld ordinary Combat V2 run."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys


def encounter_initial_state():
    from scripts.run_hp_link_fixture import fixture_initial_state
    initial = fixture_initial_state(attack=20)
    positions = {"a0": (-2100, -1200), "b0": (-1950, -1400),
                 "c0": (-1800, -1200), "e0": (-1200, -1200)}
    participants = []
    for actor in initial.participants:
        enemy = actor.combatant_id == "e0"
        x, z = positions[actor.combatant_id]
        participants.append(actor.model_copy(update={
            "max_hp": 10000 if enemy else 2000, "health_base": 10000 if enemy else 2000,
            "starting_hp": 10000 if enemy else 1500 if actor.combatant_id in ("a0", "c0") else 2000,
            "stamina_base": 200, "starting_stamina": 200,
            "spawn_x_cm": x, "spawn_z_cm": z,
            "attack_power": 20, "move_speed_cm_per_tick": 75,
            "accuracy": 100, "recovery_speed": 20,
        }))
    configured = initial.model_copy(update={
        "battle_uuid": "00000000-0000-4000-8000-00000000a115",
        "sim_version": "hp-link-authentic-encounter-a1-5",
        "seed_fingerprint": "hp-link-authentic-encounter-a1-5-seed-1",
        "snapshot_checksum": "hp-link-authentic-encounter-a1-5-input-v1",
        "participants": participants,
    })
    return type(initial).model_validate(configured.model_dump(mode="python"))


def encounter_fixture(*, diagnostics=True):
    from app.services.combat_v2.hp_link_runtime import (
        CreateSource, CreateRedirect, HpLinkCommand, HpLinkFixture, HpSourceSpec, HpRedirectSpec,
    )
    source = HpSourceSpec("source:a", "a0", 1001, 20, 0, 10, 80, 10)
    link = HpRedirectSpec("link:abc", "source:a", "b0", "c0", 600000, 5, 0, 70, 1000, 1000, True)
    return HpLinkFixture((HpLinkCommand("create:source:a", 0, 0, CreateSource(source)),
                          HpLinkCommand("create:link:abc", 0, 1, CreateRedirect(link))),
                         diagnostics_enabled=diagnostics)


def build_encounter(*, capture_enabled=True, diagnostics=True, trace=True, initial=None, max_ticks=81):
    from app.services.combat_v2.hp_link_encounter_capture import EncounterCaptureKernel
    from app.services.combat_v2.hp_link_events import HpLinkEventCollector
    kernel = EncounterCaptureKernel(max_ticks=max_ticks, capture_enabled=capture_enabled)
    collector = HpLinkEventCollector()
    result = kernel.run_battle(initial or encounter_initial_state(), enable_decision_trace=trace,
                              hp_link_fixture=encounter_fixture(diagnostics=diagnostics),
                              hp_link_event_capture=collector)
    packet = kernel.capture.project() if capture_enabled else None
    return result, kernel, packet


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    output = args.output.resolve()
    if output.exists():
        parser.error("--output must be unused")
    os.environ.update(APP_ENV="testing", DATABASE_URL="sqlite+aiosqlite:///:memory:",
                      JWT_SECRET_KEY="hp-link-encounter-local-synthetic-secret", REDIS_URL="",
                      RUN_ALEMBIC_ON_STARTUP="false", COMBAT_V2_TRACE_EXPORT_ENABLED="false",
                      COMBAT_V2_REPLAY_DEBUG_EXPORT="false")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    result, kernel, packet = build_encounter()
    output.mkdir(parents=True, exist_ok=False)
    (output / "authoritative_encounter.json").write_text(
        json.dumps(packet, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False), encoding="utf-8")
    counts = {}
    for event in result.events:
        counts[event.event_type.value] = counts.get(event.event_type.value, 0) + 1
    print(json.dumps({"battle_uuid": result.battle_uuid, "ticks": result.total_ticks,
                      "events": counts, "actions": len(packet["actions"]),
                      "hp_link_transitions": len(packet["hp_link_events"]), "output": str(output)}))


if __name__ == "__main__":
    main()
