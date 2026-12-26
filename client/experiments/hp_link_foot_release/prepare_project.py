"""Add only the return experiment over byte-preserved A1.8 infrastructure."""
import argparse,hashlib,json,subprocess,sys
from pathlib import Path
S=Path(__file__).resolve().parent;R=S.parents[2]
def main():
 p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);a=p.parse_args();out=a.output.resolve()
 if out.exists() or out.is_relative_to(R/'client'):p.error('Use a new output outside client')
 subprocess.run([sys.executable,'-B',str(S.parent/'hp_link_foot_contact/prepare_project.py'),'--output',str(out)],check=True)
 path=out.parent/(out.name+'-manifest.json');m=json.loads(path.read_text())
 for source in sorted(S.rglob('*')):
  if not source.is_file() or '__pycache__' in source.parts or source.suffix in ('.uid','.pyc'):continue
  n=source.relative_to(S).as_posix();target=out/n
  if target.exists():
   saved=out/'a18_baseline'/n;saved.parent.mkdir(parents=True,exist_ok=True);saved.write_bytes(target.read_bytes());m['files']['a18_baseline/'+n]=m['files'][n]
  data=source.read_bytes();target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(data)
  m['files'][n]={'source':source.relative_to(R).as_posix(),'category':'a1_9_isolated_experiment','sha256':hashlib.sha256(data).hexdigest(),'bytes':len(data)}
 path.write_text(json.dumps(m,indent=2)+'\n',encoding='utf-8');print(json.dumps({'project':str(out),'files':len(m['files'])}))
if __name__=='__main__':main()
