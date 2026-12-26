"""Three real game clients write to each other privately on a disposable database.

Run from the repository root:
    .codex-venv/Scripts/python.exe -B -X utf8 Server/tests/private_chat_acceptance.py --out <new folder>

Buttons are clicked, messages are typed. HTTP only creates the test accounts and
reads what the server really stored. Client A is behind a relay that can drop
its connection. The windows ask for the keyboard: do not type while it runs.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "Server/scripts"), str(Path(__file__).resolve().parent)]
os.environ.setdefault("ARENA_LOCAL_INSTANCE", "qachat")
import arena_local_fixture as f  # Claims the instance before the shared scripts name theirs.
import manual_room_duel_acceptance as duel
from arena_local_player import LocalPlayer
from arena_local_session import managed
from session_loss_acceptance import Relay

duel.SCRIPT = "res://tests/private_chat_client.gd"
FIRST = "Привіт, це Соня! Ґава з'їла їжака 🔥 о 20:00?"


class Chat(duel.Client):
    def __init__(self, player, side, out, relay=None):
        real = player.port
        player.port = relay.port if relay else real
        try:
            super().__init__(player, side, out)
        finally:
            player.port = real
        self.name = player.account["nickname"]

    def send(self, what, **arguments):
        try:
            return super().send(what, **arguments)
        except PermissionError:  # Windows still holds the freshly renamed answer.
            time.sleep(.2)
            return json.loads((self.out / f"{self.side}-{self.serial - 1}.ack.json").read_text(encoding="utf-8"))

    def online(self):
        return self.until("chat is connected", lambda s: s["chat_connected"] and not s["loading"])

    def ok(self, what, **arguments):
        answer = self.send(what, **arguments)
        assert answer["ok"], (self.side, what, arguments, answer)
        return answer

    def write(self, text):
        # A peer drawing a new message may move the field once; typing starts after the click.
        self.until("can write", lambda s: s["chat_connected"] and not s["loading"] and s["editable"] and not s["pending"])
        assert self.ok("type", text=text, enter=True)["text"] in ("", text)

    def sees(self, text, seconds=20):
        return self.until("sees " + text, lambda s: text in s["chat"], seconds)

    def notice(self, name, text):
        return self.until(f"notice from {name}", lambda s: any(name in line and text in line for line in s["dock"]), 20)

    def page(self, route):
        self.click("CommandRoute" + route)
        self.until(route, lambda s: s["scene"] == route)

    def leave(self):
        self.send("quit")
        assert self.process.wait(60) == 0, self.side


def private_with(client, peer):
    client.ok("press", text="Загальний")
    client.until("author is visible", lambda s: peer in s["chat"])
    client.ok("author", name=peer)
    client.ok("pick", text="Написати приватно")
    client.until("private", lambda s: s["channel"] == "private" and s["chat_connected"] and not s["loading"])


def stored(player, other, text):
    rows = player.request(f"/chat/private-history?user_id={player.uid}&other_id={other.uid}&limit=200")
    return [row["text"] for row in rows].count(text)


def play(session, out, log):
    pid = session.history[-1]["api_pid"]
    players = a, b, c, d = [LocalPlayer(alias, pid) for alias in ("Sun", "Rain", "Fog", "West")]
    for player in players:  # Each run starts from strangers, whatever an earlier run left.
        assert not player.request("/chat/conversations")["items"], "use a fresh qachat instance"
    relay = Relay(a.port)
    time.sleep(61)  # Five logins a minute.
    A, B, C = Chat(a, "A", out, relay), Chat(b, "B", out), Chat(c, "C", out)
    clients = [A, B, C]
    try:
        for client in clients:
            client.online()
        for client in clients:
            client.write(f"Усім привіт від {client.side}")
        for client in clients:
            for other in clients:
                client.sees(f"Усім привіт від {other.side}")

        # 1. The first message needs consent. B is writing in the general chat.
        B.ok("type", text="недописане")
        private_with(A, B.name)
        A.write(FIRST)
        state = A.until("not delivered yet", lambda s: any(line.startswith("Ще не доставлено") for line in s["dock"]))
        assert FIRST in state["chat"] and not stored(a, b, FIRST), state["dock"]
        A.shot("1-request-sent")
        state = B.notice(A.name, "Привіт, це Соня!")
        assert state["channel"] == "general" and state["draft"] == "недописане", state
        B.shot("1-request-notice")
        B.ok("press", text=A.name)
        state = B.sees(FIRST)
        assert state["peer"] == a.uid and any("Прийняти" == line for line in state["dock"]), state["dock"]
        assert not [word for word in state["cut"] if word in ("Прийняти", "Відхилити", "Заблокувати")], state["cut"]
        B.shot("1-request-open")
        B.ok("press", text="Прийняти")
        B.until("reply is possible", lambda s: s["editable"] and "Прийняти" not in s["dock"] and s["chat"].count(FIRST) == 1)
        A.until("delivered", lambda s: s["chat"].count(FIRST) == 1 and not any(line.startswith("Ще не") for line in s["dock"]))
        B.write("Так, буду! 👍")
        A.sees("Так, буду! 👍")
        B.ok("focus")
        B.until("read", lambda s: s["unread"] == 0)
        B.ok("press", text="Загальний")
        state = B.until("draft is back", lambda s: s["channel"] == "general" and s["draft"] == "недописане")
        log("request_accepted_and_answered", True)

        # 2. B is in the general chat, on the arena and in the warehouse.
        for number, route in enumerate(("PlayerHub", "Arena", "Warehouse")):
            B.page(route)
            text = f"Лист {number}: {route} 🗡"
            A.write(text)
            state = B.notice(A.name, text)
            assert state["scene"] == route and state["channel"] == "general" and state["draft"] == "недописане", state
            time.sleep(4)
            assert B.state()["unread"] == 1 and b.request("/chat/inbox")["unread_count"] == 1
            B.shot(f"2-notice-{route}")
            B.ok("press", text=A.name)
            state = B.sees(text)
            assert state["peer"] == a.uid and state["editable"] and state["chat"].count(text) == 1, state
            B.ok("focus")
            B.until("read", lambda s: s["unread"] == 0 and "Приватний" in s["dock"])
            assert b.request("/chat/inbox")["unread_count"] == 0
            B.shot(f"2-open-{route}")
            B.write(f"Відповідь {number}")
            A.sees(f"Відповідь {number}")
            B.ok("press", text="Загальний")
            B.online()
        log("general_arena_warehouse", True)

        # The conversation is open, but the window is minimized: nobody has read it.
        B.ok("press", text="Приватний")
        B.until("last conversation", lambda s: s["peer"] == a.uid and not s["loading"])
        B.ok("minimize")
        A.write("Чи ти тут?")
        B.sees("Чи ти тут?")
        time.sleep(4)
        assert b.request("/chat/inbox")["unread_count"] == 1, "read in a minimized window"
        B.ok("focus")
        B.until("read", lambda s: s["unread"] == 0)
        assert b.request("/chat/inbox")["unread_count"] == 0
        log("minimized_window_stays_unread", True)
        B.ok("press", text="Загальний")
        B.online()

        # 3. The conversation is found through the private tab, and typing is not interrupted.
        B.ok("press", text="Приватний")
        B.until("last conversation", lambda s: s["peer"] == a.uid)
        B.ok("press", text="Приватний")
        state = B.until("list", lambda s: s["peer"] == 0 and any(line.startswith(A.name) for line in s["dock"]))
        B.shot("3-list")
        B.ok("press", text=A.name)
        B.online()
        B.ok("type", text="пишу далі")
        private_with(C, B.name)
        C.write("Привіт від третього")
        state = B.notice(C.name, "Привіт від третього")
        assert state["peer"] == a.uid and state["draft"] == "пишу далі", state
        B.shot("3-second-sender")

        # 4. Declined: neither side is told a message was delivered.
        B.ok("press", text=C.name)
        B.sees("Привіт від третього")
        B.ok("press", text="Відхилити")
        B.until("declined", lambda s: "Запит відхилено." in s["dock"] and not any(C.name in line for line in s["dock"]))
        state = C.until("not accepted", lambda s: any(line.startswith("Запит не прийнято") for line in s["dock"]))
        assert not stored(c, b, "Привіт від третього")
        C.shot("4-declined")
        C.write("Ще раз")
        state = C.until("refused", lambda s: any(line.startswith("Зараз цьому гравцеві") for line in s["dock"]))
        assert state["draft"] == "Ще раз", state
        log("declined", True)

        # 5. Blocked: A is the one who refuses this time.
        private_with(C, A.name)
        C.write("Впусти мене")
        A.notice(C.name, "Впусти мене")
        A.ok("press", text=C.name)
        A.sees("Впусти мене")
        A.ok("press", text="Заблокувати")
        A.until("blocked", lambda s: any("заблоковано" in line for line in s["dock"]))
        A.shot("5-blocked")
        C.until("not accepted", lambda s: any(line.startswith("Запит не прийнято") for line in s["dock"]))
        assert not stored(c, a, "Впусти мене")
        log("blocked", True)

        # 6. The third player saw none of it.
        C.ok("press", text="Приватний")
        state = C.state()
        for secret in (FIRST, "Так, буду!", "Лист 0", "Відповідь 0"):
            assert not any(secret in line for line in state["texts"] + state["dock"]), secret
        assert not c.request("/chat/conversations")["items"] and not c.request("/chat/inbox")["items"]
        for path in (f"/chat/private-history?user_id={a.uid}&other_id={b.uid}",):
            duel.refused(lambda: c.request(path), 403)
        log("third_player_sees_nothing", True)

        # 7. B is not in the game; the message waits for the next login.
        B.leave()
        private_with(A, B.name)
        A.write("Поки тебе не було 🌙")
        A.sees("Поки тебе не було 🌙")
        time.sleep(30)
        B = clients[1] = Chat(b, "B2", out)
        B.online()
        B.notice(A.name, "Поки тебе не було 🌙")
        B.shot("7-after-login")
        B.ok("press", text=A.name)
        state = B.sees("Поки тебе не було 🌙")
        assert FIRST in state["chat"] and "Відповідь 2" in state["chat"], "older messages are gone"
        B.ok("focus")
        B.until("read", lambda s: s["unread"] == 0)
        log("offline_delivery", True)

        # 8. The connection dies at different moments of sending.
        for number, delay in enumerate((0, .03, .08, .15, .3, .6)):
            text = f"Обрив {number} ⚡"
            A.until("ready", lambda s: s["chat_connected"] and not s["pending"] and not s["loading"])
            A.ok("type", text=text)
            start = time.monotonic()
            command = A.out / f"{A.side}-{A.serial}.cmd.json"
            answer = A.out / f"{A.side}-{A.serial}.ack.json"
            A.serial += 1
            command.with_suffix(".part").write_text(json.dumps(dict(do="press", text="Надіслати")), encoding="utf-8")
            command.with_suffix(".part").replace(command)
            time.sleep(delay)
            relay.off()
            while not answer.exists():
                time.sleep(.05)
            time.sleep(4)
            # A cut before the click switches the button off: then nothing was sent at all.
            tried = any(row["request"].startswith("POST /chat/contact-requests") for row in relay.since(start))
            offline = A.state()
            assert text in offline["draft"] or stored(b, a, text) == 1, ("lost", offline["draft"], offline["dock"])
            relay.on()
            state = A.until("connected again", lambda s: s["chat_connected"] and not s["loading"] and not s["pending"], 60)
            if state["draft"]:  # Kept for the player, who sends it again.
                told = any(line.startswith("Сервер не підтвердив") for line in state["dock"])
                assert state["draft"] == text and (told or not tried), (tried, state["dock"])
                A.ok("press", text="Надіслати")
            A.until("sent once", lambda s: s["chat"].count(text) == 1 and s["draft"] == "", 40)
            B.until("received once", lambda s: s["chat"].count(text) == 1, 40)
            assert stored(b, a, text) == 1
            log(f"cut_{int(delay * 1000)}ms", dict(tried=tried, kept_as_draft=bool(state["draft"]), offline=offline["dock"][-1]))
        A.shot("8-after-cuts")

        # 9. Another player signs in through the window of A.
        time.sleep(30)
        A.click("CommandLogout")
        A.until("login", lambda s: s["scene"] == "Login")
        assert A.send("login", account=str(d.path))["ok"]
        A.until("hub", lambda s: s["scene"] == "PlayerHub" and s["user"] == d.uid)
        A.online()
        A.ok("press", text="Приватний")
        time.sleep(5)
        state = A.state()
        for secret in (a.account["nickname"], B.name, C.name, "Обрив", "Поки тебе", FIRST):
            assert not any(secret in line for line in state["dock"]), (secret, state["dock"])
        A.shot("9-next-player")
        log("next_player_sees_nothing", True)
        for client in clients:
            client.leave()
        for client in ("A", "B", "B2", "C"):
            text = (out / f"{client}.log").read_text(encoding="utf-8", errors="replace")
            assert "SCRIPT ERROR" not in text, client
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
    out = parser.parse_args().out.resolve()
    out.mkdir(parents=True)
    report = {"status": "FAIL"}

    def log(name, value):
        report[name] = value
        (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print("[PrivateChat]", name, json.dumps(value, ensure_ascii=False), flush=True)

    with managed() as session:
        play(session, out, log)
    log("status", "PASS")


if __name__ == "__main__":
    main()
