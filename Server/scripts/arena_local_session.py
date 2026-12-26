"""Managed test-only SCC lifecycle shared by the human demo and QA."""
from __future__ import annotations
from contextlib import contextmanager
import os,sys,time,json
import arena_local_fixture as f

class ArenaSession:
    def __init__(self,key='play',policy='arena_tactics_v1'):
        assert key in f.dbs and policy in ('legacy','arena_tactics_v1')
        self.key=key
        self.policy=policy
        self.controller=None
        self.pg=None
        self.history=[]
    def note(self,stage,**facts):
        r=dict(stage=stage,mono=time.monotonic(),**facts)
        self.history.append(r)
        if f.instance == "player":
            message = {
                "pg": "PostgreSQL: підтверджено ізольований кластер.",
                "database": "SCC: перевірка залежностей, схеми та запуск API…",
                "ready": "Сервер готовий. Підготовка локальних героїв…",
                "api_stop": "API завершив роботу.",
                "pg_stop": "Локальний кластер зупинено. Записи боїв збережено.",
            }.get(stage)
            if message:
                print(message, flush=True)
            log = f.work / "local-session.jsonl"
            with log.open("a", encoding="utf-8") as file:
                file.write(json.dumps(r, ensure_ascii=True) + "\n")
        else:
            print(json.dumps(r,ensure_ascii=True),flush=True)
    def start(self):
        from server_control.runtime import ControlRuntime
        self.pg=f.start_pg()
        self.note('pg',**self.pg)
        self.before=f.prepare_empty(self.key)
        self.note('database',**self.before)
        self.env=f.configuration(self.key)
        self.env['ARENA_TACTICAL_POLICY']=self.policy
        os.environ.clear()
        os.environ.update(self.env)
        self.controller=ControlRuntime(f.launcher)
        self.controller.directory=f.state
        self.controller.log_path=f.state/'arena-local.log'
        return self.click()
    def click(self,restart=False):
        ctl=self.controller
        before=f.prepare_empty(self.key)
        assert before['pid']==self.pg['pid'] and before['created']==self.pg['created']
        t=time.monotonic()
        result=ctl.start_action(restart=restart)()
        prep=result.get("preparation_state") or {}
        if not result.get('ok'):
            self.note('blocked',stage_name=prep.get("stage"),elapsed=time.monotonic()-t)
            raise RuntimeError(f.redact(str(ctl.error or result.get('message'))))
        ident=f.verify(self.key)
        assert ctl.config['port']==f.owned()['api'] and ctl.config['database']['name']==ident['database']
        assert ctl.config['host']==f.host and ctl.config['database']['port']==ident['port']
        assert ident['pid']==self.pg['pid']
        health=ctl._request('/health/ready',timeout=6)
        assert ctl.readiness_check(health)['ok']
        status=ctl._request('/control-center/status',token=True,timeout=6)
        assert status['ok']
        who=status['data']['identity']
        assert who['pid'] in ctl._owned_pids() and who['managed'] and ctl.owned
        assert status['data']['startup']['checks']['background_tasks']
        assert len(ctl.listeners(force=True))==1 and ctl.listeners()[0]['owned']
        assert self.env['ARENA_TRAINING_ENABLED']==self.env['ARENA_LEARNED_DODGE_ENABLED']=='false'
        self.note('ready',reused=result.get('reused',False),elapsed=time.monotonic()-t,api_pid=who['pid'],api_port=ctl.config['port'],
            db=ident['database'],revision=ident['rev'],http=health['status_code'],code=health['data']['code'],ready=health['data']['ready'],
            tasks=status['data']['startup']['tasks'],execution=status['data']['execution']['enabled'],
            migrations=prep.get("migrated_revisions",[]),backup=bool(prep.get('backup_path')),policy=self.policy)
        return who['pid']
    def close(self):
        if self.controller is not None and self.controller.owned:
            p=self.controller._process
            assert self.controller.stop()['ok'] and p.poll()==0
            self.note('api_stop',pid=p.pid,exit=p.returncode,free=f.free(f.owned()['api']))
        if self.pg:
            with f.sql_session() as (q,a):
                assert a==self.pg
            self.note("pg_stop",**f.stop_pg()['after'])

@contextmanager
def managed(key='play',policy='arena_tactics_v1'):
    with f.lock(f.server/'test-results'/(f.scope+'.lock')):
        s=ArenaSession(key,policy)
        try:
            s.start()
            yield s
        finally:s.close()
