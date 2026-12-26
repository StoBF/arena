"""Ordinary one-on-one fixtures through the production snapshot builder, no SQL or graphics."""
from pathlib import Path
import os,json,sys,platform,time,hashlib,secrets,math
from collections import Counter
from types import SimpleNamespace as NS
from uuid import NAMESPACE_URL,uuid5

D=Path(__file__).resolve().parent
SERVER=D.parents[1]/'Server'
sys.path.insert(0,str(SERVER))
os.environ.update(APP_ENV='testing',DATABASE_URL='postgresql+asyncpg://offline@127.0.0.1:1/disabled_test',
                  JWT_SECRET_KEY=secrets.token_hex(32))
from app.services.combat_v2 import dodge_learning as legacy
from app.services.combat_v2.dodge_policy import digest,validate_policy
from app.services.combat_v2.runtime_models import CombatantSnapshot
from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder, _traversal_capabilities
from app.services.combat_v2.hero_profile import preview_snapshot
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from app.services.combat_v2.observation import CombatObservation
from app.services.combat_v2.runtime_factory import CombatRuntimeFactory
from app.services.combat_v2.attack_variant_runtime import preview_basic_attack_variant
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.anatomy_policy import ZONES

def raw(v):
    return json.dumps(v,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(',',':')).encode('utf-8')

def get(file):
    return json.loads((D/file).read_bytes())

def keep(file,v):
    path=D/file
    path.parent.mkdir(parents=True,exist_ok=True)
    data=raw(v)
    if path.exists():assert data==path.read_bytes(),str(file)+' already recorded'
    else:
        with path.open('xb') as f:f.write(data)
    return hashlib.sha256(data).hexdigest()

def ordinary(hero,opponent,side,room):
    builder=CombatSnapshotBuilder(None,arena_id="signal_ring_v1")
    a,b=(CombatantSnapshot.model_validate(h) for h in ((hero,opponent) if side=='a' else (opponent,hero)))
    actors=[]
    for base,t in ((a,"a"),(b,"b")):
        pos=builder._assign_spawn("one_v_one", team_id=t,slot_index=0,team_size=1)
        actors.append(base.model_copy(update={"team_id":t,"combatant_id":f"{t}-0-hero-{base.hero_id}",
            "spawn_x_cm":pos.x_cm,"spawn_z_cm":pos.z_cm,"spawn_facing_deg":pos.facing_deg}))
    k=dict(mode="one_v_one",room_id=room,arena_id=builder.arena_id,arena_checksum=builder.arena_checksum,
        arena_version=builder.arena_version,tick_rate=10,sim_version=builder.sim_version,
        team_directives={"a":{},"b":{}},participants=actors,
        required_capabilities=_traversal_capabilities(builder.arena_id,"one_v_one"))
    checksum=builder._generate_snapshot_checksum(**k)
    seed=builder._generate_seed_fingerprint(room_id=room,snapshot_checksum=checksum,sim_version=builder.sim_version)
    uid=builder._generate_battle_uuid(room_id=room,snapshot_checksum=checksum,seed_fingerprint=seed)
    return InitialBattleState(**k,team_a_user_ids=[a.user_id],team_b_user_ids=[b.user_id],battle_uuid=uid,
                              snapshot_checksum=checksum,seed_fingerprint=seed,anatomy_version=2,zone_order=list(ZONES),
                              schema_version=2,replay_schema_version=2,event_schema_version=2,checkpoint_schema_version=2)

def model_stub(hid):
    p=dict(schema=legacy.SCHEMA,hero_id=hid,capability=legacy.CAPABILITY,semantic_major=legacy.MAJOR,
           features=legacy.FEATURES,method=legacy.METHOD,ruleset=legacy.RULESET,training_digest=digest([]),
           protocol_digest=legacy._protocol_digest(),parent_revision=0,parameters={})
    p["checksum"]=digest(p)
    assert validate_policy(p,hid)
    return p

def roster(hid,uid,role,agi,vis,spd,gear=None):
    eq=[]
    if gear:
        item=NS(id=88,bonus_strength=gear[0],bonus_endurance=gear[1],bonus_agility=gear[2],
                bonus_defense=0,bonus_speed=0,bonus_luck=0,bonus_health=0,bonus_intelligence=0,combat_metadata={})
        eq=[NS(slot='helmet',item=item,item_instance_id=8801)]
    hero=NS(id=hid,owner_id=uid,name="Controlled",primary_role=role,secondary_role=None,
        stats=NS(health=100,stamina=100,defense=10,vision=vis,speed=spd,agility=agi,luck=5,willpower=5),
        hero_generation_level=1,current_hp=140,max_hp_override=None,equipment_items=eq,skills=[],perks=[],tags=[])
    return preview_snapshot(hero,'pvp_legacy_r1_5')
