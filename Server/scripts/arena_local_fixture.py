"""Disposable loopback fixture for Stage 3.4A. Only the marked directory is eligible."""
from pathlib import Path
import hashlib, json, os, sys, re, secrets, socket, subprocess, time
from contextlib import closing,contextmanager
import psutil
from psycopg2 import connect,sql
repo=Path(__file__).resolve().parents[2]
launcher=repo/'ARENA_SERVER_ONE_LUNCHER'
def load(path):return json.loads(path.read_bytes())
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def write(path,value):
    with path.open('x',encoding='utf-8') as f:json.dump(value,f,ensure_ascii=False,indent=2)
if not __debug__ or os.name!='nt':raise RuntimeError('This isolated launcher requires unoptimized Windows Python')
instance=os.getenv("ARENA_LOCAL_INSTANCE","player")
if not re.fullmatch("[a-z][a-z0-9]{0,20}",instance):raise RuntimeError("Invalid isolated instance id")
scope="arena_local_v1_"+instance
server=repo/'Server'
work=server/'test-results'/scope
pg=repo/'.codex-tools/postgresql15/bin'
TOOLS=('pg_ctl.exe','postgres.exe','pg_controldata.exe','initdb.exe','pg_dump.exe','psql.exe')
data=work/'data'
private=work/'.private'
state=work/'test-scc'
marker=work/'owner.json'
envfile=work/'qa.env'
role=scope
dbs={k:scope+'_'+k+'_test' for k in ("play","suite")}
head='0063_hero_hp_recovery'
pending='0062_dodge_lesson'
host='127.0.0.1'
sys.path.insert(0,str(launcher/'scripts'))

def free(port):
    with socket.socket() as sock:
        try:
            sock.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
            sock.bind((host,port))
            return True
        except OSError:return False

def allocate():
    with socket.socket() as s:
        s.bind((host,0))
        return s.getsockname()[1]

def owned():
    assert work.resolve()==work and data.resolve()==data and state.resolve()==state and private.resolve()==private
    if not marker.is_file() or marker.resolve()!=marker:raise RuntimeError("Missing or redirected Arena ownership marker")
    m=load(marker)
    assert (m['run'],m["host"],m['role'],m['dbs'],m["path"],m["pg"])==(scope,host,role,dbs,str(data),str(pg))
    assert m['port']!=m['api'] and min(m['port'],m['api'])>49151 and m['purpose']=='arena-local-only'
    assert m['config']==sha(envfile) and m['binaries']=={k:sha(pg/k) for k in TOOLS}
    return m

def configuration(key):
    m=owned()
    assert key in dbs or key=='postgres'
    db=dbs.get(key,key)
    if key != 'postgres' and (not db.startswith(scope+'_') or not db.endswith('_test')):
        raise RuntimeError("Refusing non-test database")
    secrets_=load(private/'env.json')
    password=secrets_['password']
    url=f"postgresql+asyncpg://{role}:{password}@{host}:{m['port']}/{db}"
    from urllib.parse import urlsplit
    fields=urlsplit(url)
    if (fields.hostname!=host or fields.port!=m['port'] or fields.username!=role or fields.path!='/'+db
            or fields.query or fields.fragment or fields.password!=password or fields.port==55432):
        raise RuntimeError("Database identity mismatch")
    env={k:v for k,v in os.environ.items() if not k.startswith(('PG','ARENA_','MVP_','STAGE')) and k not in ('DATABASE_URL','JWT_SECRET_KEY','REDIS_URL')}
    env.update(PGHOST=host,PGDATABASE=db,PGPORT=str(m['port']),PGUSER=role,PGPASSWORD=password,PGCLIENTENCODING="UTF8",
        PGCONNECT_TIMEOUT='5',APP_ENV='local' if key=='play' else 'testing',ARENA_ENV_FILE=str(envfile),DATABASE_URL=url,ARENA_TEST_DATABASE_URL=url,HOST=host,PORT=str(m['api']),
        ARENA_POSTGRES_HOME=str(pg.parent),ARENA_POSTGRES_DATA=str(data),ARENA_CONTROL_BACKEND_ROOT=str(server),
        PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1',JWT_SECRET_KEY=secrets_['secret'],REDIS_URL='',RUN_ALEMBIC_ON_STARTUP='false',
        ARENA_TACTICAL_POLICY='arena_tactics_v1',PIP_NO_INDEX='1',ARENA_TRAINING_ENABLED='false',ARENA_LEARNED_DODGE_ENABLED='false',HTTP_TRACE_BODIES='false')
    return env

