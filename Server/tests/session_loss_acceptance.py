"""One real game client loses its login in the menu, in a room and in a battle.

Run from the repository root:
    .codex-venv/Scripts/python.exe -B -X utf8 Server/tests/session_loss_acceptance.py --out <new folder>

The client talks to a disposable server through a small relay. The relay counts
the 401 answers and can drop every connection. --measure only counts, so the
same script also describes a client that does not handle a lost login.
"""
import argparse
import json
import socket
import sys
import threading
import time
from pathlib import Path

from jose import jwt

sys.path.insert(0, str(Path(__file__).resolve().parent))
import manual_room_duel_acceptance as duel
from manual_room_duel_acceptance import Client, LocalPlayer, f, managed, release

duel.SCRIPT = "res://tests/session_loss_client.gd"
WINDOW = 24  # The old log counted 18 refusals in 24 seconds.


class Relay:
    """Loopback relay: one HTTP request or one WebSocket for each connection."""

    def __init__(self, target):
        self.target, self.rows, self.links, self.lock = target, [], set(), threading.Lock()
        self.port, self.listener = 0, None
        self.on()

    def on(self):
        listener = socket.socket()
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", self.port))
        listener.listen(64)
        self.port, self.listener = listener.getsockname()[1], listener
        threading.Thread(target=self.accept, args=(listener,), daemon=True).start()

    def off(self):
        self.listener.close()
        self.drop()

    def drop(self):
        with self.lock:
            links, self.links = self.links, set()
        for link in links:
            try:
                link.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def accept(self, listener):
        while True:
            try:
                peer, _ = listener.accept()
            except OSError:
                return
            threading.Thread(target=self.serve, args=(peer,), daemon=True).start()

    def serve(self, peer):
        try:
            server = socket.create_connection(("127.0.0.1", self.target), 5)
        except OSError:
            peer.close()
            return
        server.settimeout(None)
        with self.lock:
            self.links |= {peer, server}
        row = {"at": time.monotonic(), "status": 0, "request": ""}

        def pump(source, sink, first):
            try:
                while data := source.recv(65536):
                    if first:
                        first(data)
                        first = None
                    sink.sendall(data)
            except OSError:
                pass
            for end in (source, sink):
                try:
                    end.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

        def request(data):
            row["request"] = data.split(b"\r\n", 1)[0].decode().rsplit(" ", 1)[0].split("?")[0]
            with self.lock:
                self.rows.append(row)

        def status(data):
            row["status"] = int(data.split(b" ", 2)[1])

        back = threading.Thread(target=pump, args=(server, peer, status), daemon=True)
        back.start()
        pump(peer, server, request)
        back.join()
        with self.lock:
            self.links -= {peer, server}
        peer.close()
        server.close()

    def since(self, start):
        with self.lock:
            return [dict(row) for row in self.rows if row["at"] >= start]


def counted(rows):
    out = {}
    for row in rows:
        if row["status"] in (401, 403, 429):
            key = f"{row['status']} {row['request']}"
            out[key] = out.get(key, 0) + 1
    return {"requests": len(rows), "refused_401": sum(row["status"] == 401 for row in rows), "detail": out}


def token(player, kind, seconds, secret=None):
    secret = secret or f.load(f.private / "env.json")["secret"]
    return jwt.encode({"sub": str(player.uid), "role": "user", "exp": int(time.time()) + seconds, "type": kind,
                       **({"family": "test"} if kind == "refresh" else {})}, secret, algorithm="HS256")


