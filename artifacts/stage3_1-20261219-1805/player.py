"""Loopback-only player QA; immutable input fixture, real SCC child and FastAPI."""
import os,sys,time,json,subprocess,hashlib,urllib.request,urllib.error,asyncio
from pathlib import Path
from uuid import uuid4
from contextlib import closing
from pg import target,fixture as f,OUT,SERVER,run
from psycopg2 import sql

label,step=sys.argv[1:3]
assert label in ('market2','fresh')
name=target(label)
run(label,'inspect',[])
port=52867
env=f.env(name)
env.update(ARENA_TRAINING_ENABLED='true',ARENA_LEARNED_DODGE_ENABLED='true',PORT=str(port))
os.environ.update(env)
sys.path.insert(0,str(SERVER))
from app.utils.jwt import create_access_token
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
evidence=dict(database=name,step=step,epoch=time.time(),http=[],probes=[])
receipt=OUT/((label+'-' if label!='learn' else '')+'live-'+step+'-'+str(time.time_ns())+'.json')
def save():
    receipt.write_text(json.dumps(evidence,indent=2,default=str),encoding="utf-8")
def token(uid):
    return create_access_token({"sub":str(uid),"role":"user"})
def request(path,uid=1,body=None,expect=(200,201),key=None,*,log=True):
    headers={"Authorization":"Bearer "+token(uid),"Content-Type":"application/json"}
    if key:headers["Idempotency-Key"]=str(key)
    start=time.monotonic()
    try:
        with opener.open(urllib.request.Request("http://127.0.0.1:"+str(port)+path,
                data=json.dumps(body).encode() if body is not None else None,headers=headers),timeout=30) as resp:
            status=resp.status; result=json.load(resp)
    except urllib.error.HTTPError as error:
        status=error.code
        try:result=json.load(error)
        except ValueError:result={}
    if log or status not in expect:
        evidence['http'].append(dict(method='GET' if body is None else 'POST',path=path.split('?')[0],actor=uid,
             status=status,seconds=round(time.monotonic()-start,3)))
    if status not in expect:
        detail=result.get('detail') if isinstance(result,dict) else None
        raise AssertionError((status,path, str(detail)[:220]))
    return result

def rows(query,args=()):
    with closing(f.connect(name,readonly=True)) as c,c.cursor() as q:
        q.execute(query,args)
        return q.fetchall()

