"""One real game client loses HP in a battle, sees it, and gets it back.

Run from the repository root:
    .codex-venv/Scripts/python.exe -B -X utf8 Server/tests/hero_hp_acceptance.py --out <new folder>

The switch is on for the first server and off for the last one. HP before a battle is
written into the disposable database; HP after a battle comes only from the battle.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
os.environ.setdefault("ARENA_LOCAL_INSTANCE", "qahp")  # A new name for every run.
import arena_local_fixture as f  # Claims the instance before the shared script names its own.
import manual_room_duel_acceptance as duel
import psutil
from arena_local_player import LocalPlayer
from arena_local_session import managed

duel.SCRIPT = "res://tests/hero_hp_window.gd"
SWITCH = "HERO_HP_PERSISTENCE_ENABLED"
WORDS = {"en": ("HP {}%", "Not at full HP: ", "Restore full HP · {} gold", "HP is full", "Bets are closed: a hero in this battle"),
         "uk": ("Здоров’я {}%", "Неповне здоров’я: ", "Відновити все здоров’я · {} золота", "Здоров’я повне", "Ставки закрито: у цьому бою є герой"),
         "pl": ("PŻ {}%", "Niepełne PŻ: ", "Przywróć pełne PŻ · {} złota", "PŻ są pełne", "Zakłady zamknięte: w tej walce jest bohater")}


def sql(statement, *values):
    with f.sql_session("play", readonly=False) as (cursor, _):
        cursor.execute(statement, values)
        return cursor.fetchall() if cursor.description else None


def hurt(hero, percent):
    sql("UPDATE heroes SET battle_hp_ppm=%s, hp_marked_at=now() WHERE id=%s", percent * 10_000, hero)


def share(hero):
    """Whole percent now, computed apart from the server: a full hour from 0 to 100."""
    [(ppm, seconds)] = sql("SELECT battle_hp_ppm, extract(epoch FROM now()-hp_marked_at) FROM heroes WHERE id=%s", hero)
    return 100 if ppm is None else min(100, int(ppm / 10_000 + float(seconds) / 36))


def gold(player):
    return float(sql("SELECT balance FROM users WHERE id=%s", player.uid)[0][0])


def listed(state):
    return {row[0]: row[1] for row in state["lists"].get("QueueHeroList", [])}


def texts(window, *names):
    return window.send("texts", names=names)


def wait_text(window, name, test, seconds=30):
    deadline = time.monotonic() + seconds
    while True:
        shown = texts(window, name).get(name)
        if shown and test(shown):
            return shown
        assert time.monotonic() < deadline, (name, shown)
        time.sleep(.3)


def lobby(window, language):
    assert window.send("open", page="Arena", locale=language)["ok"]
    return window.lobby()


def create_by_api(player, hero, other, rival):
    epochs = lambda hid: {"hero_ids": [hid], "expected_owner_epochs": {str(hid): 1}}
    room = player.request("/battle/room/create", dict(epochs(hero), mode="one_v_one"))["id"]
    other.request(f"/battle/room/{room}/join", epochs(rival))
    return room


def free(player):
    deadline = time.monotonic() + 900
    while not all(hero["available_for_gameplay"] for hero in player.roster()):
        assert time.monotonic() < deadline, "the battle never ended"
        time.sleep(2)


def switched_on(session, out, log):
    sun, rain, fog = (LocalPlayer(alias, session.history[-1]["api_pid"]) for alias in ("Sun", "Rain", "Fog"))
    whole, weak = [hero["id"] for hero in sun.roster(2)][:2]
    [rival, *_], [other, *_] = [hero["id"] for hero in rain.roster(1)], [hero["id"] for hero in fog.roster(1)]
    names = {hero["id"]: hero["name"] for hero in sun.roster()}
    sql("UPDATE users SET balance=1000 WHERE id=%s", sun.uid)
    time.sleep(61)  # Five logins a minute.
    window = duel.Client(sun, "A", out)
    try:
        # 1. Three languages: the list, the warning, the closed bets, the medical centre.
        for language, (value, warning, price, full, closed) in WORDS.items():
            hurt(weak, 63)
            hurt(rival, 40)
            state = lobby(window, language)
            rows = listed(state)
            assert value.format(100) in rows[whole] and (value.format(63) in rows[weak] or value.format(64) in rows[weak]), rows
            window.row("QueueHeroList", meta=whole)
            assert "QueueHpWarning" not in texts(window, "QueueHpWarning")
            window.row("QueueHeroList", meta=weak)
            shown = wait_text(window, "QueueHpWarning", lambda t: t["text"].startswith(warning))
            assert names[weak] in shown["text"] and names[whole] not in shown["text"], shown
            window.shot(f"1-lobby-{language}")
            create_by_api(rain, rival, fog, other)
            window.click("ToggleBetting")
            deadline = time.monotonic() + 60
            while not (bets := window.send("bets"))["reason"].startswith(closed):
                assert time.monotonic() < deadline, bets
                time.sleep(.5)
            assert bets["disabled"]
            window.send("show", name="BetsClosedReason")
            window.shot(f"2-bets-{language}")
            assert window.send("open", page="Medical", locale=language)["ok"]
            assert window.send("hero", id=weak)["ok"]
            button = wait_text(window, "RestoreHPButton", lambda t: t["text"] != full and not t["disabled"])
            left = 100 - share(weak)
            assert button["text"] in (price.format(left), price.format(left + 1)), (button, left)
            assert texts(window, "MedicalHPRecovery")["MedicalHPRecovery"]["text"].startswith(value.format(100 - left)[:-3])
            window.shot(f"3-medical-{language}")
            free(rain)
        log("languages", list(WORDS))

        # 2. A battle started by clicks with 63 % of HP.
        hurt(weak, 63)
        sql("UPDATE heroes SET battle_hp_ppm=NULL, hp_marked_at=now() WHERE id=%s", rival)
        value, warning, *_ = WORDS["uk"]
        lobby(window, "uk")
        window.row("QueueHeroList", meta=weak)
        window.click("CreateRoomBtn")
        state = window.until("created", lambda s: s.get("state") == "ROOM_VIEW" and s["room"] > 0)
        room = state["room"]
        if weak not in [int(hero) for hero in state["team_a_hero_ids"] or []]:
            window.choose("a", weak)
        shown = wait_text(window, "BoardHpWarning", lambda t: t["text"].startswith(warning))
        window.shot("4-room-warning")
        rain.request(f"/battle/room/{room}/join", {"hero_ids": [rival], "expected_owner_epochs": {str(rival): 1}})
        if not state["team_a_hero_ids"]:
            window.click("ReadyBtn")
        result, title = window.finish(room)
        [(initial,)] = sql("SELECT payload->'initial_state'->'participants' FROM combat_execution_jobs WHERE room_id=%s", room)
        start = {p["hero_id"]: p["starting_hp"] / p["max_hp"] for p in initial}
        assert .62 < start[weak] < .67 and start[rival] == 1, start
        kept = {hero: sql("SELECT battle_hp_ppm FROM heroes WHERE id=%s", hero)[0][0] for hero in (weak, rival)}
        assert None not in kept.values() and min(kept.values()) >= 100_000, kept
        assert result not in ("a", "b") or kept[rival if result == "a" else weak] == 100_000, (result, kept)
        rows = listed(lobby(window, "uk"))
        now = share(weak)
        assert value.format(now) in rows[weak] or value.format(now - 1) in rows[weak], (rows, now)
        window.shot("5-after-battle")
        log("battle", dict(result=result, title=title, started_with=start, kept=kept))

        # 3. The server is killed; HP keeps returning and the open window shows it.
        before = sql("SELECT battle_hp_ppm, hp_marked_at FROM heroes ORDER BY id")
        server = psutil.Process(session.history[-1]["api_pid"])
        workers = server.children(recursive=True)
        server.kill()
        psutil.wait_procs([server, *workers], 20)
        time.sleep(30)
        pid = session.click()
        assert sql("SELECT battle_hp_ppm, hp_marked_at FROM heroes ORDER BY id") == before
        window.until("HP grew without a click", lambda s: any(value.format(p) in listed(s).get(weak, "") for p in range(now + 1, 101)), 150)
        window.shot("6-after-restart")
        log("restart", dict(percent_before=now, percent_after=share(weak)))

        # 4. Paid once, then nothing is left to buy.
        window.send("open", page="Medical", locale="uk")
        assert window.send("hero", id=weak)["ok"]
        wait_text(window, "RestoreHPButton", lambda t: "золота" in t["text"] and not t["disabled"])
        window.click("RestoreHPButton")
        question = window.send("answer", shot="7-question-A.png")
        assert question["ok"], question
        wait_text(window, "RestoreHPButton", lambda t: t["text"] == WORDS["uk"][3] and t["disabled"])
        paid = 1000 - gold(sun)
        assert 1 <= paid <= 90 and sql("SELECT battle_hp_ppm FROM heroes WHERE id=%s", weak) == [(None,)], paid
        assert sql("SELECT count(*) FROM wallet_postings WHERE debit_account=%s OR credit_account=%s", *[f"user:{sun.uid}"] * 2)[0][0] >= 1
        window.shot("8-restored")
        log("restored", dict(paid=paid, question=question["text"], message=texts(window, "MedicalStatus")))
        window.send("quit")
        assert window.process.wait(60) == 0
        hurt(weak, 20)  # Left behind for the server without the switch.
        return pid
    finally:
        stop(window, out)


def switched_off(session, out, log):
    sun, rain = (LocalPlayer(alias, session.history[-1]["api_pid"]) for alias in ("Sun", "Rain"))
    whole, weak = [hero["id"] for hero in sun.roster(2)][:2]
    before = gold(sun)
    time.sleep(61)
    (out / "off").mkdir()
    window = duel.Client(sun, "A", out / "off")
    try:
        rows = listed(lobby(window, "uk"))
        assert not any("%" in text for text in rows.values()), rows
        window.row("QueueHeroList", meta=weak)
        assert "QueueHpWarning" not in texts(window, "QueueHpWarning")
        window.shot("9-off-lobby")
        room = create_by_api(sun, weak, rain, rain.roster(1)[0]["id"])
        [(initial,)] = sql("SELECT payload->'initial_state'->'participants' FROM combat_execution_jobs WHERE room_id=%s", room)
        assert all(p["starting_hp"] == p["max_hp"] for p in initial), initial
        free(sun)
        assert sql("SELECT battle_hp_ppm FROM heroes WHERE id=%s", weak) == [(200_000,)]
        window.send("open", page="Medical", locale="uk")
        assert window.send("hero", id=weak)["ok"]
        button = wait_text(window, "RestoreHPButton", lambda t: not t["disabled"])
        assert button["text"] == "Відновити поточні HP" and "MedicalHPRecovery" not in texts(window, "MedicalHPRecovery"), button
        window.click("RestoreHPButton")
        assert window.send("answer")["ok"]
        wait_text(window, "MedicalStatus", lambda t: t["text"] == "Дію завершено.")
        assert gold(sun) == before
        window.shot("10-off-medical")
        log("switched_off", dict(gold=before))
        window.send("quit")
        assert window.process.wait(60) == 0
    finally:
        stop(window, out / "off")


def stop(window, out):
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
        print(name, json.dumps(value, ensure_ascii=False, default=str), flush=True)

    ordinary = f.configuration
    try:
        for line, part in ((SWITCH + "=true\n", switched_on), ("", switched_off)):
            # The switch is a line in the server's settings file, as for the owner.
            chosen = out / f"{part.__name__}.env"

            def configuration(key, line=line, chosen=chosen):
                env = ordinary(key)
                chosen.write_bytes(Path(env["ARENA_ENV_FILE"]).read_bytes() + b"\n" + line.encode())
                return env | {"ARENA_ENV_FILE": str(chosen)}
            f.configuration = configuration
            with managed() as session:
                part(session, out, log)
        report["status"] = "PASS"
    finally:
        (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        print(report["status"], flush=True)


if __name__ == "__main__":
    main()