class Watched(Client):
    def __init__(self, player, relay, out):
        self.relay = relay
        real, player.port = player.port, relay.port
        try:
            super().__init__(player, "A", out)
        finally:
            player.port = real

    def lose(self, *, renewable, seconds=-60):
        """The access token ends; without `renewable` the server knows neither token."""
        other = None if renewable else "another-signing-key-that-the-server-does-not-know"
        start = time.monotonic()
        self.send("tokens", access=token(self.player, "access", seconds if renewable else 3600, other),
                  refresh=token(self.player, "refresh", 3600, other))
        self.relay.drop()  # Sockets must return with the current token too.
        return start

    def measure(self, start):
        time.sleep(max(0, WINDOW - (time.monotonic() - start)))
        state = self.state()
        return dict(counted(self.relay.since(start)), scene=state["scene"], arena=state.get("state"),
                    signed_in=state["signed_in"], states=state["states"], message=state["login_message"], banner=state["banner"])

    def sign_in(self, player):
        self.until("login form", lambda s: s["scene"] == "Login")
        assert self.send("login", account=str(player.path))["ok"]
        self.until("hub", lambda s: s["scene"] == "PlayerHub" and s["user"] == player.uid)
        self.player = player


def lost(client, start, log, label, strict):
    seen = client.measure(start)
    log(label, seen)
    client.shot(label)
    if strict:
        assert seen["scene"] == "Login" and not seen["signed_in"] and seen["message"], seen
        assert seen["states"].count("sign_in_required") == 1 and not seen["banner"], seen
        quiet = [row for row in client.relay.since(start + 5) if row["request"] != "GET /server/status"]
        assert not quiet, quiet
    elif seen["scene"] != "Login":
        client.send("click", name="CommandLogout")  # An older client stays on the page.
        if client.state()["scene"] != "Login":
            client.send("leave_page")


def open_arena(client):
    client.click("CommandRouteArena")
    client.until("arena", lambda s: s["scene"] == "Arena")


def new_room(client, rooms):
    """The client opens a room by mouse; the rival answers over HTTP."""
    if client.state().get("state") == "MODE_SELECTION":
        client.click("OneVsOneBtn")
    client.lobby()
    client.row("QueueHeroList", meta=next(hero["id"] for hero in client.player.roster() if hero["available_for_gameplay"]))
    client.click("CreateRoomBtn")
    room = client.until("created", lambda s: s.get("state") == "ROOM_VIEW" and s["room"] > 0 and s["room"] not in rooms)["room"]
    rooms.add(room)
    return room


def play(session, out, log, strict):
    pid = session.history[-1]["api_pid"]
    LocalPlayer("Wind", pid).roster(3)
    owner, rival = LocalPlayer("Sun", pid), LocalPlayer("Rain", pid)
    names = {}
    for player in (owner, rival):
        player.token = token(player, "access", 6 * 3600)
        release(player)
        names[player.uid] = {hero["name"] for hero in player.roster(3)}
    rooms = set()
    relay = Relay(owner.port)
    time.sleep(61)  # Five logins a minute.
    client = Watched(owner, relay, out)
    try:
        client.lobby()
        normal = time.monotonic()
        log("normal_24s", client.measure(normal))
        client.click("CommandRoutePlayerHub")
        client.until("hub", lambda s: s["scene"] == "PlayerHub")
        time.sleep(3)

        # 1. The access token ends, the login itself is still valid.
        log("menu_renewed", client.measure(client.lose(renewable=True)))
        open_arena(client)
        room = new_room(client, rooms)
        time.sleep(3)
        log("room_renewed", client.measure(client.lose(renewable=True)))
        state = client.state()
        assert state["scene"] == "Arena" and state["room"] == room and state["signed_in"], state

        # 2. The server refuses both tokens.
        lost(client, client.lose(renewable=False), log, "room_lost", strict)
        client.sign_in(owner)
        open_arena(client)
        client.until("resume is offered", lambda s: s["resume"])
        client.click("ArenaResumeBtn")
        client.until("back in the room", lambda s: s.get("state") == "ROOM_VIEW" and s["room"] == room)
        log("room_returned", room)

        rival.request(f"/battle/room/{room}/join", {})
        # The rival's own result rightly names the opponent; everything else stays private.
        fought = rival.request(f"/battle/room/{room}")["team_a_hero_ids"]
        names[owner.uid] -= {hero["name"] for hero in owner.roster() if hero["id"] in fought}
        rival.request(f"/battle/room/{room}/heroes", rival.team("one_v_one"))
        client.until("battle", lambda s: s["scene"] == "CombatReplay" or s.get("state") == "MATCH_IN_PROGRESS", 120)
        client.shot("battle")
        lost(client, client.lose(renewable=False), log, "battle_lost", strict)
        client.sign_in(owner)
        open_arena(client)
        client.until("the battle is offered", lambda s: s["resume"], 120)
        client.click("ArenaResumeBtn")
        client.until("back in the battle", lambda s: s["scene"] == "CombatReplay" or s.get("room") == room, 120)
        log("battle_returned", client.finish(room))

        client.click("CommandRoutePlayerHub")
        client.until("hub", lambda s: s["scene"] == "PlayerHub")
        time.sleep(2)
        lost(client, client.lose(renewable=False), log, "menu_lost", strict)
        if not strict:
            return
        more(client, session, owner, rival, names, rooms, log)
    finally:
        log("all_401", counted(relay.since(0)))
        if client.process.poll() is None:
            try:
                client.send("quit")
                client.process.wait(60)
            except Exception:
                client.process.kill()


