from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path


SERVER_ROOT = Path(__file__).resolve().parents[1]
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))

from scripts.update_arena_checksum import update_checksum
from scripts.validate_arena import validate_arena


def test_validate_arena_script_passes_for_skirmish_v2() -> None:
    result = validate_arena("arena_skirmish_v2")
    assert result["arena_id"] == "arena_skirmish_v2"
    assert result["obstacles"] >= 5
    assert result["search_waypoints"] >= 3
    assert result["warnings"] == []


def test_skirmish_v2_contains_baseline_lane_and_cover_markers() -> None:
    arena_path = SERVER_ROOT / "data" / "combat_v2" / "arenas" / "arena_skirmish_v2.json"
    arena = json.loads(arena_path.read_text(encoding="utf-8"))

    obstacle_ids = {obstacle["id"] for obstacle in arena["obstacles"]}
    assert "north_broken_wall" in obstacle_ids
    assert "south_broken_wall" in obstacle_ids

    vision_blocking_count = sum(
        1 for obstacle in arena["obstacles"] if "vision_blocking" in obstacle.get("tags", [])
    )
    blocking_count = sum(
        1 for obstacle in arena["obstacles"] if "blocking" in obstacle.get("tags", [])
    )
    assert vision_blocking_count >= 4
    assert blocking_count >= 4
    assert len(arena.get("search_waypoints", [])) >= 3
    assert arena["bounds"] == {"min_x": -2400, "max_x": 2400, "min_z": -1800, "max_z": 1800}

    cover_ids = {cover["id"] for cover in arena["cover_zones"]}
    assert "left_cover_stone_cover" in cover_ids
    assert "right_cover_stone_cover" in cover_ids
    assert len(cover_ids) >= 2

    barrier_ids = {barrier["id"] for barrier in arena["jumpable_barriers"]}
    assert "middle_gap_barrier" in barrier_ids


def test_arena_skirmish_v2_runtime_roots_are_identity() -> None:
    scene_path = SERVER_ROOT.parent / "client" / "scenes" / "combat" / "arenas" / "Arena_Skirmish_V2.tscn"
    scene_text = scene_path.read_text(encoding="utf-8")

    for node_name in ["RuntimeRoots", "CombatantRoot", "ProjectileRoot", "AoeRoot", "DebugRoot"]:
        header = f'[node name="{node_name}"'
        start = scene_text.index(header)
        next_node = scene_text.find("\n[node ", start + 1)
        block = scene_text[start:] if next_node == -1 else scene_text[start:next_node]
        assert "transform =" not in block


def test_update_arena_checksum_script_repairs_exported_copy(tmp_path: Path) -> None:
    source = SERVER_ROOT / "data" / "combat_v2" / "arenas" / "arena_skirmish_v2.json"
    exported = tmp_path / "arena_skirmish_v2_exported.json"
    shutil.copyfile(source, exported)
    raw = json.loads(exported.read_text(encoding="utf-8"))
    raw["checksum"] = "sha256:0000000000000000000000000000000000000000000000000000000000000000"
    exported.write_text(json.dumps(raw, indent=2), encoding="utf-8")

    updated = update_checksum(str(exported))
    assert updated["arena_id"] == "arena_skirmish_v2"
    assert updated["checksum"].startswith("sha256:")

    validated = validate_arena(str(exported))
    assert validated["checksum"] == updated["checksum"]
