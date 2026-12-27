"""Two real game clients keep playing while the server is restarted under them.

Run from the repository root:
    .codex-venv/Scripts/python.exe -B -X utf8 Server/tests/battle_restart_acceptance.py --out <new folder>

The server is stopped normally or killed while a duel is computed, and killed while
both players watch one, then started again. Neither game window is restarted.
"--steps version" replaces the killed server with another version: an extra file in
Server/app, removed at the end. Do not use that step beside a server running from
the same folder, because its unfinished battles would be cancelled too.
"""
import argparse
import json
import subprocess
import time
from pathlib import Path

import manual_room_duel_acceptance as duel
import arena_local_fixture as f
import psutil
from arena_local_player import LocalPlayer
from arena_local_session import managed

OTHER_VERSION = duel.ROOT / "Server/app/zz_other_version_probe.json"
STEPS = ("graceful", "crash", "watching", "version")


def query(sql, *values):
    with f.sql_session("play") as (cursor, _):
        cursor.execute(sql, values)
        return cursor.fetchall()


def job(room):
    return query("SELECT state, last_error, attempt_count FROM combat_execution_jobs WHERE room_id=%s", room)[0]


def account(player):
    heroes = {hero["id"]: hero["available_for_gameplay"] for hero in player.roster()}
    return dict(money=[str(v) for v in query("SELECT balance, reserved FROM users WHERE id=%s", player.uid)[0]],
                heroes=heroes)


def stop_and_start(session, how, players):
    if how == "graceful":
        pid = session.click(restart=True)
    else:
        # A normal stop may let a short battle finish first, so "version" kills too.
        server = psutil.Process(players[0].pid)
        workers = server.children(recursive=True)
        server.kill()
        psutil.wait_procs([server, *workers], 20)
        assert not any(worker.is_running() for worker in workers), "a battle worker outlived its server"
        if how == "version":
            OTHER_VERSION.write_text(json.dumps({"build": time.time()}), encoding="utf-8")
        pid = session.click()
    for player in players:
        player.pid, player.process = pid, psutil.Process(pid)
        player.created = player.process.create_time()
        player.login()


def interrupted(client, room):
    """The result page of a battle without a winner, then the room list again."""
    state = client.until("cancelled battle is explained", lambda s: s.get("state") == "RESULT_SCREEN"
                         and s["room"] == room and "BattleResultSummary" in s, 300)
    client.shot(f"cancelled-{room}")
    client.click("BackToArenaBtn")
    client.lobby()
    return state["result"], state["ResultTitle"]["text"], state["BattleResultSummary"]["text"]


def play(session, out, log, steps):
    pid = session.history[-1]["api_pid"]
    LocalPlayer("Wind", pid).roster(5)  # Shift hero IDs away from player IDs.
    players = a, b = [LocalPlayer(alias, pid) for alias in ("Sun", "Rain")]
    ah, bh = ([hero["id"] for hero in player.roster(2)][0] for player in players)
    duel.release(a)
    duel.release(b)
    time.sleep(61)  # The server allows five logins a minute; both clients still have to log in.
    first, second = clients = duel.Client(a, "A", out), duel.Client(b, "B", out)
    try:
        for client in clients:
            client.lobby()
        room = 0
        for how in (*steps, None):
            before = [account(player) for player in players]
            assert all(all(side["heroes"].values()) for side in before), before
            first.row("QueueHeroList", meta=ah)
            first.click("CreateRoomBtn")
            room = first.until("created", lambda s: s.get("state") == "ROOM_VIEW" and s["room"] > room)["room"]
            second.open_listed(room)
            second.choose("b", bh)
            second.click("ReadyBtn")
            if how == "watching":
                for client in clients:
                    client.until("the battle is shown", lambda s: s["scene"] == "CombatReplay", 300)
            elif how:
                deadline = time.monotonic() + 120
                while not query("SELECT 1 FROM combat_execution_jobs WHERE room_id=%s", room) or job(room)[0] != "RUNNING":
                    assert time.monotonic() < deadline, "the battle never started"
                    time.sleep(.1)
            if how:
                interrupted_at = job(room)
                stop_and_start(session, how, players)
                for client in clients:
                    client.shot(f"{how}-server-is-back")
            if how == "version":
                results = [interrupted(client, room) for client in clients]
                assert results[0] == results[1] and results[0][0] is None, results
                assert job(room)[:2] == ("TECHNICAL_CANCELLED", "EXECUTION_SOURCE_MISMATCH")
            else:
                results = [client.finish(room) for client in clients]
                assert results[0][0] == results[1][0] and results[0][0], results
                assert job(room)[0] == "COMPLETED"
            after = [account(player) for player in players]
            assert after == before, (before, after)  # A 1v1 has no coin reward; heroes are free again.
            log(how or "ordinary", dict(room=room, results=results, interrupted_at=how and interrupted_at,
                                        job=job(room), before=before, after=after))
        for client in clients:
            client.send("quit")
            assert client.process.wait(60) == 0, client.side
    finally:
        (out / "abort").touch()
        for client in clients:
            if client.process.poll() is None:
                try:
                    client.process.wait(20)
                except subprocess.TimeoutExpired:
                    client.process.kill()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--steps", nargs="+", choices=STEPS, default=STEPS[:3])
    arguments = parser.parse_args()
    out = arguments.out.resolve()
    out.mkdir(parents=True)
    report = {"status": "FAIL"}

    def log(name, value):
        report[name] = value
        (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        print("[BattleRestart]", name, json.dumps(value, ensure_ascii=False, default=str), flush=True)

    assert not OTHER_VERSION.exists()
    try:
        with managed() as session:
            play(session, out, log, arguments.steps)
    finally:
        OTHER_VERSION.unlink(missing_ok=True)
    log("status", "PASS")


if __name__ == "__main__":
    main()