def redact(text):
    if (private/'env.json').is_file():
        for v in load(private/'env.json').values():text=text.replace(v,'[private]')
    return re.sub(r'(?i)C:[/\\]+Users[/\\]+[^/\\\s]+','%USERPROFILE%',re.sub(r'(?i)postgres(?:ql)?(?:\+\w+)?://\S+','[private]',text))

def command(argv,stdin=None,env=None,timeout=140,cwd=None):
    if Path(argv[0]).name=='pg_ctl.exe':
        # The postmaster may keep inherited handles after pg_ctl has exited.
        # Use the maintained bounded non-PIPE implementation for this tool.
        from server_control.postgres import _captured_command
        result=_captured_command(argv,timeout=timeout,env={k:v for k,v in os.environ.items() if not k.startswith(('PG','ARENA_'))},cwd=work)
        if result.returncode:raise RuntimeError(('pg_ctl',result.returncode,redact(result.stderr[-350:])))
        return result.stdout
    # Tool output is parsed below; Windows would otherwise localize it.
    sub=subprocess.run(list(map(str,argv)),cwd=cwd or work,input=stdin,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
        timeout=timeout,creationflags=subprocess.CREATE_NO_WINDOW,env=env or dict({k:v for k,v in os.environ.items() if not k.startswith(('PG','ARENA_'))},LC_ALL='C',LC_MESSAGES='C'))
    if sub.returncode:
        # Never serialize a SQL error's parameter list or the environment.
        lines=redact(sub.stdout.decode("utf8","replace")).splitlines()
        filtered=[s for s in lines if not re.search("password|secret|token|key=|parameters:|authorization|postgresql://",s,re.I)]
        raise RuntimeError((Path(argv[0]).name,sub.returncode,' '.join(filtered[-4:])[:550]))
    return sub.stdout.decode("utf8","replace")

def stopped():
    m=owned()
    assert free(m['port']) and free(m['api']) and not (data/'postmaster.pid').exists()
    assert (data/'PG_VERSION').read_text().strip()=='15'
    control=command([pg/'pg_controldata.exe','-D',data])
    assert re.search(r'^Database system identifier:\s*'+m["sid"]+r'\s*$',control,re.M) and "shut down" in control
    for key,value in (('data_directory',data),('port',m['port']),('listen_addresses',host)):
        observed=command([pg/'postgres.exe','-C',key,'-D',data]).strip()
        assert Path(observed).resolve()==value if key=='data_directory' else observed==str(value)
    return dict(data=str(data),sid=m['sid'],port=m['port'],shutdown=True,role=role,host=host,api_free=True)

@contextmanager
def sql_session(key='postgres',readonly=True):
    m=owned()
    env=configuration(key)
    db=env['PGDATABASE']
    assert key=='postgres' or key in dbs
    with closing(connect(host=host,port=m['port'],dbname=db,user=role,password=env['PGPASSWORD'],
                         connect_timeout=6,application_name="arena_local_guard")) as c,c.cursor() as q:
        c.autocommit=True
        q.execute("SET default_transaction_read_only=on")
        q.execute("""select current_database(), current_user,inet_server_addr()::text,inet_server_port(),current_setting('data_directory'),
                 system_identifier::text,current_setting('server_version'),current_schema(),current_setting('transaction_read_only'),
                 to_regclass('alembic_version') from pg_control_system()""")
        a=q.fetchone()
        assert a[:4]==(db,role,host+'/32',m['port']) and Path(a[4]).resolve()==data
        assert a[5]==m['sid'] and a[6].startswith("15.") and a[7:9]==("public","on")
        rev=None
        if a[-1]:
            q.execute("select version_num from alembic_version")
            [(rev,)]=q.fetchall()
            assert rev in (pending,head)
        if key=='postgres':assert rev is None
        pidinfo=(data/'postmaster.pid').read_text().splitlines()
        p=psutil.Process(int(pidinfo[0]))
        assert Path(pidinfo[1]).resolve()==data and int(pidinfo[3])==m['port'] and Path(p.exe()).resolve()==(pg/'postgres.exe').resolve()
        assert abs(p.create_time()-int(pidinfo[2]))<10
        identity=dict(database=db,role=role,host=host,port=m['port'],directory=str(data),system_id=m['sid'],
                     version=a[6],rev=rev,pid=p.pid,created=p.create_time())
        if not readonly:q.execute('SET default_transaction_read_only=off')
        yield q,identity

