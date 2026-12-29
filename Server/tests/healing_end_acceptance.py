"""One real game client keeps the Arena open while treatments end on the server.

Run from the repository root:
    .codex-venv/Scripts/python.exe -B -X utf8 Server/tests/healing_end_acceptance.py --out <new folder>

Nothing in the game wounds a hero yet, so the wounds are written into the disposable
database. No button is touched between the end of a treatment and the check: the
hero must become selectable in the open window by itself, also after a server restart.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
os.environ.setdefault("ARENA_LOCAL_INSTANCE", "qaheal")  # A new name for every run.
import arena_local_fixture as f  # Claims the instance before the shared script names its own.
import manual_room_duel_acceptance as duel
import psutil
from arena_local_player import LocalPlayer
from arena_local_session import managed

LATE = 10  # Seconds between the end of a treatment and the free hero in the window.


def sql(statement, *values):
    with f.sql_session("play", readonly=False) as (cursor, _):
        cursor.execute(statement, values)
        return cursor.fetchall() if cursor.description else None


def wound(hero, part):
    sql("""INSERT INTO hero_body_parts(hero_id,part_name,max_hp,current_hp,armor,status,updated_at)
           VALUES(%s,%s,100,50,0,'INJURED',timezone('utc',now()))
           ON CONFLICT (hero_id,part_name) DO UPDATE SET status='INJURED'""", hero, part)


def ends_in(order, seconds):
    sql("UPDATE hero_heal_orders SET completes_at=timezone('utc',now())+make_interval(secs=>%s) WHERE id=%s", seconds, order)
    return time.monotonic() + seconds


def locked(state):
    return {row[0]: row[2] for row in state["lists"].get("QueueHeroList", [])}


def balance(player):
    return [float(value) for value in sql("SELECT balance, reserved FROM users WHERE id=%s", player.uid)[0]]


def play(session, out, log):
    player = LocalPlayer("Sun", session.history[-1]["api_pid"])
    spare, single, double, restart, hurried = [hero["id"] for hero in player.roster(5)][:5]
    sql("UPDATE users SET balance=1000 WHERE id=%s", player.uid)
    orders = {}
    for hero, part in ((single, "head"), (double, "head"), (double, "left_leg"), (restart, "torso"), (hurried, "right_arm")):
        wound(hero, part)
        orders[hero, part] = player.request(f"/healing/{hero}/start", {"part_name": part})["order_id"]
    paid = 1000 - 50 - 50 - 30 - 50 - 30
    assert balance(player) == [paid, 0], balance(player)
    log("heroes", dict(spare=spare, single=single, double=double, restart=restart, hurried=hurried))

    end = ends_in(orders[single, "head"], 75)
    ends_in(orders[double, "left_leg"], 75)
    window = duel.Client(player, "A", out)
    try:
        state = window.lobby()
        assert time.monotonic() < end - 5, "the window opened too late for this check"
        assert locked(state) == {spare: False, single: True, double: True, restart: True, hurried: True}, state["lists"]
        window.shot("1-treated")

        # 1. The ordinary end. One of two wounds of another hero ends at the same time.
        window.until("the healed hero is free", lambda s: not locked(s)[single], 75 + LATE + 5)
        late = time.monotonic() - end
        assert 0 < late < LATE, late
        time.sleep(LATE)
        assert locked(window.state()) == {spare: False, single: False, double: True, restart: True, hurried: True}
        assert sql("SELECT part_name, status::text FROM hero_heal_orders WHERE hero_id=%s ORDER BY 1", double) == [
            ("head", "in_progress"), ("left_leg", "completed")]
        window.shot("2-one-is-free")
        log("ordinary", dict(seconds_after_the_end=round(late, 1)))

        # 2. Sped up for gold while this window stays open.
        receipt = player.request(f"/healing/orders/{orders[hurried, 'right_arm']}/speedup", {"hours": 1})
        start = time.monotonic()
        assert receipt["completed"] and receipt["charged_gold"] == 100, receipt
        assert balance(player) == [paid - 100, 0], balance(player)
        window.until("the hurried hero is free", lambda s: not locked(s)[hurried], 70)
        log("speedup", dict(seconds_until_visible=round(time.monotonic() - start, 1)))

        # 3. The server is killed; both remaining treatments end while it is down.
        server = psutil.Process(player.pid)
        workers = server.children(recursive=True)
        server.kill()
        psutil.wait_procs([server, *workers], 20)
        ends_in(orders[restart, "torso"], 1)
        ends_in(orders[double, "head"], 1)
        time.sleep(5)
        assert {row[0] for row in sql("SELECT status::text FROM hero_heal_orders WHERE hero_id=%s", restart)} == {"in_progress"}
        pid = session.click()
        start = time.monotonic()
        state = window.until("everyone is free after the restart", lambda s: locked(s) and not any(locked(s).values()), 90)
        assert set(locked(state)) == {spare, single, double, restart, hurried}
        window.shot("3-all-free")
        log("restart", dict(seconds_after_the_start=round(time.monotonic() - start, 1)))

        # Only now the player acts: the healed hero really goes to the queue.
        player.pid, player.process = pid, psutil.Process(pid)
        player.created = player.process.create_time()
        player.login()
        window.row("QueueHeroList", meta=double)
        window.click("FindBattleBtn")
        deadline = time.monotonic() + 30  # The list is locked at once; the server answers later.
        while {hero["id"]: hero["activity"] for hero in player.roster()}[double] != "queue":
            assert time.monotonic() < deadline, "the healed hero never reached the queue"
            time.sleep(.5)
        assert balance(player) == [paid - 100, 0], balance(player)
        assert sql("SELECT count(*) FROM hero_activity_reconciliation") == [(0,)]
        window.shot("4-searching")
        log("queue", "accepted")
        window.send("quit")
        assert window.process.wait(60) == 0
    finally:
        (out / "abort").touch()
        if window.process.poll() is None:
            try:
                window.process.wait(20)
            except subprocess.TimeoutExpired:
                window.process.kill()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    out = parser.parse_args().out.resolve()
    out.mkdir(parents=True)
    report = {"status": "FAIL"}

    def log(name, value):
        report[name] = value
        print(name, json.dumps(value, ensure_ascii=False), flush=True)

    try:
        with managed() as session:
            play(session, out, log)
        report["status"] = "PASS"
    finally:
        (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(report["status"], flush=True)


if __name__ == "__main__":
    main()
