from contextlib import closing
from pg import target,fixture as f,OUT
from pathlib import Path
import json,time,sys
print(time.time())
for label in sys.argv[1:] or ('queue','queue2','queue3'):
    name=target(label)
    assert json.loads((OUT/(label+'.owned.json')).read_text())['database']==name
    with closing(f.connect(name,readonly=True)) as cn,cn.cursor() as q:
        q.execute("select current_database(),current_user,inet_server_port(),system_identifier::text,current_setting('data_directory') from pg_control_system()")
        a=q.fetchone()
        assert a[:4]==(name,f.ROLE,52783,'7718713905942285576') and Path(a[-1]).resolve()==f.DATA.resolve()
        for query in ["select state,round(extract(epoch from clock_timestamp()-created_at),1),last_error from combat_execution_jobs order by created_at desc limit 4","select state,block_index,last_error,generation,round(extract(epoch from clock_timestamp()-created_at),1) from training_sessions order by created_at desc limit 4"]:
            q.execute(query)
            print(label,q.fetchall())
