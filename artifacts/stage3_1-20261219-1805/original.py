"""Recompute the original v1 verdict before other algorithm changes. No fitting on held-out data."""
from pathlib import Path
import json,sys,hashlib,os,secrets,datetime,collections
d=Path(__file__).resolve().parent
prev=d.parent/'stage3-20261219'
sys.path.insert(0,str(d.parents[1]/'Server'))
os.environ.update(APP_ENV='testing',DATABASE_URL='postgresql+asyncpg://offline@127.0.0.1:1/disabled_test',JWT_SECRET_KEY=secrets.token_hex(32))
from app.services.combat_v2.dodge_learning import _fit,_report,protocol,digest
from app.services.combat_v2.dodge_policy import choose
def load(p):return json.loads((prev/p).read_bytes())
prior=load("learning_evidence.json")
assert all(hashlib.sha256((prev/k).read_bytes()).hexdigest()==v for k,v in prior["source_file_hashes"].items())
p=load('learning-evaluation-1/protocol.json')
assert p['frozen']==protocol() and digest(protocol())==p['sha256']
record={'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'v1_protocol':p['sha256'],'heroes':{},'duels':[]}
for n,subject in [('H1',prior),('H2',prior["second_account"])]:
    rows=subject['episodes']
    model=subject['candidate']['candidate'] if n=='H1' else subject['candidate']
    splits=[[r for r in rows if r["split"]==tag] for tag in ('train','selection','sealed')]
    train,sel,test=splits
    assert [len(x) for x in splits]==[96,32,192]
    got=_report(rows,model,protocol())
    assert all(v==subject['report'][k] for k,v in got.items())
    trials=[_fit(train,1,digest(train),k) for k in (0,8)]
    assert model in trials
    table=dict(opportunities=[sum(r['base']['eligible'] for r in block if r['valid']) for block in splits],
        timing=dict(collections.Counter(r['base']['detail']['view']['ticks_to_contact'] for r in rows if r['base']['eligible'])),
        positive_indices=[i for i,r in enumerate(train) if r['explore']['confirmed']],
        matched_selection=sum(r['v0']==r['v1'] for r in sel),
        tied_rule=sum(r['rule']==r['after'] for r in test),
        choices=dict(collections.Counter(r['variant']+':'+r['after']['detail']['choice'] for r in test if r['base']['eligible'])),
        policy=model,verdict=got)
    if n=='H1':
        assert table['positive_indices']==[44] and table['matched_selection']==32
        sub=train[:44]+train[45:]
        alt=_fit(sub,1,digest(sub),0)
        table['ablation']=dict(retained=len(sub),removed=44,policy=alt,
            hook_choices_before=sum(choose(model,r['base']['detail']['view']) for r in test if r['base']['eligible']),
            hook_choices_after=sum(choose(alt,r['base']['detail']['view']) for r in test if r['base']['eligible']))
        assert table["ablation"]["hook_choices_after"]==0
    record['heroes'][n]=table
    print(n,table['opportunities'],table['timing'],table['positive_indices'],table['choices'],table['tied_rule'],got["reason"])
record["shared_seeds"]=len(set(r['seed'] for r in prior['episodes'])&set(r['seed'] for r in prior['second_account']['episodes']))
for i in range(3):
    meta=load('duel-%d.json'%i)
    public=load('battle-%d.json'%(i+1))
    dec=meta['decision']
    assert meta['battle']==public['battle_uuid'] and digest(public)==meta['replay']
    unique={c['attack_seq']:c for c in (dec["sample"],dec["example"]) if c and c.get('start')}
    record['duels'].append(dict(index=i+1,recorded=unique,battle=meta['battle'],epoch=meta['epoch'],actor=meta['actor'],generation=meta['generation'],digest=meta['replay'],attempts=dec['attempts'],eligible=dec['opportunities'],confirmed=dec['confirmed']))
assert record['shared_seeds']==320
record['raw_attempts_surviving']=sum(len(s['recorded']) for s in record["duels"])
print(record['raw_attempts_surviving'],record['shared_seeds'])
path=d/'original-recount.json'
assert not path.exists()
path.write_text(json.dumps(record,indent=2),encoding='utf-8')
