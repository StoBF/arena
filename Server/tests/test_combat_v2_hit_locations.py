"""Hit locations are contact metadata, not a second combat/movement authority."""
import copy
from types import SimpleNamespace as NS
import pytest
from app.services.combat_v2 import hit_location_config as C
from app.services.combat_v2.hit_location_runtime import select_hit_location, equipment_coverage, apply_localized_effect
from app.services.combat_v2.damage_resolution import resolve_direct_damage, emit_damage_resolution_event
from app.services.combat_v2.impact_runtime import apply_hit_reaction
from app.services.combat_v2.effect_runtime import expire_due_effects, current_move_speed_cm_per_tick, can_move
from app.services.combat_v2.runtime_models import ZoneArmorCoverage, CombatantSnapshot
from tests.test_combat_v2_impact import impact_context


def location(c,a,b,zone,variant="cross"):
    for seq in range(1000):
        a.attack_start_seq=seq
        result=select_hit_location(context=c,source=a,target=b,variant=variant)
        if result["hit_zone"]==zone:return result
    raise AssertionError(zone)


def damage(c,a,b,variant="cross"):
    return resolve_direct_damage(context=c,source=a,target=b,raw_power=100,attack_type="basic",hit_location_variant=variant)


@pytest.fixture
def hit(monkeypatch):
    monkeypatch.setattr("app.services.combat_v2.damage_resolution._deterministic_roll",lambda **kw: 0.0 if kw["roll_kind"]=="hit" else 1.0)


@pytest.mark.parametrize("zone",C.ZONES)
def test_success_selects_one_canonical_zone_and_damage_once(hit,zone):
    c,a,b=impact_context();p=location(c,a,b,zone)
    plain=resolve_direct_damage(context=c,source=a,target=b,raw_power=100,attack_type="basic")
    r=damage(c,a,b)
    assert r.payload()["hit_zone"]==zone and r.final_damage==round(plain.final_damage*C.MODIFIERS[zone][0])
    assert r.payload()["zone_armor_mitigated_damage"]==0


@pytest.mark.parametrize("outcome",["miss","dodge"])
def test_avoided_attack_never_selects_location(monkeypatch,outcome):
    c,a,b=impact_context()
    def forbidden(**kw):raise AssertionError("No contact")
    monkeypatch.setattr("app.services.combat_v2.hit_location_runtime.select_hit_location",forbidden)
    from app.services.combat_v2.stat_formulas import compute_hit_chance
    chance=compute_hit_chance(a.snapshot,b.snapshot)
    monkeypatch.setattr("app.services.combat_v2.damage_resolution._deterministic_roll",lambda **kw: 1.0 if outcome=="miss" else chance+.00001)
    r=damage(c,a,b)
    assert r.outcome==outcome and "hit_zone" not in r.payload()


def test_parry_precedes_location_selection(monkeypatch):
    from tests.test_combat_v2_parry import setup
    from app.services.combat_v2.parry_runtime import start_parry
    c,a,b,k=setup(monkeypatch)
    assert start_parry(context=c,actor=b,source=a)
    def forbidden(**kw):raise AssertionError("Parry reached hit location")
    monkeypatch.setattr("app.services.combat_v2.hit_location_runtime.select_hit_location",forbidden)
    c.current_tick=a.attack_active_tick;k._advance_basic_attack(context=c,attacker=a)
    assert any(e.event_type.value=="PARRY" for e in c.events)
    assert not any("hit_zone" in e.payload for e in c.events)


@pytest.mark.parametrize("variant",list(C.WEIGHTS))
def test_selection_is_pure_seeded_variant_weighted(variant):
    c,a,b=impact_context();before=copy.deepcopy((a,b));zones=set()
    for seed in range(100):
        c.seed_fingerprint=str(seed)
        p=select_hit_location(context=c,source=a,target=b,variant=variant)
        assert p==select_hit_location(context=c,source=a,target=b,variant=variant)
        assert tuple(p["hit_zone_weights"].values())==C.WEIGHTS[variant]
        zones.add(p["hit_zone"])
    assert zones==set(C.ZONES) and (a,b)==before


@pytest.mark.parametrize("zone",C.ZONES)
def test_zone_impact_once_and_forced_move_authority(zone):
    c,a,b=impact_context(14);p=location(c,a,b,zone)
    result=apply_hit_reaction(context=c,source=a,target=b,attack_variant="cross",hit_location=p)
    assert result["impact_power"]==pytest.approx(14*.90*C.MODIFIERS[zone][1])
    moves=[e for e in c.events if e.event_type.value=="MOVE"]
    assert bool(moves)==bool(result["applied_knockback_cm"])
    if moves:
        assert moves[0].payload["movement_reason"]=="forced_knockback"
        assert moves[0].payload["to"]==result["to_position"]
    assert (b.position_x_cm,b.position_z_cm)==tuple(result["to_position"].values())