def more(client, session, owner, rival, names, rooms, log):
    # 3. Another player signs in through the same window, then signs out by hand.
    time.sleep(40)
    client.sign_in(rival)
    foreign = names[owner.uid] - names[rival.uid] | {owner.account["nickname"], owner.account["email"]}
    for route in ("PlayerHub", "Hero", "Arena"):
        client.click("CommandRoute" + route)
        state = client.until(route, lambda s: s["scene"] == route)
        time.sleep(4)
        state = client.state()
        shown = [value for value in foreign if any(value in text for text in state["texts"])]
        assert not shown and all(hero["name"] in names[rival.uid] for hero in state["heroes"]), (route, shown)
        client.shot("other-player-" + route)
    log("other_player_sees_nothing_foreign", sorted(foreign - {owner.account["email"]}))
    start, earlier = time.monotonic(), client.state()["states"]
    client.click("CommandLogout")
    seen = client.measure(start)
    log("signed_out_by_hand", seen)
    assert seen["scene"] == "Login" and not seen["message"] and not seen["banner"] and seen["states"] == earlier, seen

    # 4. The server is really stopped for a minute; the login stays valid.
    client.sign_in(owner)
    open_arena(client)
    room = new_room(client, rooms)
    time.sleep(3)
    for label, ended in (("server_off", False), ("server_off_and_token_ended", True)):
        client.send("tokens", access=token(owner, "access", 20 if ended else 3600), refresh=token(owner, "refresh", 3600))
        start = time.monotonic()
        client.relay.off()
        assert session.controller.stop()["ok"]
        time.sleep(max(0, 60 - (time.monotonic() - start)))
        state = client.state()
        assert state["signed_in"] and state["scene"] == "Arena" and state["room"] == room, state
        client.shot(label)
        session.click()
        client.relay.on()
        back = time.monotonic()
        state = client.until("restored", lambda s: s["signed_in"] and not s["banner"] and s["room_socket"]
                             and s["chat_connected"] and s["status"] == "waiting", 90)
        log(label, dict(counted(client.relay.since(back)), seconds_to_restore=round(time.monotonic() - back, 1),
                        states=client.state()["states"]))
        assert state["scene"] == "Arena" and state["room"] == room, state
        time.sleep(5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--measure", action="store_true", help="count only; do not require the new behaviour")
    arguments = parser.parse_args()
    out = arguments.out.resolve()
    out.mkdir(parents=True)
    report = {"status": "FAIL"}

    def log(name, value):
        report[name] = value
        (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print("[SessionLoss]", name, json.dumps(value, ensure_ascii=False), flush=True)

    with managed() as session:
        play(session, out, log, not arguments.measure)
    log("status", "MEASURED" if arguments.measure else "PASS")


if __name__ == "__main__":
    main()
