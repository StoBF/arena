"""Local Arena play: one human + an ordinary remote-protocol opponent on loopback."""
import argparse, json, os, subprocess, sys, time
from urllib.error import URLError
from pathlib import Path
ROOT=Path(__file__).resolve().parent
PY=ROOT/'.codex-venv/Scripts/python.exe'
if __name__=='__main__' and Path(sys.executable).resolve()!=PY:
    if not PY.is_file():raise SystemExit("Missing project .codex-venv/Scripts/python.exe")
    raise SystemExit(subprocess.call([PY,'-B','-X','utf8',__file__,*sys.argv[1:]],cwd=ROOT))
sys.path.insert(0,str(ROOT/'Server/scripts'))
if __name__=='__main__':os.environ['ARENA_LOCAL_INSTANCE']='player'
import arena_local_fixture as f
from arena_local_session import managed
from arena_local_player import LocalPlayer,Refused

GODOT=ROOT/'.codex-tools/godot-4.5-stable/Godot_v4.5-stable_win64.exe'
MODES={'duel':'one_v_one','team':'five_v_five'}

def launch(player,mode,size='1366x768',*,automation=None,extra=None):
    assert mode in MODES.values()
    player.check_peer()
    f.verify()
    m=f.owned()
    assert player.port==m['api']
    folder=f.private/'clients'/player.alias
    folder.mkdir(parents=True,exist_ok=True)
    env={k:v for k,v in os.environ.items() if not k.startswith(('PG','ARENA_','DATABASE_','JWT_','MVP_','REDIS_','STAGE'))}
    for key in ('APPDATA','LOCALAPPDATA'):
        (folder/key).mkdir(exist_ok=True)
        env[key]=str(folder/key)
    config=folder/'loopback.json'
    config.write_text(json.dumps(dict(profile='custom',ip='127.0.0.1',http_port=player.port,ws_port=player.port,use_https=False)))
    env.update(ARENA_DEMO_CONFIG=str(config),ARENA_LOCAL_PORT=str(player.port),
               ARENA_LOCAL_ACCOUNT=str(player.path),ARENA_LOCAL_MODE=mode)
    script='local_arena_player.gd'
    if automation is None:
        env['ARENA_LOCAL_CLOSE_MARKER']=str(f.private/'close-player')
    args=[str(GODOT),'--path',str(ROOT/'client'),'--windowed','--resolution',size,'--rendering-method','gl_compatibility']
    if automation is not None:
        assert f.instance!='player' and automation=='playable_arena_acceptance.gd'
        script=automation
        env.update(extra or {})
        args+=['--audio-driver','Dummy','--max-fps','30','--position','40,40' if env.get("ARENA_SIDE")=="A" else "120,68"]
    log=folder/('godot-'+str(time.time_ns())+'.log')
    p=subprocess.Popen([*args,'--log-file',str(log),'--script','res://tests/'+script],cwd=ROOT/'client',
        stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=env)
    p.arena_log=log
    return p

def participants(session,mode,names=('Sun','Rain')):
    first,second=[LocalPlayer(alias,session.history[-1]['api_pid']) for alias in names]
    options=first.request('/battle/arena-options')
    if not options['enabled'] or not all(k in options['approaches'] for k in ('pressure','protect')):
        raise RuntimeError("The installed Arena policy is not available")
    count=5 if mode=='five_v_five' else 2
    for player in [first,second]:player.roster(count)
    return first,second