@pytest.mark.parametrize("zone",C.ZONES)
def test_knockdown_pressure_composes_once(zone,monkeypatch):
    c,a,b=impact_context(20);p=location(c,a,b,zone);rows=[]
    monkeypatch.setattr(type(c),"record_decision_trace",lambda self,**kw:rows.append(kw))
    reaction=apply_hit_reaction(context=c,source=a,target=b,attack_variant="heavy",hit_location=p)
    pressure=next(r["raw_payload"]["knockdown_pressure"] for r in rows if r["reason"]=="knockdown_resolution")
    assert pressure==pytest.approx(reaction["impact_ratio"]*C.MODIFIERS[zone][3])


@pytest.mark.parametrize("zone",C.ZONES)
def test_armor_only_covered_zone_and_strongest_not_stacked(hit,zone):
    c,a,b=impact_context();p=location(c,a,b,zone);baseline=damage(c,a,b).final_damage
    b.snapshot=b.snapshot.model_copy(update={"equipment_coverage":[ZoneArmorCoverage(source=s,slot="spacesuit",coverage_zones=["TORSO"],zone_armor_multiplier=m,zone_impact_resistance_multiplier=r) for s,m,r in [("weak",.9,1.1),("strong",.8,1.25)]]})
    r=damage(c,a,b);p=r.hit_location
    assert r.final_damage==(round(baseline*.8) if zone=="TORSO" else baseline)
    assert p["zone_armor_applied"]==(zone=="TORSO")
    assert p["zone_armor_mitigated_damage"]==baseline-r.final_damage
    result=apply_hit_reaction(context=c,source=a,target=b,attack_variant="cross",hit_location=p)
    assert result["impact_power"]==pytest.approx(9*C.MODIFIERS[zone][1]/(1.25 if zone=="TORSO" else 1))


@pytest.mark.parametrize("slot,expected",[("helmet",["HEAD"]),("visor",["HEAD"]),("spacesuit",["TORSO"]),("boots",["LEGS"]),("weapon",[])])
def test_item_metadata_uses_canonical_slot_only_when_opted_in(slot,expected):
    eq=NS(slot=slot,item=NS(id=7,name="Helmet leg arm armor",combat_metadata=None))
    assert equipment_coverage([eq])==[]
    eq.item.combat_metadata={"zone_armor_multiplier":.8}
    rows=equipment_coverage([eq]);assert (rows[0].coverage_zones if rows else [])==expected
    eq.item.combat_metadata={"coverage_zones":["ARMS"],"zone_armor_multiplier":.85}
    assert equipment_coverage([eq])[0].coverage_zones==["ARMS"]


@pytest.mark.parametrize("zone",C.ZONES)
@pytest.mark.parametrize("perfect",[False,True])
def test_guard_priority_damage_and_posture_composition(hit,zone,perfect):
    from app.services.combat_v2 import defense_config as D
    c,a,b=impact_context();c.current_tick=4;c.perception_runtime=None;b.guard_active=True;b.guard_started_tick=4 if perfect else 0;b.facing_deg=180;b.stamina=100
    a.last_basic_attack_variant="cross";location(c,a,b,zone)
    r=damage(c,a,b)
    from app.services.combat_v2.stat_formulas import compute_damage_after_defense
    expected_pre=compute_damage_after_defense(round(100*C.MODIFIERS[zone][0]),a.snapshot,b.snapshot)
    assert r.outcome==("perfect_block" if perfect else "block")
    assert r.final_damage==int(expected_pre*(D.PERFECT_DAMAGE_MULTIPLIER if perfect else D.GUARD_DAMAGE_MULTIPLIER))
    block=next(e.payload for e in c.events if e.event_type.value in {"BLOCK","PERFECT_BLOCK"})
    assert block["posture_damage"]==pytest.approx(min(100,D.POSTURE_PRESSURE["cross"]*3*C.MODIFIERS[zone][2]*(D.PERFECT_POSTURE_MULTIPLIER if perfect else 1)))
    apply_localized_effect(context=c,source=a,target=b,location=r.hit_location,outcome=r.outcome,damage=r.final_damage)
    assert not b.active_effects


