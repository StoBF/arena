"""Verify links, immutable artifacts and redaction without printing credential values."""
from pathlib import Path
import hashlib,json,re
d=Path(__file__).resolve().parent
def read(p):return (d/p).read_text(encoding="utf-8-sig")
def load(p):return json.loads(read(p))
def sha(p):return hashlib.sha256((d/p).read_bytes()).hexdigest()
bad=[]
jsons=0
for p in d.rglob('*'):
    if not p.is_file():continue
    if p.suffix.lower() not in ('.md','.txt','.log','.csv','.json','.cfg','.ini'):continue
    s=read(p)
    if p.suffix.lower()=='.json':
        load(p);jsons+=1
    for test,pattern in (('jwt',r"\beyJ[\w-]{7,}\.[\w-]{8,}\.[\w-]{8,}"),
         ('password in DSN',r"postgres(?:ql)?(?:\+\w+)?://[^\s:/]+:[^@\s]+@"),
         ('secret',r'(?i)(?:access_token|refresh_token|pgpassword|jwt_secret_key|client_secret|password)["\x27]?\s*(?::|=)\s*["\x27][A-Za-z0-9._+-]{10,}["\x27]'),
         ('authorization',r"(?i)bearer\s+[A-Za-z0-9._~+/-]{12,}")):
        if re.search(pattern,s):bad.append((str(p.relative_to(d)),test))
print('jsons',jsons,'secret warnings (names only)',bad[:10])
assert not bad
e=load("learning_evidence.json")
assert all(sha(p)==digest for p,digest in e['source_file_hashes'].items())
assert len(e['closed_full_fight_traces'])==112 and e['original_duels']['attempts']==5 and e['actual_new_duels']['natural_fights']==4
for p in (d/'REPORT_UK.md',):
    targets=re.findall(r"\]\(([^)]+)\)",read(p))
    print(p.name,'verified links',len(targets))
    assert all((d/k).exists() for k in targets),[k for k in targets if not (d/k).exists()]
if (d/"verification.json").exists():
    v=load("verification.json")
    assert all(sha(k)==h for k,h in v['evidence_sha256'].items())
    assert v['reconciliation']['violations']==0
    for r in v['test_series']:
        if 'test' in r['log']:
            print(r['log'],r['counts'],r['status'])
    assert all((d/z['log']).is_file() for z in v['godot']+v['test_series']+v['scc'])
    print("verified",sha("verification.json"))
