"""Opt-in SCC forensic markers. Loaded by sitecustomize ONLY in the named QA child.
No application imports, process environment values, payloads, unredacted paths or SQL.
"""
import os
import sys
import time
import atexit
first=time.monotonic()
cpu=time.process_time()
def observe():
    dest=os.environ.pop("S34_OBSERVE")
    mode=os.environ.pop("S34_MODE")
    out=open(dest,"x",encoding="utf-8")
    def emit(**kw):
        import json
        print(json.dumps(dict(t=time.monotonic(),cpu=time.process_time(),pid=os.getpid(),**kw),separators=(',',':')),file=out,flush=True)
    emit(event="python",first=first,first_cpu=cpu,version=sys.version.split()[0],
         venv=sys.prefix!=sys.base_prefix,utf8=sys.flags.utf8_mode,no_write=sys.dont_write_bytecode,
         checks={k:os.getenv(k) for k in ('ARENA_CONTROL_MANAGED','HOST','PORT','RUN_ALEMBIC_ON_STARTUP',
             'ARENA_TRAINING_ENABLED','ARENA_LEARNED_DODGE_ENABLED','APP_ENV','PGPORT','PGDATABASE')},
         python=sys.executable,cwd=os.getcwd(),config=os.getenv("ARENA_ENV_FILE"))
    if mode=='workers':
        # No import of app or modifications to the event loop. Differentiate
        # objects by local serial number, never by emitting memory addresses.
        import weakref,threading
        refs={}
        def number(obj):
            if obj is None:return None
            for key,ref in refs.items():
                if ref() is obj:return key
            key=len(refs)+1
            refs[key]=weakref.ref(obj)
            return key
        def watch():
            last=None
            while True:
                app=getattr(sys.modules.get('app.main'),'app',None)
                if app is not None:
                    state=app.state
                    if getattr(state,"startup_complete",False):
                        tasks={}
                        for name in ("cleanup_task","contact_cleanup_task","auctions_task","crafting_task"):
                            obj=getattr(state,name,None)
                            tasks[name]=dict(instance=number(obj),running=obj is not None and not obj.done())
                        disp=getattr(state,"battle_execution_dispatcher",None)
                        tasks['dispatcher']=dict(instance=number(disp),running=disp is not None and not disp.closed)
                        loop=state.cleanup_task.get_loop()
                        # Independent inventory: also detect duplicate coroutines not
                        # referenced by app.state. No additional event-loop task.
                        live=sys.modules["asyncio"].all_tasks(loop)
                        names={getattr(getattr(state,name).get_coro(),"__qualname__","") for name in
                               ("cleanup_task","contact_cleanup_task","auctions_task","crafting_task") if getattr(state,name,None)}
                        names.add("execution_runtime.<locals>.run")
                        tasks['coroutines']={n:sorted(number(t) for t in live if
                            getattr(t.get_coro(),"__qualname__","")==n) for n in sorted(names)}
                        if tasks!=last:
                            import psutil
                            emit(event="tasks",tasks=tasks,peak_bytes=psutil.Process().memory_info().peak_wset)
                            last=tasks
                    if getattr(state,"shutdown_in_progress",False):
                        emit(event="shutdown")
                        return
                time.sleep(.2)
        threading.Thread(target=watch,daemon=True,name="qa-observe-state").start()
        return
    import importlib._bootstrap as imp
    import importlib._bootstrap_external as ext
    measurements={}
    items=[]
    def record(label,elapsed,used,ok=True):
        row=measurements.setdefault(label,[0,0.,0.,0])
        row[0]+=1
        row[1]+=elapsed
        row[2]+=used
        row[3]+=not ok
    def track(owner,key,category):
        concrete=getattr(owner,key)
        def timed(*args,**kw):
            t,c=time.monotonic(),time.process_time()
            ok=False
            try:
                result=concrete(*args,**kw)
                ok=True
                return result
            finally:
                sec=time.monotonic()-t
                delta=time.process_time()-c
                record(category,sec,delta,ok)
                if category=='module':
                    name=args[0]
                    items.append([name,t,sec,delta,ok])
                    if name in ('sqlalchemy.ext.asyncio','alembic','fastapi','asyncpg','app.main','app.core.config','app.services.control_center_prepare','app.database.session','redis','email_validator','faker','jose'):
                        emit(event="import",name=name,began=t,seconds=sec,cpu_s=delta,ok=ok,metrics=measurements)
                if category=='file':
                    record(('pyc' if str(args[-1]).endswith('.pyc') else 'source')+'_read',sec,delta,ok)
        setattr(owner,key,timed)
    track(imp,'_find_and_load','module')
    track(ext,'_path_stat','stat')
    track(ext.SourceFileLoader,'source_to_code','compile')
    track(ext.SourceFileLoader,'get_data','file')
    track(ext,'_compile_bytecode','decode')
    track(ext.FileFinder,'_fill_cache','directory')
    # Only when metadata has really been imported; don't pre-import it.
    base=imp._find_and_load
    def discover(name,*args,**kw):
        module=base(name,*args,**kw)
        if name=='importlib.metadata' and not getattr(module,'_qa',False) and hasattr(module,'entry_points'):
            module._qa=True
            for op in ('version','distribution','entry_points','distributions'):
                track(module,op,'metadata.'+op)
        if name=='server_control.backend_contract' and not getattr(module,'_qa',False) and hasattr(module,'audit_backend_capabilities'):
            module._qa=True
            for op in ('read_backend_configuration','audit_backend_capabilities'):
                track(module,op,op)
        if name=='sqlalchemy.dialects.postgresql.asyncpg' and not getattr(module,'_qa',False) and hasattr(module,'PGDialect_asyncpg'):
            module._qa=True
            cls=module.PGDialect_asyncpg
            old=cls.import_dbapi
            def measured(cls):
                t,c=time.monotonic(),time.process_time()
                try:return old()
                finally:record("configured_driver",time.monotonic()-t,time.process_time()-c)
            cls.import_dbapi=classmethod(measured)
        return module
    imp._find_and_load=discover
    def finish():
        emit(event="atexit",metrics=measurements,modules=sorted({r[0] for r in items}),
             slow=sorted(items,key=lambda r:-r[2])[:30],schema="inclusive; count/wall_s/process_cpu_s/errors. Nested import costs are NOT additive.")
    atexit.register(finish)
if os.getenv('S34_OBSERVE'):
    observe()