@pytest.mark.parametrize("zone",["HEAD","ARMS","LEGS"])
def test_localized_effect_expires_without_refresh_stack_or_hard_control(zone):
    c,a,b=impact_context();p=location(c,a,b,zone);base=current_move_speed_cm_per_tick(b)
    apply_localized_effect(context=c,source=a,target=b,location=p,outcome="hit",damage=10)
    assert p["localized_effect_applied"] and len(b.active_effects)==1
    for tick in range(1,C.LOCALIZED_COOLDOWN_TICKS):
        c.current_tick=tick;expire_due_effects(c)
        q=location(c,a,b,zone);apply_localized_effect(context=c,source=a,target=b,location=q,outcome="hit",damage=10)
        assert q["localized_effect_rejected_reason"]=="cooldown"
        assert len(b.active_effects)==int(tick<C.LOCALIZED_DURATION_TICKS)
        assert b.control_state=="none" and can_move(b,tick)
        assert 0<current_move_speed_cm_per_tick(b)<=base
    assert current_move_speed_cm_per_tick(b)==base
    c.current_tick=C.LOCALIZED_COOLDOWN_TICKS;q=location(c,a,b,zone)
    apply_localized_effect(context=c,source=a,target=b,location=q,outcome="hit",damage=10)
    assert q["localized_effect_applied"] and len(b.active_effects)==1
    applied=next(e for e in c.events if e.event_type.value=="DEBUFF_APPLIED")
    assert applied.payload["hit_zone"]==zone and applied.payload["duration_ticks"]==C.LOCALIZED_DURATION_TICKS
    assert any(e.event_type.value=="DEBUFF_EXPIRED" for e in c.events)


@pytest.mark.parametrize("state",["dead","downed","resisted","torso","block","zero"])
def test_localized_rejections(state):
    c,a,b=impact_context();p=location(c,a,b,"TORSO" if state=="torso" else "LEGS")
    if state=="dead":b.hp=0
    if state=="downed":b.is_downed=True
    if state=="resisted":b.snapshot=b.snapshot.model_copy(update={"perk_bonus":{"localized_effect_resistance":1}})
    apply_localized_effect(context=c,source=a,target=b,location=p,outcome="block" if state=="block" else "hit",damage=0 if state=="zero" else 10)
    assert not b.active_effects and not p["localized_effect_applied"] and p["localized_effect_rejected_reason"]


def test_effect_does_not_amplify_triggering_hit_and_trace_is_final(hit,monkeypatch):
    c,a,b=impact_context(20);location(c,a,b,"HEAD");r=damage(c,a,b);b.hp=1000-r.final_damage;rows=[]
    monkeypatch.setattr(type(c),"record_decision_trace",lambda self,**kw:rows.append(kw))
    emit_damage_resolution_event(context=c,source=a,target=b,resolution=r,attack_type="basic",extra_payload={"attack_variant":"cross"})
    reaction=next(e for e in c.events if e.event_type.value=="HIT_REACTION")
    assert reaction.payload["impact_modifiers"]["stagger_multiplier"]==1
    contact_events=[e.event_type.value for e in c.events if e.event_type.value not in {"TRAUMA_CHANGED","INJURY_APPLIED","INJURY_WORSENED"}]
    assert contact_events[-1]=="DEBUFF_APPLIED"
    assert next(row for row in rows if row["reason"]=="hit_location_resolution")["raw_payload"]["localized_effect_applied"]
    assert b.last_hit_zone=="HEAD"


def test_chain_sequence_has_independent_hash_and_no_depth_bonus():
    c,a,b=impact_context();zones=[]
    for seq in range(50):
        a.attack_start_seq=seq;a.chain_depth=1
        first=select_hit_location(context=c,source=a,target=b,variant="jab")
        a.chain_depth=2
        assert first==select_hit_location(context=c,source=a,target=b,variant="jab")
        zones.append(first["hit_zone"])
    assert len(set(zones))==4


def test_perk_hooks_are_fractional_resistance_and_explicit_multipliers():
    c,a,b=impact_context();location(c,a,b,"HEAD")
    a.snapshot=a.snapshot.model_copy(update={"perk_bonus":{"head_damage_multiplier":1.1,"head_impact_multiplier":1.2},"passive_modifiers":{"head_damage_multiplier":1.1}})
    p=select_hit_location(context=c,source=a,target=b,variant="cross")
    assert p["zone_damage_multiplier"]==pytest.approx(1.1**3) and p["zone_impact_multiplier"]==pytest.approx(1.2**2)
    b.snapshot=b.snapshot.model_copy(update={"perk_bonus":{"arm_resistance":.1,"leg_resistance":.2}})
    assert location(c,a,b,"ARMS")["zone_damage_multiplier"]==pytest.approx(.95*.9)
    assert location(c,a,b,"LEGS")["zone_damage_multiplier"]==pytest.approx(.95*.8)


def test_legacy_snapshot_roundtrip_has_no_coverage():
    c,a,b=impact_context();data=a.snapshot.model_dump();data.pop("equipment_coverage")
    restored=CombatantSnapshot.model_validate(data)
    assert restored.equipment_coverage==[] and restored.equipment_bonus==a.snapshot.equipment_bonus


