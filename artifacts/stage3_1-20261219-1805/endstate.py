from pathlib import Path
import subprocess,json,datetime
root=Path.cwd()
result=subprocess.run(["netstat.exe","-ano","-p","tcp"],capture_output=True,check=True)
ports={str(port):[] for port in (52783,52867,55432,5432,8081)}
for raw in result.stdout.decode("ascii","ignore").splitlines():
 parts=raw.split()
 if len(parts)>=5 and parts[0]=='TCP' and parts[2].endswith(':0'):
  port=parts[1].rsplit(':',1)[-1]
  if port in ports and parts[-1].isdigit():
   ports[port].append(int(parts[-1]))
state={'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'listener_pids':{k:sorted(set(v)) for k,v in ports.items()},'test_pid_file_exists':(root/'Server/test-results/control-startup-20261213-pg15/pgdata/postmaster.pid').exists()}
print(state)
(root/'artifacts/stage3_1-20261219-1805/final-service-state.json').write_text(json.dumps(state,indent=2))
assert not ports['52783'] and not ports['52867'] and not state["test_pid_file_exists"]
