"""Two real game clients play manually created 1v1 rooms on a disposable database.

Run from the repository root:
    .codex-venv/Scripts/python.exe -B -X utf8 Server/tests/manual_room_duel_acceptance.py --out <new folder>

Every step in the game is a mouse click. HTTP is used only to create the test
accounts and to prove that the server refuses foreign and busy heroes.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "Server/scripts"))
os.environ["ARENA_LOCAL_INSTANCE"] = "qaroom"
import arena_local_fixture as f
from arena_local_player import LocalPlayer, Refused
from arena_local_session import managed

GODOT = ROOT / ".codex-tools/godot-4.5-stable/Godot_v4.5-stable_win64.exe"
SCRIPT = "res://tests/manual_room_duel.gd"


class Client:
    def __init__(self, player, side, out, mode="one_v_one"):
        self.player, self.side, self.out, self.serial = player, side, out, 1
        folder = f.private / "clients" / player.alias
        folder.mkdir(parents=True, exist_ok=True)
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("PG", "ARENA_", "DATABASE_", "JWT_", "MVP_", "REDIS_", "STAGE"))}
        for key in ("APPDATA", "LOCALAPPDATA"):
            (folder / key).mkdir(exist_ok=True)
            env[key] = str(folder / key)
        config = folder / "loopback.json"
        config.write_text(json.dumps(dict(profile="custom", ip="127.0.0.1", http_port=player.port,
                                          ws_port=player.port, use_https=False)))
        env.update(ARENA_DEMO_CONFIG=str(config), ARENA_LOCAL_PORT=str(player.port),
                   ARENA_LOCAL_ACCOUNT=str(player.path), ARENA_LOCAL_MODE=mode,
                   ARENA_CAPTURE_DIR=str(out), ARENA_SIDE=side)
        self.process = subprocess.Popen(
            [str(GODOT), "--path", str(ROOT / "client"), "--windowed", "--resolution", "1366x768",
             "--rendering-method", "gl_compatibility", "--audio-driver", "Dummy", "--max-fps", "30",
             "--position", {"A": "40,40", "B": "160,90"}.get(side, "280,140"), "--log-file", str(out / f"{side}.log"),
             "--script", SCRIPT],
            cwd=ROOT / "client", stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, env=env)

    def send(self, what, **arguments):
        command = self.out / f"{self.side}-{self.serial}.cmd.json"
        answer = self.out / f"{self.side}-{self.serial}.ack.json"
        self.serial += 1
        part = command.with_suffix(".part")
        part.write_text(json.dumps(dict(do=what, **arguments)), encoding="utf-8")
        part.replace(command)
        deadline = time.monotonic() + 120
        while True:
            try:
                return json.loads(answer.read_text(encoding="utf-8"))
            except (FileNotFoundError, PermissionError):  # Not written yet, or Windows still holds it.
                if self.process.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError(f"client {self.side} stopped answering, exit={self.process.poll()}") from None
            time.sleep(.05)

    def state(self):
        return self.send("state")

    def click(self, name):
        result = self.send("click", name=name)
        assert result["ok"], (self.side, name, result)

    def row(self, name, **which):
        deadline = time.monotonic() + 30
        result = self.send("row", name=name, **which)
        while not result["ok"] and time.monotonic() < deadline:
            time.sleep(1)  # A fresh list may still be on its way.
            result = self.send("row", name=name, **which)
        assert result["ok"], (self.side, name, which, result)

    def shot(self, name):
        assert self.send("shot", file=f"{name}-{self.side}.png")["ok"]

    def until(self, label, test, seconds=60):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            state = self.state()
            if test(state):
                return state
            time.sleep(.3)
        self.shot("timeout")
        raise AssertionError(f"{self.side}: {label}: {json.dumps(state, ensure_ascii=False)[:3000]}")

    def lobby(self):
        """Room list with a fresh roster in which every hero is free again."""
        return self.until("lobby", lambda s: s.get("state") == "ROOM_LIST"
                          and len(s["lists"].get("QueueHeroList", [])) >= 2
                          and not s["CreateRoomBtn"]["disabled"], 120)

    def open_listed(self, room):
        def visible(state):
            return any(f"#{room} " in row[1] for row in state["lists"].get("RoomList", []))
        self.click("RefreshRoomsBtn")
        self.until(f"room {room} is listed", visible)
        self.row("RoomList", text=f"#{room} ")
        self.click("JoinRoomBtn")
        return self.until("guest entered", lambda s: s.get("state") == "ROOM_VIEW" and s["room"] == room)

    def choose(self, side, hero):
        """The board, not internal state, must show the choice after the click."""
        try:
            self.click(f"Roster_{side}_{hero}")
        except AssertionError as error:
            # The other player's real change may redraw the board once; repeated loss is a bug.
            assert "replaced while clicking" in str(error), error
            self.click(f"Roster_{side}_{hero}")
        state = self.until("choice is visible", lambda s: s["chips"][f"Roster_{side}_{hero}"]["text"].startswith("◇"), 10)
        assert not state["ReadyBtn"]["disabled"], state["ReadyBtn"]
        return state

    def finish(self, room):
        """Leave the automatic playback, see the result, return to the room list."""
        def ended(state):
            if state["scene"] == "CombatReplay":
                self.send("click", name="ExitReplayBtn")  # Not ready while loading: tried again.
            return state.get("state") == "RESULT_SCREEN" and state["result"] is not None
        state = self.until("result", ended, 900)
        assert state["room"] == room, state
        self.shot(f"result-{room}")
        self.click("BackToArenaBtn")
        self.lobby()
        return state["result"], state["ResultTitle"]["text"]


def release(player):
    """An interrupted earlier run may have left this test account in a room."""
    for room in player.request("/battle/room/participations")["items"]:
        if room["status"] == "waiting":
            player.request(f"/battle/room/{room['id']}/leave", {})
        elif (room.get("execution") or {}).get("state") == "RECOVERY_BLOCKED":
            # The server never resumes a battle frozen by older server code.
            player.request(f"/battle/room/{room['id']}/cancel-execution", {})
    deadline = time.monotonic() + 600
    while not all(hero["available_for_gameplay"] for hero in player.roster()):
        assert time.monotonic() < deadline, "an earlier battle never ended"
        time.sleep(3)


def refused(call, *statuses):
    try:
        call()
    except Refused as error:
        assert error.status in statuses, (error.status, error.reason)
        return error.status
    raise AssertionError("the server accepted a forbidden hero")


def own_only(state, side, player):
    mine = {f"Roster_{side}_{hero['id']}" for hero in player.roster()}
    assert {name for name in state["chips"] if name.startswith(f"Roster_{side}_")} == mine, state["chips"].keys()


def play(session, out, log):
    pid = session.history[-1]["api_pid"]
    LocalPlayer("Wind", pid).roster(5)  # Shift hero IDs away from player IDs.
    a, b, outsider = (LocalPlayer(alias, pid) for alias in ("Sun", "Rain", "Fog"))
    heroes = {player.uid: [hero["id"] for hero in player.roster(2)] for player in (a, b, outsider)}
    ah, bh = heroes[a.uid], heroes[b.uid]
    assert not {a.uid, b.uid} & {*ah, *bh}, "hero and player IDs must differ"
    log("players", heroes)
    release(a)
    release(b)
    time.sleep(61)  # The server allows five logins a minute; both clients still have to log in.
    first, second = Client(a, "A", out), Client(b, "B", out)
    try:
        first.lobby()
        second.lobby()

        # 1. The creator confirms first.
        first.row("QueueHeroList", meta=ah[0])
        first.click("CreateRoomBtn")
        room = first.until("created", lambda s: s.get("state") == "ROOM_VIEW" and s["room"] > 0)["room"]
        path = f"/battle/room/{room}"
        state = second.open_listed(room)
        own_only(state, "b", b)
        assert state["ReadyBtn"]["disabled"] and state["ReadyBtn"]["tip"]
        second.choose("b", bh[0])
        second.shot("1-chosen")
        second.choose("b", bh[1])
        second.choose("b", bh[0])
        body = lambda hero: dict(hero_ids=[hero], expected_owner_epochs={str(hero): 1})
        denied = [refused(lambda: b.request(path + "/heroes", body(ah[0])), 400),
                  refused(lambda: b.request(path + "/heroes", body(ah[1])), 400),
                  refused(lambda: outsider.request(path + "/heroes", body(heroes[outsider.uid][0])), 403)]
        log("foreign_heroes_refused", denied)
        second.click("ReadyBtn")
        results = [first.finish(room), second.finish(room)]
        assert results[0][0] == results[1][0], results
        log("creator_first", dict(room=room, results=results))

        # 2. Same processes. The guest holds one hero elsewhere and confirms first.
        first.click("CreateRoomBtn")
        room = first.until("draft", lambda s: s.get("state") == "ROOM_VIEW" and s["room"] > room)["room"]
        path = f"/battle/room/{room}"
        second.open_listed(room)
        busy = b.request("/battle/room/create", dict(body(bh[1]), mode="one_v_one"))["id"]
        # The guest's screen does not know yet: the server must refuse, and the game explain.
        second.choose("b", bh[1])
        second.click("ReadyBtn")
        state = second.until("reason is shown", lambda s: f"#{busy}" in s["chips"][f"Roster_b_{bh[1]}"]["text"], 20)
        assert state["feedback"] and state["team_b_hero_ids"] == [], state
        second.click(f"Roster_b_{bh[1]}")
        state = second.until("busy click explains", lambda s: f"#{busy}" in s["feedback"], 10)
        log("busy_hero", dict(text=state["feedback"], status=refused(lambda: b.request(path + "/heroes", body(bh[1])), 400, 409)))
        second.shot("2-busy")
        second.choose("b", bh[0])
        second.click("ReadyBtn")
        second.until("guest confirmed", lambda s: s["team_b_hero_ids"] == [bh[0]] and s["status"] == "waiting")
        first.until("creator sees the guest", lambda s: s["team_b_hero_ids"] == [bh[0]])
        second.shot("2-guest-first")
        first.choose("a", ah[1])
        first.shot("2-creator-second")
        first.click("ReadyBtn")
        results = [first.finish(room), second.finish(room)]
        assert results[0][0] == results[1][0], results
        log("guest_first", dict(room=room, results=results))
        b.request(f"/battle/room/{busy}/leave", {})

        # 3. Automatic matchmaking still pairs the same two clients.
        for client, hero in ((first, ah[0]), (second, bh[0])):
            client.row("QueueHeroList", meta=hero)
            client.click("FindBattleBtn")
            time.sleep(2)
        rooms = [row for row in a.request("/battle/room/participations")["items"]]
        room = (rooms or [a.request("/battle/room/latest-for-me")])[0]["id"]
        results = [first.finish(room), second.finish(room)]
        assert results[0][0] == results[1][0], results
        log("matchmaking", dict(room=room, results=results))
        for client in (first, second):
            client.send("quit")
            assert client.process.wait(60) == 0, client.side
    finally:
        (out / "abort").touch()
        for client in (first, second):
            if client.process.poll() is None:
                try:
                    client.process.wait(20)
                except subprocess.TimeoutExpired:
                    client.process.kill()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    out = parser.parse_args().out.resolve()
    out.mkdir(parents=True)
    report = {"status": "FAIL"}

    def log(name, value):
        report[name] = value
        (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print("[ManualRoomDuel]", name, json.dumps(value, ensure_ascii=False), flush=True)

    with managed() as session:
        play(session, out, log)
    log("status", "PASS")


if __name__ == "__main__":
    main()
