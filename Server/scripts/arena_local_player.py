"""Ordinary Arena HTTP client for locally generated test users only."""
import json,os,time,secrets,uuid,urllib.request,urllib.error,psutil
from pathlib import Path
import arena_local_fixture as f

class Refused(RuntimeError):
    def __init__(self,status,reason):
        self.status=status
        self.reason=reason
        super().__init__(f"HTTP {status}: {str(reason)[:180]}")

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args):return None

class LocalPlayer:
    def __init__(self,alias,expected_pid):
        f.verify()
        m=f.owned()
        assert alias in ('Sun','Rain','Wind','Fog','West','East','Red','Blue','Lake','Pine')
        self.url=f"http://127.0.0.1:{m['api']}"
        self.pid=expected_pid
        self.process=psutil.Process(expected_pid)
        self.created=self.process.create_time()
        self.port=m["api"]
        self.check_peer()
        self.http=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
        self.token=None
        self.alias=alias
        self.path=f.private/('player-'+alias+'.json')
        if not self.path.exists():
            nick=alias+secrets.token_hex(4)
            f.write(self.path,dict(nickname=nick,email=nick.lower()+'@example.com',password=secrets.token_urlsafe(27)))
        self.account=f.load(self.path)
        if 'id' not in self.account:
            result=self.request('/auth/register',self.account)
            self.account['id']=result['id']
            self.path.write_text(json.dumps(self.account))
        self.uid=self.account["id"]
        self.login()

    def check_peer(self):
        assert self.process.is_running() and self.process.create_time()==self.created
        assert self.process.cwd().lower()==str(f.server).lower()
        assert any(z.laddr.ip=='127.0.0.1' and z.laddr.port==self.port and z.status=="LISTEN" for z in self.process.net_connections("tcp"))

    def login(self):
        self.token=self.request('/auth/login',dict(login=self.account['email'],password=self.account['password']))['access_token']
        assert self.request('/auth/me')['id']==self.uid

    def request(self,path,payload=None,key=None):
        assert path.startswith('/') and not path.startswith('//')
        if not self.process.is_running():raise RuntimeError('Owned Arena API no longer running')
        headers={'Content-Type':'application/json'}
        if self.token:headers['Authorization']='Bearer '+self.token
        if key:headers['Idempotency-Key']=str(key)
        req=urllib.request.Request(self.url+path,data=None if payload is None else json.dumps(payload).encode('utf-8'),headers=headers)
        try:
            with self.http.open(req,timeout=40) as r:return json.loads(r.read() or b'null')
        except urllib.error.HTTPError as ex:
            try:detail=json.loads(ex.read()).get('detail')
            except Exception:detail=None
            if isinstance(detail,dict):detail=detail.get("code")
            elif isinstance(detail,list):detail=[(e.get('loc'),e.get('type')) for e in detail if isinstance(e,dict)]
            elif path.startswith('/auth'):detail='authentication refused'
            raise Refused(ex.code,detail) from None

    def _heroes(self):
        roster=self.request('/battle/arena-options').get("roster")
        return roster if isinstance(roster,list) else self.request("/heroes/")['items']

    def roster(self,count=1):
        actors=self._heroes()
        while len(actors)<count:
            self.request('/heroes/generate',dict(locale='uk',boost_amount=0),uuid.uuid4())
            updated=self._heroes()
            assert len(updated)>len(actors)
            actors=updated
        return sorted(actors,key=lambda a:a["id"])

    def team(self,mode,approach=None):
        actors=self.roster(5 if mode=="five_v_five" else 1)
        actors=actors[:5 if mode=="five_v_five" else 1]
        answer=dict(hero_ids=[a['id'] for a in actors],expected_owner_epochs={str(a['id']):a['owner_epoch'] for a in actors})
        if approach is not None:answer['arena_approach']=approach
        return answer

    def submit(self,actor,approach):
        return self.request('/battle/queue/submit',dict(hero_id=actor['id'],expected_owner_epoch=actor['owner_epoch'],
            operation_key=str(uuid.uuid4()),arena_approach=approach))

    def ready(self,rid):
        plan=self.request(f'/battle/room/{rid}/planning')
        return self.request(f'/battle/room/{rid}/ready',{'consent_token':plan['consent_token']},uuid.uuid4())