class Opponent:
    """Respond only to this test pair. Never create demand in an empty queue."""
    def __init__(self,player,other,mode):
        self.player,self.other,self.mode=player,other,mode
        self.queue_id=None
    def step(self):
        uid,bot=self.player.uid,self.other
        if self.mode=='one_v_one':
            tickets=bot.request('/battle/queue')
            people={r["player_id"] for r in tickets}
            if people=={uid}:
                candidates=[h for h in bot.roster() if h.get('available_for_gameplay')]
                if candidates:
                    r=bot.submit(candidates[0],"protect")
                    self.queue_id=r.get('queue_id') if not r.get('matched_room_id') else None
                    print('Суперник долучився до пошуку.',flush=True)
            elif self.queue_id and people=={bot.uid}:
                bot.request('/battle/queue/cancel',dict(queue_id=self.queue_id))
                self.queue_id=None
        for room in bot.request('/battle/room/?mode='+self.mode)['items']:
            rid=room["id"]
            if room.get("team_a_ids")!=[uid] or room["mode"]!=self.mode:continue
            if room['status']=='waiting' and not room.get('team_b_ids') and room.get('team_a_hero_ids'):
                bot.request(f'/battle/room/{rid}/join',bot.team(self.mode,'protect'))
                print("Суперник долучився до кімнати",rid,flush=True)
            elif (self.mode=='five_v_five' and room['status']=='planning' and room.get('team_b_ids')==[bot.uid]
                  and bot.uid not in (room.get("ready_b") or []) and len(room.get('team_a_hero_ids') or [])==5):
                bot.ready(rid)
                print("Суперник готовий. Кімната",rid,flush=True)
    def watch(self,process):
        while process.poll() is None:
            try:self.step()
            except Refused as e:
                if e.status==401:self.other.login()
                elif e.status not in (409,404):print(str(e),flush=True)
            except (TimeoutError, URLError, ConnectionError):
                # Observe the authoritative ticket/room on the next pass.
                # A lost response must not trigger a blind repeat of a POST.
                if not self.other.process.is_running():
                    raise RuntimeError("Тестовий сервер завершив роботу.")
                print("Уточнюємо стан кімнати…", flush=True)
            time.sleep(2.0)

def request_close():
    """Only notify our own running player; never signal an arbitrary PID."""
    import psutil
    f.owned()
    ticket = f.private / 'player-window.json'
    if not ticket.is_file():
        print('Локальне вікно не запущено.')
        return
    window = f.load(ticket)
    process = psutil.Process(window['pid'])
    if (process.create_time() != window['created'] or Path(process.exe()).resolve() != GODOT.resolve()
            or 'res://tests/local_arena_player.gd' not in process.cmdline()):
        raise RuntimeError('Не підтверджено власне вікно. Процес не змінено.')
    (f.private/'close-player').touch()
    print('Надіслано запит на штатне завершення гри.')


def run(mode):
    if not GODOT.is_file():
        raise RuntimeError("Не знайдено Godot 4.5 у .codex-tools/godot-4.5-stable")
    print("Arena • локальний тест. Очікуйте готовності PostgreSQL, API та гравців…",flush=True)
    with managed() as session:
        player,opponent=participants(session,mode)
        responder=Opponent(player,opponent,mode)
        print("1v1: оберіть героя та знайдіть суперника." if mode=="one_v_one" else
              "5v5: оберіть п’ятьох, створіть кімнату, підтвердьте готовність.",flush=True)
        print("Для завершення закрийте вікно гри.",flush=True)
        import psutil
        ticket = f.private / 'player-window.json'
        stop = f.private / 'close-player'
        stop.unlink(missing_ok=True)
        process=launch(player,mode)
        try:
            ticket.write_text(json.dumps(dict(pid=process.pid,created=psutil.Process(process.pid).create_time())))
            responder.watch(process)
        except KeyboardInterrupt:
            stop.touch()
        finally:
            if process.poll() is None:
                stop.touch()
            process.wait()
            ticket.unlink(missing_ok=True)
            stop.unlink(missing_ok=True)
        if process.returncode:raise RuntimeError("Godot exited with code "+str(process.returncode))

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('scenario',choices=[*MODES, 'stop'],default='duel',nargs='?')
    try:
        choice = parser.parse_args().scenario
        if choice == 'stop':
            request_close()
        else:
            run(MODES[choice])
    except Exception as e:raise SystemExit(f.redact(str(e))[:740]) from None
