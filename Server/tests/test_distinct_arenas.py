import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services.combat_v2.arena.arena_loader import load_arena_definition, validate_arena_identity, ArenaDefinitionLoadError
from app.services.combat_v2.arena.arena_runtime import ArenaRuntime
from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder

IDS = ("signal_ring_v1", "relay_station_v1", "vault_warden_lair_v1")
ROOT = Path(__file__).resolve().parents[2]

@pytest.mark.parametrize("arena_id", IDS)
def test_arena_copy_checksum_spawns_and_centimeters(arena_id):
    a = load_arena_definition(arena_id)
    server = json.loads((ROOT / "Server/data/combat_v2/arenas" / f"{arena_id}.json").read_text(encoding="utf8"))
    client = json.loads((ROOT / "client/generated/arenas" / f"{arena_id}.json").read_text(encoding="utf8"))
    assert server == client
    assert a.units == "cm" and a.arena_version == 1
    assert not a.hazard_zones
    assert len(a.jumpable_barriers) == (2 if arena_id == "signal_ring_v1" else 0)
    assert all("blocking" in ob.tags for ob in a.obstacles)
    for side, facing in (("a", 0), ("b", 180)):
        zone = next(z for z in a.spawn_zones if z.team.lower() == side)
        assert zone.facing_deg == facing
        count = 1 if arena_id == "signal_ring_v1" or (arena_id == "vault_warden_lair_v1" and side == "b") else 5
        positions = [ArenaRuntime(a).get_spawn_position(side, i, count) for i in range(count)]
        assert len({(p.position_cm["x"], p.position_cm["z"]) for p in positions}) == count
        assert all(ArenaRuntime(a).is_passable(p.position_cm).passable for p in positions)
    with pytest.raises(ArenaDefinitionLoadError):
        validate_arena_identity(arena_id=arena_id, arena_version=2, arena_checksum=a.checksum)

@pytest.mark.parametrize("arena_id", IDS[:2])
def test_pvp_obstacles_are_rotationally_mirrored(arena_id):
    arena = load_arena_definition(arena_id)
    footprints = {(o.min_x, o.max_x, o.min_z, o.max_z) for o in arena.obstacles}
    assert all((-x1, -x0, -z1, -z0) in footprints for x0, x1, z0, z1 in footprints)

@pytest.mark.parametrize("mode,expected", [("one_v_one", IDS[0]), ("five_v_five", IDS[1])])
def test_room_mode_picks_before_roster_resolution(mode, expected):
    class StopHere(Exception): pass
    class Probe(CombatSnapshotBuilder):
        async def _load_room(self, room_id):
            return SimpleNamespace(mode=mode)
        def _validate_room(self, room):
            raise StopHere()
    builder = Probe(None)
    with pytest.raises(StopHere):
        asyncio.run(builder.build_room_battle_snapshot(1))
    assert builder.arena_id == expected
    assert builder.arena_checksum == load_arena_definition(expected).checksum

@pytest.mark.parametrize("mode", ["one_v_one", "five_v_five"])
def test_explicit_legacy_arena_remains_available(mode):
    class StopHere(Exception): pass
    class Probe(CombatSnapshotBuilder):
        async def _load_room(self, room_id): return SimpleNamespace(mode=mode)
        def _validate_room(self, room): raise StopHere()
    builder = Probe(None, arena_id="arena_skirmish_v2")
    with pytest.raises(StopHere):
        asyncio.run(builder.build_room_battle_snapshot(1))
    assert builder.arena_id == "arena_skirmish_v2"
