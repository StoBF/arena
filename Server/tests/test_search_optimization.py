from types import SimpleNamespace
import math
import pytest
from app.services.combat_v2.arena.arena_loader import load_arena_definition
from app.services.combat_v2.arena.arena_runtime import ArenaRuntime
from app.services.combat_v2.arena.obstacle_runtime import point_blocked_by_obstacle
from app.services.combat_v2.search_runtime import _search_movement_profile


def prior_distance(arena, point):
    nearest=None
    for obstacle in arena.arena_definition.obstacles:
        if "blocking" not in set(obstacle.tags):continue
        if point_blocked_by_obstacle(arena.arena_definition,point) is not None:return 0.0
        min_x,max_x,min_z,max_z=obstacle.bounding_box();x,z=point["x"],point["z"]
        dx=max(min_x-x,0,x-max_x);dz=max(min_z-z,0,z-max_z);distance=math.sqrt(float(dx*dx+dz*dz))
        nearest=distance if nearest is None else min(nearest,distance)
    return float("inf") if nearest is None else float(nearest)


@pytest.mark.parametrize("name",["arena_skirmish_v2","signal_ring_v1","relay_station_v1","vault_warden_lair_v1"])
def test_nearest_blocker_old_equivalence_and_one_membership_check(name, monkeypatch):
    import app.services.combat_v2.arena.arena_runtime as module
    arena=ArenaRuntime(load_arena_definition(name));calls=[];real=module.point_blocked_by_obstacle
    def checked(*args):calls.append(1);return real(*args)
    monkeypatch.setattr(module,"point_blocked_by_obstacle",checked)
    for x in range(-1200,1201,200):
        for z in range(-1200,1201,200):
            point={"x":x,"z":z};calls.clear()
            assert arena.distance_to_nearest_blocker(point)==prior_distance(arena,point)
            assert len(calls)<=1


def test_search_profile_new_maps_use_authoritative_radius_legacy_unmodified():
    actor=SimpleNamespace(snapshot=SimpleNamespace(tag_codes=["scout"],occupancy_radius_cm=60))
    new=ArenaRuntime(load_arena_definition("signal_ring_v1"));old=ArenaRuntime(load_arena_definition("arena_skirmish_v2"))
    assert _search_movement_profile(new,actor)=={"tags":["scout"],"occupancy_radius_cm":60}
    assert _search_movement_profile(old,actor)=={"tags":["scout"]}
    # At x=950 the point is legal by center, but the 60cm disc protrudes.
    point={"x":850,"z":0}
    assert new.is_passable(point,{"tags":["scout"]}).passable
    assert not new.is_passable(point,_search_movement_profile(new,actor)).passable
