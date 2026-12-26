"""Build the cross-language Arena V2 checksum fixture set and Python evidence."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Any

SERVER_ROOT = Path(__file__).resolve().parents[1]
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))

from app.services.combat_v2.arena.arena_checksum import canonical_arena_json, compute_arena_checksum


def build_parity_fixtures(raw: dict[str, Any]) -> list[dict[str, Any]]:
    fixtures: list[dict[str, Any]] = [{"name": "default", "definition": copy.deepcopy(raw)}]

    presentation = copy.deepcopy(raw)
    presentation["client_metadata"]["visual_theme"] = "alternate"
    presentation["obstacles"][0]["metadata"]["visual_prefab"] = "alternate_prefab"
    fixtures.append({"name": "presentation_only", "definition": presentation})

    key_reordered = {key: copy.deepcopy(raw[key]) for key in reversed(list(raw.keys()))}
    fixtures.append({"name": "reordered_object_keys", "definition": key_reordered})

    object_reordered = copy.deepcopy(raw)
    object_reordered["obstacles"] = list(reversed(object_reordered["obstacles"]))
    object_reordered["search_waypoints"] = list(reversed(object_reordered["search_waypoints"]))
    fixtures.append({"name": "reordered_nonsemantic_objects", "definition": object_reordered})

    obstacle = copy.deepcopy(raw)
    obstacle["obstacles"][0]["min_x"] += 1
    fixtures.append({"name": "obstacle_moved", "definition": obstacle})

    blocking = copy.deepcopy(raw)
    blocking["obstacles"][0]["tags"].remove("projectile_blocking")
    fixtures.append({"name": "blocking_flag_changed", "definition": blocking})

    spawn = copy.deepcopy(raw)
    spawn["spawn_zones"][0]["facing_deg"] = 91
    fixtures.append({"name": "spawn_changed", "definition": spawn})

    hazard = copy.deepcopy(raw)
    hazard["hazard_zones"][0]["damage"] += 1
    fixtures.append({"name": "hazard_changed", "definition": hazard})
    return fixtures


def write_python_artifacts(arena_path: Path, output_dir: Path) -> dict[str, Any]:
    raw = json.loads(arena_path.read_text(encoding="utf-8"))
    fixtures = build_parity_fixtures(raw)
    output_dir.mkdir(parents=True, exist_ok=True)
    parity_input = {"fixtures": fixtures}
    python_results = {
        "algorithm": "sha256",
        "encoding": "UTF-8",
        "fixtures": [
            {
                "name": fixture["name"],
                "checksum": compute_arena_checksum(fixture["definition"]),
                "canonical_json": canonical_arena_json(fixture["definition"]),
            }
            for fixture in fixtures
        ],
    }
    (output_dir / "parity-input.json").write_text(json.dumps(parity_input, indent=2, ensure_ascii=False), encoding="utf-8")
    (output_dir / "python-checksums.json").write_text(json.dumps(python_results, indent=2, ensure_ascii=False), encoding="utf-8")
    (output_dir / "canonical-default-arena.json").write_text(python_results["fixtures"][0]["canonical_json"] + "\n", encoding="utf-8")
    return python_results


if __name__ == "__main__":
    default_arena = SERVER_ROOT / "data" / "combat_v2" / "arenas" / "arena_skirmish_v2.json"
    artifacts = SERVER_ROOT / "test-results" / "phase2-arena-contract"
    result = write_python_artifacts(default_arena, artifacts)
    print(f"[arena-contract] wrote {len(result['fixtures'])} Python fixtures to {artifacts}")
