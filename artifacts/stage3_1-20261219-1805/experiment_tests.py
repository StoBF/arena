from experiment_tools import *
import subprocess
proc=subprocess.run([sys.executable,'-B','-m','pytest','--noconftest','-q','--tb=short','-p','no:cacheprovider',
    'tests/test_stage3_1_model.py','tests/test_stage3_dodge_learning.py'],cwd=SERVER,
    capture_output=True,text=True,encoding='utf-8',errors='replace')
out=proc.stdout+proc.stderr
for secret in (os.environ["JWT_SECRET_KEY"],os.environ["DATABASE_URL"]):out=out.replace(secret,'[redacted]')
path=D/('experiment-tests-'+str(time.time_ns())+'.log')
path.write_text(out,encoding='utf-8')
print(path.name,proc.returncode,out[:1600],out[-440:])
if proc.returncode:raise SystemExit(proc.returncode)
from tests.test_stage3_1_model import snapshot,observed_reaction
from app.services.combat_v2.hero_profile import primary_stats
records=[]
for agi,gear in [(9,None),(9,(0,0,1)),(10,None),(10,(0,0,1)),(10,(5,3,0))]:
    hero=snapshot(agi,gear)
    row=observed_reaction(hero)
    stats=primary_stats(hero)
    records.append(dict(hid=hero.hero_id,innate_agi=agi,vision=hero.vision_base,bonus=stats['agility']['equipment'],
        effective_agi=stats['agility']['effective'],delay_ticks=row['delay_ticks'],evasion=hero.evasion,
        stamina=stats['stamina'],starting=hero.starting_stamina,maximum=hero.stamina_base,base_attack=hero.attack_power))
keep("experiment-gear.json",dict(method="Production 1v1 preview and legal equipment projection, controlled attack in the real defense controller. No SQL or combat rewards.",cases=records))