def initialize():
    assert __debug__ and not work.exists() and work.resolve()==work and not marker.exists()
    assert (server/"migrations/versions"/(head+'.py')).exists()
    work.mkdir(parents=True);private.mkdir();state.mkdir()
    (work/'.gitignore').write_text('*\n',encoding='ascii')
    port,api=allocate(),allocate()
    assert port!=api and free(port) and free(api) and min(port,api)>49151
    envfile.write_text('# Isolated controller: all effective settings inherited privately.\n',encoding='utf8')
    write(private/'env.json',dict(password=secrets.token_urlsafe(27),secret=secrets.token_urlsafe(42)))
    m=dict(run=scope,host=host,port=port,api=api,dbs=dbs,role=role,path=str(data),pg=str(pg),purpose='arena-local-only',
      binaries={k:sha(pg/k) for k in TOOLS},config=sha(envfile))
    write(marker,m)
    assert owned()==m and not data.exists() and free(port)
    pw=private/'initdb-password'
    pw.write_text(load(private/'env.json')['password']+'\n',encoding='ascii')
    try:
        command([pg/'initdb.exe','-D',data,'-U',role,'--pwfile',pw,'--auth-host=scram-sha-256','--auth-local=scram-sha-256','--encoding=UTF8','--locale=C'])
    finally:
        pw.unlink()
    with (data/'postgresql.conf').open('a') as f:f.write(f"\nlisten_addresses = '{host}'\nport = {port}\n")
    m['sid']=re.search(r'^Database system identifier:\s*(\d+)',command([pg/'pg_controldata.exe','-D',data]),re.M)[1]
    marker.write_text(json.dumps(m))

def stop_pg():
    m=owned()
    assert free(m['api'])
    with sql_session() as (q,a):
        q.execute("""select count(*) from pg_stat_activity where backend_type='client backend' and pid<>pg_backend_pid()""")
        assert q.fetchone()==(0,)
        q.execute("select count(*) from pg_locks where locktype='advisory'")
        assert q.fetchone()==(0,)
    assert int((data/'postmaster.pid').read_text().splitlines()[0])==a['pid'] and psutil.Process(a['pid']).create_time()==a['created']
    command([pg/'pg_ctl.exe','-D',data,'-m','smart','-w','-t','55','stop'],timeout=70)
    return dict(before=a,after=stopped())


def start_pg():
    """Only approve a newly owned, local, physically matched disposable instance."""
    from server_control import postgres
    if not work.exists():initialize()
    info=stopped()
    m=owned()
    config=dict(postgres_home=str(pg.parent),postgres_data=str(data),database=dict(name=dbs['play'],kind='postgresql',host=host,port=m['port']))
    check=postgres.diagnose(launcher,config)
    c=check['configured_cluster']
    if not c['eligible'] or not c['valid'] or c['system_identifier']!=m['sid']:
        raise RuntimeError(c.get('reason') or "Unknown PostgreSQL owner")
    if not (state/'postgres-approved.json').exists():
        assert postgres.approve_existing(launcher,config,state,expected_identity=c['approval_identity'])['persisted']
    result=postgres.start_existing(launcher,config,state)
    if not result.get("started"):raise RuntimeError(result['reason'])
    with sql_session() as (q,a):
        assert str(a['pid'])==(data/'postmaster.pid').read_text().splitlines()[0]
        q.execute("select datname from pg_database where not datistemplate")
        assert {r[0] for r in q.fetchall()}<={'postgres',*dbs.values()}
    return a

def prepare_empty(key):
    """Provision an empty database exactly once. SCC owns every schema operation."""
    name=dbs[key]
    stamp=private/(key+'.json')
    with sql_session(readonly=False) as (q,a):
        q.execute('select oid from pg_database where datname=%s',(name,))
        row=q.fetchone()
        if row is None:
            if stamp.exists():raise RuntimeError("Retained Arena test database is missing")
            q.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0 ENCODING 'UTF8'").format(sql.Identifier(name)))
            q.execute('select oid from pg_database where datname=%s',(name,))
            write(stamp,dict(oid=q.fetchone()[0],name=name,sid=a['system_id']))
        elif not stamp.exists() or load(stamp)!=dict(oid=row[0],name=name,sid=a['system_id']):
            raise RuntimeError("Database is not an owned Arena fixture")
    with sql_session(key) as (q,a):
        if not a['rev']:
            q.execute("select count(*) from pg_tables where schemaname='public'")
            assert q.fetchone()==(0,)
        return a

def verify(key='play'):
    m=owned()
    with sql_session(key) as (q,a):
        assert a['rev']==head and a['system_id']==m['sid']
        q.execute("select oid from pg_database where datname=current_database()")
        assert load(private/(key+'.json'))==dict(oid=q.fetchone()[0],name=dbs[key],sid=m['sid'])
        return a

@contextmanager
def lock(path):
    import msvcrt
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("a+b") as f:
        f.seek(0)
        try:msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:raise RuntimeError("Another Arena run already owns this fixture") from None
        try:yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
