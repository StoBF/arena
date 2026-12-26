"""Reproducible content/SCC inventory and changed-path accounting. No release produced."""
from pathlib import Path
import subprocess,ast,json,hashlib,sys,collections,re
root=Path(__file__).resolve().parents[2]
d=Path(__file__).resolve().parent
launcher=root/'ARENA_SERVER_ONE_LUNCHER'
sys.path.insert(0,str(launcher/'scripts'))
from server_control.deployment import inventory
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
prior=json.loads((d/'baseline.json').read_text(encoding="utf-8"))
old=prior['source_sha256']
paths=['Server/app','Server/scripts','Server/migrations','Server/tests','Server/docs','ARENA_SERVER_ONE_LUNCHER/scripts','client']
ignore={'__pycache__','.git','.venv','.godot','node_modules','uploads','runtime','logs','test-results','build','exports','dist'}
manifest=launcher/'COMPATIBILITY_FILES.json'
declared=inventory(launcher,root/'Server')
manifest.write_bytes((json.dumps(declared,indent=2,ensure_ascii=False)+'\n').encode())
assert all(h is None or sha(root/k)==h for k,h in declared.items())
current=set(old)
for top in paths:
 for p in (root/top).rglob('*'):
  if not set(p.parts).intersection(ignore) and p.suffix.lower() in {'.py','.sql','.gd','.gdshader','.cs','.tscn','.tres','.json','.md','.godot','.cfg','.translation','.csv','.txt','.js','.html','.css','.png','.svg'} and p.is_file():current.add(p.relative_to(root).as_posix())
before_dirty={s[3:].replace('\\','/') for s in prior['dirty']}
diff={}
for k in sorted(current):
 p=root/k
 now=sha(p) if p.is_file() else None
 if now==old.get(k):continue
 if p.suffix=='.py' and now is not None:ast.parse(p.read_text(encoding='utf-8-sig'))
 diff[k]={'before':old.get(k),'after':now,'prior_local_edit': k in before_dirty}
missing=[k for k in diff if k.startswith(('Server/app/','Server/migrations/','ARENA_SERVER_ONE_LUNCHER/')) and k not in declared]
check=subprocess.run(['git','--no-optional-locks','-c','core.whitespace=cr-at-eol','diff','--check','--',*diff],cwd=root,capture_output=True)
print('diff check',check.returncode,check.stdout.decode('utf-8','replace')[:400])
report={'base':prior['git_head'],'baseline':'baseline.json','stage3_drift':prior['drift'],
    'paths':diff,'counts':dict(modified=sum(r['before'] is not None and r['after'] is not None for r in diff.values()),added=sum(r['before'] is None for r in diff.values()),
       deleted=sum(r['after'] is None for r in diff.values()),already_dirty=sum(r['prior_local_edit'] for r in diff.values())),
    'manifest':{'sha256':sha(manifest),'records':len(declared),'missing_runtime':missing},
    'diff_check':check.returncode,'migration':dict(before='0062_dodge_lesson',after='0062_dodge_lesson',changes=[]),
    'versions':{'mode':'one_v_one','rules':'pvp_legacy_r1_5','features':'visible_contact_v2',
                'policy':'active_dodge_policy_v2','method':'supported_context_v2','exercise':'visible_dodge_1v1_v2','legacy_readers':['active_dodge_policy_v1','visible_dodge_1v1_v1'],
                'experiment_protocol_sha256':sha(d/'experiment-protocol.json'),'queue_protocol_sha256':sha(d/'queue-protocol.json')},
    'default_switches':{'ARENA_TRAINING_ENABLED':False,'ARENA_LEARNED_DODGE_ENABLED':False}}
(d/'changes.json').write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf-8')
print(report['counts'],report['manifest'])
print(*diff,sep='\n')
assert not missing and not check.returncode and "Server/app/services/combat_v2/dodge_curriculum.py" in declared