def state():
    ignore={'service_deliveries','service_intents','service_outbox','service_event_receipts','introductory_claims',
         'training_offers','training_blocks','training_sessions','hero_policy_versions','hero_progress','hero_progress_events'}
    results={}
    with closing(f.connect(name,readonly=True)) as c,c.cursor() as q:
        q.execute('BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        q.execute("select schemaname,tablename from pg_tables where schemaname in ('public','exact_progression') order by 1,2")
        for schema,t in q.fetchall():
            if t in ignore:continue
            q.execute(sql.SQL("SELECT count(*),md5(coalesce(string_agg(to_jsonb(r)::text,',' order by to_jsonb(r)::text),'')) FROM {}.{} r").format(sql.Identifier(schema),sql.Identifier(t)))
            results[schema+'.'+t]=list(q.fetchone())
    return results

def probe(action,uid=1,hid=1):
    p=subprocess.run([sys.executable,'-B','-X','utf8',str(OUT/'lessons.py'),'live'],env=dict(env,
          ARENA_QA_HERO=str(hid),ARENA_QA_USER=str(uid),ARENA_QA_PORT=str(port),ARENA_QA_TOKEN=token(uid),
          ARENA_QA_LESSON_ACTION=action,ARENA_QA_CAPTURE='1' if action=='report' else '0'),
          cwd=SERVER.parent,capture_output=True,timeout=240)
    files=sorted(OUT.glob('lessons-live-'+action+'-*/RESULT.json'))
    evidence['probes'].append(dict(action=action,exit=p.returncode,result=str(files[-1].relative_to(OUT)) if files else None))
    save()
    print('Godot',action,p.returncode,flush=True)
    return p.returncode==0

def new_account():
    assert label=='fresh'
    assert rows('select count(*) from skills_catalog')==[(0,)] and rows('select count(*) from items')==[(0,)]
    if not rows("select 1 from users where id=1"):
        nick="QA"+uuid4().hex[:12]
        assert request('/auth/register',body=dict(email=nick+'@example.com',nickname=nick,password=uuid4().hex))['id']==1
    if not rows("select 1 from heroes where id=1"):
        fresh=request('/heroes/generate',1,dict(locale='uk',boost_amount=0),key=uuid4())
        assert fresh['id']==1 and not fresh['skills']
    if rows("select balance from users where id=1")[0][0]>0:
        async def deplete_fixture_only():
            from app.database.session import AsyncSessionLocal
            from app.services.wallet import Wallet
            async with AsyncSessionLocal.begin() as db:
                await Wallet(db).spend(1,"qa_zero_funds","before_lesson",100000)
        asyncio.run(deplete_fixture_only())
    assert rows("select balance,reserved from users where id=1")==[(0,0)]
    evidence['conditions']=dict(new_registration=True,new_generation=True,skills=0,gear=0,balance=0,reserved=0)
    save()
    intro()

def intro():
    path='/heroes/1/training'
    a=request(path)
    assert a["enabled"] and a["hero_id"]==1
    print('availability',a["reason"],a["quota"],flush=True)
    before_path=OUT/(label+'-intro-before.json')
    if a['quota']=='AVAILABLE':
        assert a["eligible"] and a["mode"]=="one_v_one" and not a["sources"]
        if not before_path.exists():
            before_path.write_text(json.dumps(state(),indent=2))
        assert request(path+'/accept',body={"offer_id":str(uuid4())},key=uuid4(),expect=(409,))
        assert probe('accept')
        a=request(path)
        assert a['quota']!='AVAILABLE'
    if a["quota"]=="HELD":
        assert probe('active')
    lesson_id=a["session"]["id"]
    u='/training/'+lesson_id
    clock=time.monotonic()
    seen=-1
    while True:
        status=request(u,log=False)
        if status["block"]!=seen:
            seen=status["block"]
            print('block',seen,status['state'],flush=True)
            evidence.setdefault('ticks',[]).append([seen,status['state'],round(time.monotonic()-clock,3)])
            save()
        if status["state"] in ("CANCELLED","FAILED","COMPLETED"):break
        assert time.monotonic()-clock<1200,'lesson not finished'
        time.sleep(1)
    evidence['session']=status
    evidence['progress']=request(path)['progress']
    evidence['quota']=request(path)['quota']
    evidence['delivery']=rows("""SELECT t.state,t.generation,t.block_index,t.last_error,d.state,i.state,
            (select count(*) from service_outbox where operation_id=t.operation_id and event_type='DELIVERED'),
            (select count(*) from hero_activity_claims where hero_id=t.hero_id)
            FROM training_sessions t join service_deliveries d on d.id=t.operation_id
            join introductory_claims i on i.operation_id=t.operation_id where t.id=%s""",(lesson_id,))
    after=state()
    (OUT/(label+'-intro-after.json')).write_text(json.dumps(after,indent=2))
    before=json.loads(before_path.read_text())
    evidence['other_tables']=len(before)
    evidence['changes']=[k for k in before if before[k]!=after[k]]
    save()
    assert status['state']=='COMPLETED',evidence['delivery']
    assert request(u)==status
    row=rows('select intent_id,offer_id from training_sessions where id=%s',(lesson_id,))[0]
    assert request(path+'/accept',body=dict(offer_id=row[1]),key=row[0])['id']==lesson_id
    assert evidence['quota']=='CONSUMED' and evidence['delivery'][0][-2:]==(1,0)
    assert not evidence['changes'],evidence['changes']
    assert probe('report')

def reload_lesson():
    a=request('/heroes/1/training')
    assert a['session']['state']=='COMPLETED' and a['quota']=='CONSUMED'
    evidence['report']=a['session']['report']
    evidence['progress']=a['progress']
    evidence['artifact']=rows('select revision,approved,artifact->>\'checksum\' from hero_policy_versions where hero_id=1')
    assert probe("report")

def main():
    try:
        assert rows('select version_num from alembic_version')==[('0062_dodge_lesson',)]
        assert request('/health/ready')['code']=='READY'
        {"intro":intro,"new_account":new_account,"reload":reload_lesson,"duels":duels,"market":market}[step]()
        evidence["passed"]=True
    finally:
        save()
        print(receipt.name,flush=True)


def participants():
    cfg=OUT/'participants.json'
    if cfg.exists():return json.loads(cfg.read_text())
    assert label=='market2' and rows('select count(*) from users')==[(6,)]
    # Fixed N in advance, four new independent accounts, no cherry-picking for actions.
    people=[]
    for i in range(4):
        nick="QA"+uuid4().hex[:12]
        uid=request('/auth/register',body=dict(email=nick+'@example.com',nickname=nick,password=uuid4().hex))['id']
        opposing=request('/heroes/generate',uid,dict(locale='uk',boost_amount=0),key=uuid4())
        assert not opposing.get('skills')
        people.append([uid,opposing["id"]])
    ids=dict(buyer=2,buyer_hero=2,opponents=people)
    cfg.write_text(json.dumps(ids))
    return ids

def snapshot():
    return rows("""select h.owner_id,h.owner_epoch,p.battle_xp,p.mastery,p.samples,p.policy_revision,p.last_applied
        from heroes h join hero_progress p on p.hero_id=h.id where h.id=1""")[0]

def replay(rid,battle,actor):
    package=request(f"/battle/room/{rid}/replay-manifest",actor)
    for endpoint in ("events","checkpoints"):
        package[endpoint]=request(f"/combat-replays/{battle}/{endpoint}",actor)[endpoint]
    assert package["battle_uuid"]==battle and package["events"] and package["checkpoints"]
    raw=json.dumps(package,ensure_ascii=False,sort_keys=True,separators=(',',':'))
    assert all(x not in raw for x in ('"duel_learning"','"dodge_counters"','"parameters"','"profile_pin"'))
    dest=OUT/("battle-"+str(rid)+".json")
    if dest.exists():assert dest.read_text(encoding="utf-8")==raw
    else:dest.write_text(raw,encoding="utf-8")
    return hashlib.sha256(raw.encode()).hexdigest()

def duel(actor,epoch,opp,index):
    from app.services.battle_execution.store import _decode_artifact
    user,hid=opp
    key=OUT/('duel-'+str(index)+'.json')
    start=time.monotonic()
    if not key.exists():
        assert snapshot()[:2]==(actor,epoch)
        created=request('/battle/room/create',actor,dict(mode='one_v_one',hero_ids=[1],expected_owner_epochs={"1":epoch}))
        rid=created['id']
        record=dict(actor=actor,epoch=epoch,room=rid,opponent=user,before=snapshot(),status='waiting')
        key.write_text(json.dumps(record))
    else:record=json.loads(key.read_text());rid=record["room"]
    if record["status"]=="waiting":
        if not rows("select 1 from combat_execution_jobs where room_id=%s",(rid,)):
            request(f"/battle/room/{rid}/join",user,dict(hero_ids=[hid],expected_owner_epochs={str(hid):1}))
        record["status"]="queued"
        key.write_text(json.dumps(record))
    deadline=start+1900
    seen=None
    while True:
        job=rows("""select state,job_id,battle_uuid,generation,attempt_count,last_error,
                  payload->'duel_learning'->'actors'->'1'->>'revision' from combat_execution_jobs where room_id=%s""",(rid,))
        if job:
            state,jid,battle,generation,attempts,err,revision=job[0]
            if seen!=state:
                print("duel",index,rid,state,"rev",revision,err,flush=True)
                seen=state
            if state=="COMPLETED":break
            assert state not in ("TECHNICAL_CANCELLED","RECOVERY_BLOCKED"),(state,err)
        assert time.monotonic()<deadline
        time.sleep(1.5)
    assert revision=="1"
    ar=_decode_artifact(bytes(rows('SELECT artifact_bytes FROM combat_execution_artifacts WHERE job_id=%s',(jid,))[0][0]))
    counters=ar["body"]["dodge_counters"]["1"]
    earned=request(f"/battle/room/{rid}/result",actor)["combat_xp"]
    ledger=rows("select hero_id,battle_xp,owner_id,owner_epoch,evidence from hero_progress_events where kind='duel' and effect_id=%s order by hero_id",(battle,))
    # This fixture starts with three eligible rewards within the same 24-hour
    # window. The existing per-hero 5/day limit must survive the sale.
    expected=1 if index<2 else 0
    assert len(ledger)==2 and ledger[0][1]==earned["earned"]==expected and ledger[1][1]==1
    assert ledger[0][4]["repeat_limited"]==(expected==0)
    assert ledger[0][2:4]==(actor,epoch) and ledger[0][4]["observed"]==counters
    stable=snapshot()
    envelope=replay(rid,battle,actor)
    assert replay(rid,battle,actor)==envelope and stable==snapshot()
    record.update(status="complete",battle=battle,attempts=attempts,generation=generation,
                  xp=earned,after=stable,profile_revision=revision,decision=counters,replay=envelope,
                  seconds=round(time.monotonic()-start,3))
    key.write_text(json.dumps(record,indent=2))
    print("verified fight",index,counters["invoked"],counters["choices"],counters["attempts"],flush=True)
    evidence.setdefault('duels',[]).append(record)
    save()
    return counters

def duels():
    ids=participants()
    if snapshot()[1]!=3:return
    assert request('/heroes/1/training')['progress']['policy_revision']==1
    for i in (0,1):
        duel(1,3,ids["opponents"][i],i)
    trade(1,2,3)

def trade(actor,buyer,epoch):
    name=OUT/("trade-"+str(epoch)+".json")
    original=snapshot()
    assert original[:2]==(actor,epoch)
    if name.exists():
        item=json.loads(name.read_text())
    else:
        item=dict(seller=actor,buyer=buyer,epoch=epoch,before=original,listing=str(uuid4()),payment=str(uuid4()))
        name.write_text(json.dumps(item))
    lot=request("/auctions/lots",actor,dict(hero_id=1,expected_owner_epoch=epoch,starting_price="10.00",
        buyout_price="30.00",duration=24),key=item["listing"])
    summary=lot["training_summary"]
    assert summary==dict(battle_xp=original[2],mastery=original[3],samples=original[4])
    assert not any(k in json.dumps(lot) for k in ('"offer_id"', '"training_digest"', '"dodge_counters"', '"policy_checksum"', '"input_json"'))
    url=f"/auctions/lots/{lot['id']}/buyout"
    request(url,buyer,{},key=item["payment"])
    request(url,buyer,{},key=item["payment"])
    now=snapshot()
    assert now[:2]==(buyer,epoch+1) and now[2:]==original[2:]
    request('/heroes/1/training',actor,expect=(404,))
    request('/heroes/1/training/policy',actor,dict(owner_epoch=epoch,revision=0),key=uuid4(),expect=(404,409))
    item.update(after=now,public_summary=summary,lot_id=lot["id"])
    name.write_text(json.dumps(item,indent=2))
    evidence.setdefault("trades",[]).append(item)
    save()

def market():
    ids=participants()
    buyer=ids["buyer"]
    session_id=rows("select id from training_sessions where hero_id=1 and state='COMPLETED'")[0][0]
    if snapshot()[1]==4:
        b=request('/heroes/1/training',buyer)
        assert b['session'] is None and b['quota']=='AVAILABLE' and b['progress']['policy_revision']==1
        request('/training/'+session_id,buyer,expect=(404,))
        assert request('/training/'+session_id,1)['state']=='COMPLETED'
        for i in (2,3):
            duel(buyer,4,ids['opponents'][i],i)
        trade(buyer,1,4)
    assert snapshot()[:2]==(1,5)
    stale=request('/heroes/1/training/policy',1,dict(owner_epoch=3,revision=0),key=uuid4(),expect=(409,))
    before=snapshot()
    assert request('/heroes/1/training')['quota']=='CONSUMED'
    assert request('/heroes/'+str(ids["buyer_hero"])+'/training',buyer)['quota']=='AVAILABLE'
    for revision in (0,1):
        idem=uuid4()
        for _ in range(2):
            assert request('/heroes/1/training/policy',1,dict(owner_epoch=5,revision=revision),key=idem)["policy_revision"]==revision
    assert before[2:6]==snapshot()[2:6] and snapshot()[-1]==before[-1]+2
    assert before[2:6]==(5,1,47,1)
    for p in OUT.glob('duel-*.json'):
        m=json.loads(p.read_text())
        assert replay(m['room'],m['battle'],m['actor'])==m['replay']
    evidence.update(final=snapshot(),rollback_without_progress=True,delayed_rejected=stale['detail']['code'],
                    owner_history=rows("select owner_id,owner_epoch from hero_owner_history where hero_id=1 order by owner_epoch"))
    assert evidence["owner_history"]==[(1,1),(buyer,2),(1,3),(buyer,4),(1,5)]


if __name__=="__main__":main()