def test_item_metadata_migration_roundtrip():
    import importlib
    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    migration=importlib.import_module("migrations.versions.0036_item_combat_metadata")
    engine=sa.create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)"))
        conn.execute(sa.text("INSERT INTO items VALUES (1, 'legacy')"))
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
            assert conn.execute(sa.text("SELECT combat_metadata FROM items")).scalar() is None
            migration.downgrade()
        assert [x["name"] for x in sa.inspect(conn).get_columns("items")]==["id","name"]
        assert conn.execute(sa.text("SELECT name FROM items")).scalar()=="legacy"


def test_impact_only_armor_is_protected_without_damage_mitigation(hit):
    c,a,b=impact_context();location(c,a,b,"TORSO");baseline=damage(c,a,b)
    b.snapshot=b.snapshot.model_copy(update={"equipment_coverage":[ZoneArmorCoverage(
        source="padding",slot="spacesuit",coverage_zones=["TORSO"],zone_impact_resistance_multiplier=1.2)]})
    r=damage(c,a,b)
    assert r.final_damage==baseline.final_damage and r.hit_location["zone_armor_mitigated_damage"]==0
    assert r.hit_location["zone_armor_applied"] and r.hit_location["zone_protection"]=="protected"


@pytest.mark.asyncio
@pytest.mark.parametrize("covered",[False,True])
async def test_database_item_coverage_enters_snapshot_without_duplicate_flat_armor(async_session,covered):
    from tests.test_combat_v2_phase1 import _user,_hero_with_stats,_room
    from app.database.models.battle_room import BattleRoomMode
    from app.database.models.models import Item,Equipment
    from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder
    ua=await _user(async_session,"zonea");ub=await _user(async_session,"zoneb")
    a=await _hero_with_stats(async_session,owner_id=ua.id,name="Armor A")
    b=await _hero_with_stats(async_session,owner_id=ub.id,name="Armor B")
    item=Item(name="Display name does not define coverage",slot_type="spacesuit",bonus_defense=7,
              combat_metadata={"coverage_zones":["TORSO","ARMS"],"zone_armor_multiplier":.9,"zone_impact_resistance_multiplier":1.1} if covered else None)
    async_session.add(item);await async_session.flush()
    async_session.add(Equipment(hero_id=a.id,item_id=item.id,slot="spacesuit"))
    room=await _room(async_session,creator_id=ua.id,mode=BattleRoomMode.one_v_one,
        team_a_ids=[ua.id],team_b_ids=[ub.id],team_a_hero_ids=[a.id],team_b_hero_ids=[b.id])
    builder=CombatSnapshotBuilder(async_session)
    first=await builder.build_room_battle_snapshot(room.id)
    second=await builder.build_room_battle_snapshot(room.id)
    snapshot=first.participants[0]
    assert snapshot.equipment_bonus["defense"]==7
    assert first.snapshot_checksum==second.snapshot_checksum
    assert len(snapshot.equipment_coverage)==int(covered)
    if covered:
        row=snapshot.equipment_coverage[0]
        assert row.coverage_zones==["ARMS","TORSO"] and row.zone_armor_multiplier==.9
        assert row.source==f"item:{item.id}:slot:spacesuit"


@pytest.mark.parametrize("scenario",["existing_slow","guard_rounding","buff_expiry","already_immobile"])
def test_leg_soft_penalty_never_turns_existing_positive_mobility_into_root(scenario):
    import math
    from app.services.combat_v2.defense_config import GUARD_MOVE_MULTIPLIER
    from app.services.combat_v2.runtime_models import ActiveEffectRuntime
    c,a,b=impact_context()
    speed=math.ceil(1/GUARD_MOVE_MULTIPLIER) if scenario=="guard_rounding" else 20
    b.snapshot=b.snapshot.model_copy(update={"move_speed_cm_per_tick":speed})
    b.guard_active=scenario=="guard_rounding"
    def extra(identity,magnitude,expiry,category="debuff"):
        return ActiveEffectRuntime(effect_instance_id=identity,source_combatant_id="a0",target_combatant_id="b0",
            source_skill_instance_id=None,effect_type=category,effect_target="speed",effect_category=category,
            magnitude=magnitude,stack_count=1,applied_at_tick=0,expires_at_tick=expiry,stat_key="move_speed_cm_per_tick")
    if scenario!="guard_rounding":
        b.active_effects.append(extra("other-slow",-speed if scenario=="already_immobile" else 1-speed,100))
    if scenario=="buff_expiry":b.active_effects.append(extra("short-buff",10,2,"buff"))
    before=current_move_speed_cm_per_tick(b)
    p=location(c,a,b,"LEGS")
    apply_localized_effect(context=c,source=a,target=b,location=p,outcome="hit",damage=10)
    if scenario=="buff_expiry":c.current_tick=2;expire_due_effects(c)
    after=current_move_speed_cm_per_tick(b)
    assert after==0 if scenario=="already_immobile" else 0<after<=before
    assert b.control_state=="none"
