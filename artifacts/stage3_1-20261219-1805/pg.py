"""Scoped PostgreSQL checks. Refuse all targets other than the marked local QA cluster."""
from contextlib import closing
from pathlib import Path
import sys, os, re, json, time, subprocess, hashlib
from datetime import datetime, timezone
from psycopg2 import sql

OUT = Path(__file__).resolve().parent
SERVER = OUT.parents[1] / "Server"
sys.path.insert(0, str(SERVER / "tests"))
import manual_control_startup_pg15 as fixture

def target(label):
    if not re.fullmatch(r"(?:queue|cohort|integration|market|worker|learn|e2e|funds|consent|upgrade|fresh|fault|suite|baseline|scc|history|api|profile|offline|kernel|client|replay|final|warnings|isolate|historic|old)[0-9]{0,2}", label):
        raise SystemExit("not a Stage 3.1 fixture")
    return "arena_stage31_1219_" + label + "_test"

def run(label, action, args):
    name = target(label)
    marker = OUT / (label + ".owned.json")
    f = fixture
    f.checked_root()
    if not (f.PRIVATE/"settings.json").is_file() or json.loads((f.ROOT/f.MARKER).read_text())["system_identifier"] != "7718713905942285576":
        raise SystemExit("wrong test cluster")
    if action == "create":
        if marker.exists():
            raise SystemExit("preserve existing DB")
        with closing(f.connect(f.ADMIN_DB)) as c, c.cursor() as q:
            q.execute("SELECT current_database(),current_user,system_identifier::text,inet_server_port(),current_setting('data_directory') FROM pg_control_system()")
            ctx=q.fetchone()
            assert ctx[:4]==(f.ADMIN_DB,f.ROLE,"7718713905942285576",52783) and Path(ctx[4]).resolve()==f.DATA.resolve()
            q.execute("SELECT 1 FROM pg_database WHERE datname=%s",(name,))
            if q.fetchone(): raise SystemExit("refuse existing DB")
            q.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0 ENCODING 'UTF8'").format(sql.Identifier(name)))
        marker.write_text(json.dumps({"database":name,"cluster":"7718713905942285576","utc":datetime.now(timezone.utc).isoformat()}))
    if json.loads(marker.read_text())["database"] != name: raise SystemExit("wrong fixture")
    with closing(f.connect(name,readonly=True)) as c, c.cursor() as q:
        q.execute("select current_database(),inet_server_port(),system_identifier::text,current_setting('server_version'),to_regclass('alembic_version') from pg_control_system()")
        db,port,sid,version,table=q.fetchone()
        if db!=name or port!=52783 or sid!="7718713905942285576":raise SystemExit("wrong server")
        q.execute("select current_user,current_setting('data_directory'),current_schema()")
        role,data,schema=q.fetchone()
        if role!=f.ROLE or Path(data).resolve()!=f.DATA.resolve() or schema!='public':raise SystemExit("not the marked test role, path or schema")
        rev=None
        if table:
            q.execute("select version_num from alembic_version")
            rev=[s[0] for s in q.fetchall()]
        info=dict(role=role,data=data,schema=schema,database=db,port=port,system_identifier=sid,version=version,applied=rev)
        if table and action=="inspect":
            for key,query in {
              "columns":"select table_name,column_name,data_type,is_nullable from information_schema.columns where table_schema='public' order by 1,2",
              "constraints":"select conrelid::regclass::text,conname,pg_get_constraintdef(oid) from pg_constraint where connamespace='public'::regnamespace order by 1,2",
              "indexes":"select indexname,indexdef from pg_indexes where schemaname='public' order by 1",
              "functions":"select nspname,proname,has_function_privilege(p.oid,'execute') from pg_proc p join pg_namespace n on n.oid=p.pronamespace where nspname in ('public','exact_progression') order by 1,2",
              "triggers":"select tgrelid::regclass::text,tgname,tgenabled,pg_get_triggerdef(oid) from pg_trigger where not tgisinternal order by 1,2",
              "roles":"select rolname,rolcanlogin from pg_roles where rolname like 'arena%'",
              "fixture_counts":"select (select count(*) from users),(select count(*) from skills_catalog),(select count(*) from items),(select count(*) from combat_execution_jobs),(select count(*) from combat_execution_budget)"
            }.items():
                q.execute(query)
                info[key]=q.fetchall()
            (OUT/(label+"-schema.json")).write_text(json.dumps(info,indent=2))
    print({k:len(v) if k in ('columns','triggers','indexes','constraints','functions') else v for k,v in info.items()},flush=True)
    if action in ("create","inspect"):return
    env=f.env(name)
    env.update(PORT="52867",PYTHONUTF8="1",PYTHONDONTWRITEBYTECODE="1")
    if action=="migrate":
        if args!=["0062_dodge_lesson"] or rev: raise SystemExit("set revision")
        argv=["-m","alembic","upgrade",args[0]]
    elif action=="test":
        env.pop("M0_POSTGRES_URL",None)
        env["STAGE31_EVIDENCE_DIRECTORY"]=str(OUT)
        if rev!=["0062_dodge_lesson"] or label.startswith(("cohort","learn","market","upgrade","fault","fresh","scc","offline","api","client")):raise SystemExit("test DB required")
        if not args or not all(re.fullmatch(r"tests/[a-zA-Z0-9_/.:]+|-[a-zA-Z]+|--[a-zA-Z]+=[0-9]+",s) for s in args):raise SystemExit("use explicit tests")
        argv=["-m","pytest","--tb=short","-p","no:cacheprovider",*args]
    else: raise SystemExit("unknown action")
    now=time.time_ns()
    try:
        result=subprocess.run([sys.executable,"-B",*argv],env=env,cwd=SERVER,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=4200)
        log=result.stdout.decode('utf-8','replace')
    except subprocess.TimeoutExpired as e:
        log=(e.stdout or b'').decode('utf-8','replace')+'\nTIMEOUT: 4200s\n'
        result=subprocess.CompletedProcess(argv,124)
    for s in (env["DATABASE_URL"],env["PGPASSWORD"],env["JWT_SECRET_KEY"]):
        log=log.replace(s,"[redacted]")
    log=re.sub(r"eyJ[\w-]+\.[\w-]+\.[\w-]+|postgres(?:ql)?(?:\+\w+)?://\S+","[redacted]", log)
    path=OUT/f"{label}-{action}-{now}.log"
    path.write_text(" ".join(argv)+"\n"+log,encoding='utf-8')
    print(path.name,log[-950:])
    if result.returncode:raise SystemExit(result.returncode)

if __name__=="__main__":
    run(sys.argv[1],sys.argv[2],sys.argv[3:])
