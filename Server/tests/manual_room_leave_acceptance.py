"""Real game clients: a guest leaves a manual room and the room stays open.

Run from the repository root:
    .codex-venv/Scripts/python.exe -B -X utf8 Server/tests/manual_room_leave_acceptance.py --out <new folder>

Three players use three game windows and only mouse events. HTTP is used to
create test accounts, to read the server's truth, and to send requests a
delayed network would deliver: a late leave and a leave racing a confirmation.
"""
import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from manual_room_duel_acceptance import Client, LocalPlayer, Refused, managed, release


def free(player, *heroes):
    known = {hero["id"]: hero for hero in player.roster()}
    return all(known[hero]["available_for_gameplay"] for hero in heroes)


def answer(call):
    try:
        return 200, call()
    except Refused as error:
        return error.status, error.reason


def truth(player, room):
    return player.request(f"/battle/room/{room}")


def still_open(host, room, heroes, log, label):
    """The host keeps the same room, number and heroes and sees an empty seat."""
    state = host.until(label, lambda s: s.get("state") != "ROOM_VIEW" or s["team_b_ids"] == [], 30)
    host.shot(label)
    seen = {key: state.get(key) for key in ("state", "room", "status", "team_a_hero_ids", "team_b_ids",
                                            "team_b_hero_ids", "ready_a", "ready_b", "feedback")}
    log(label, dict(client=seen, server={key: value for key, value in truth(host.player, room).items()
                                       if key in ("id", "status", "team_a_ids", "team_b_ids", "team_a_hero_ids", "ready_a")}))
    assert state["state"] == "ROOM_VIEW" and state["room"] == room, seen
    assert state["status"] == "waiting" and state["team_a_hero_ids"] == heroes, seen
    assert not state["ready_a"] and not state["ready_b"] and str(room) in state["feedback"], seen


def left(guest, room):
    state = guest.until("guest is in the lobby", lambda s: s.get("state") == "ROOM_LIST", 30)
    assert str(room) in state["feedback"], state["feedback"]
    guest.lobby()


def create(host, hero=None):
    if hero is not None:
        host.row("QueueHeroList", meta=hero)
    host.click("CreateRoomBtn")
    return host.until("created", lambda s: s.get("state") == "ROOM_VIEW" and s["room"] > 0)["room"]


def duels(first, second, third, heroes, log):
    a, b, c = first.player, second.player, third.player
    ah, bh, ch = (heroes[player.uid] for player in (a, b, c))
    for client in (first, second, third):
        client.lobby()

    # 1. The guest leaves before choosing, then after choosing a hero.
    room = create(first, ah[0])
    second.open_listed(room)
    first.until("host sees the guest", lambda s: s["team_b_ids"] == [b.uid])
    late = truth(b, room).get("seat_version")
    second.click("LeaveRoomBtn")
    still_open(first, room, [ah[0]], log, "1-left-before-choice")
    left(second, room)
    second.open_listed(room)  # The same guest returns to the same room.
    second.choose("b", bh[0])
    # A leave of the first visit arrives only now: the returned guest must stay.
    log("late_leave_of_returned_guest", answer(lambda: b.request(f"/battle/room/{room}/leave", {"seat_version": late})))
    assert truth(b, room)["team_b_ids"] == [b.uid]
    second.click("LeaveRoomBtn")
    still_open(first, room, [ah[0]], log, "1-left-after-choice")
    left(second, room)
    assert free(b, *bh) and not free(a, ah[0])

    # 2. A third player finds the same room. Every late leave of the old guest is harmless.
    third.open_listed(room)
    log("late_leave_with_new_guest", [answer(lambda: b.request(f"/battle/room/{room}/leave", body))
                                      for body in ({"seat_version": late}, {})])
    assert truth(c, room)["team_b_ids"] == [c.uid]
    third.choose("b", ch[0])
    third.click("ReadyBtn")
    results = [first.finish(room), third.finish(room)]
    assert results[0][0] == results[1][0], results
    log("third_player_battle", dict(room=room, results=results))

    # 3. The guest confirms first and leaves: the confirmed hero is free again.
    for client in (first, second):
        client.lobby()
    first.click("CreateRoomBtn")
    room = first.until("draft", lambda s: s.get("state") == "ROOM_VIEW" and s["room"] > room)["room"]
    second.open_listed(room)
    second.choose("b", bh[1])
    second.click("ReadyBtn")
    first.until("host sees the confirmed hero", lambda s: s["team_b_hero_ids"] == [bh[1]])
    assert not free(b, bh[1])
    second.until("guest sees it too", lambda s: s["team_b_hero_ids"] == [bh[1]] and not s["LeaveRoomBtn"]["disabled"])
    second.click("LeaveRoomBtn")
    kept = truth(a, room)["team_a_hero_ids"]
    still_open(first, room, kept, log, "3-left-after-confirmation")
    left(second, room)
    assert free(b, *bh)

    # 4. The host leaves: the existing rule cancels the room and both are told why.
    second.open_listed(room)
    first.until("host sees the guest again", lambda s: s["team_b_ids"] == [b.uid])
    first.click("LeaveRoomBtn")
    told = [client.until("told why", lambda s: s.get("state") == "ROOM_LIST" and str(room) in s["feedback"], 30)["feedback"]
            for client in (first, second)]
    for client in (first, second):
        client.shot("4-host-left")
    assert truth(b, room)["status"] == "cancelled" and told[0] != told[1], told
    log("host_left", told)

    # 5. Leaving and confirming at the same moment against the live server.
    outcomes = []
    for number in range(8):
        room = a.request("/battle/room/create", dict(a.team("one_v_one"), mode="one_v_one"))["id"]
        seat = b.request(f"/battle/room/{room}/join", {})["seat_version"]
        chosen = b.team("one_v_one")
        with ThreadPoolExecutor(2) as pool:
            leave = lambda: b.request(f"/battle/room/{room}/leave", {"seat_version": seat})
            commit = lambda: b.request(f"/battle/room/{room}/heroes", chosen)
            jobs = [pool.submit(answer, call) for call in ((leave, commit) if number % 2 else (commit, leave))]
            codes = sorted(job.result()[0] for job in jobs)
        state = truth(a, room)
        battle = bool(state.get("execution")) and state["team_b_ids"] == [b.uid]
        opened = state["status"] == "waiting" and not state["team_b_ids"] and not state["team_b_hero_ids"]
        assert battle != opened and state["team_a_hero_ids"], state
        assert codes in ([200, 403], [200, 409]), codes
        outcomes.append("battle" if battle else "open")
        if opened:
            assert free(b, *bh)
            a.request(f"/battle/room/{room}/leave", {})
        deadline = time.monotonic() + 600
        while not (free(a, *ah) and free(b, *bh)):
            assert time.monotonic() < deadline, "heroes were never released"
            time.sleep(2)
    log("leave_races_confirmation", outcomes)
    assert set(outcomes) == {"battle", "open"}, "one of the two outcomes was never reached"


def place_five(client, side, heroes, *, drag):
    for index, hero in enumerate(heroes):
        ids = f"team_{side}_hero_ids"
        client.until("seat can be edited", lambda s: len(s[ids]) == index and not s["chips"][f"Roster_{side}_{hero}"]["disabled"]
                     and not s["chips"][f"Slot_{side}_{index}"]["disabled"] and s["LeaveRoomBtn"], 30)
        for attempt in range(5):
            # The board is redrawn when the other player acts; a person would simply repeat.
            result = (client.send("drag", name=f"Roster_{side}_{hero}", to=f"Slot_{side}_{index}") if drag
                      else client.send("click", name=f"Roster_{side}_{hero}"))
            if result["ok"]:
                break
            time.sleep(1)
        assert result["ok"], (hero, result)
        client.until(f"hero {index + 1} is placed", lambda s: hero in s[ids], 30)


def press_ready(client, side):
    client.until("ready is offered", lambda s: not s["ReadyBtn"]["disabled"], 60)
    client.click("ReadyBtn")
    client.until("ready is stored", lambda s: s.get("state") != "ROOM_VIEW" or s["scene"] != "Arena"
                 or s[f"ready_{side}"] == [client.player.uid], 30)


def team_battle(first, second, third, heroes, log):
    a, b, c = first.player, second.player, third.player
    ah, bh, ch = (heroes[player.uid] for player in (a, b, c))
    for client in (first, second, third):
        client.until("lobby", lambda s: s.get("state") == "ROOM_LIST" and not s["CreateRoomBtn"]["disabled"], 120)
    first.click("CreateRoomBtn")
    room = first.until("created", lambda s: s.get("state") == "ROOM_VIEW" and s["room"] > 0)["room"]
    second.open_listed(room)
    first.until("planning", lambda s: s["status"] == "planning")
    present = first.state()["team_a_hero_ids"]
    log("5v5_initial", dict(room=room, host_heroes=present))
    place_five(first, "a", ah, drag=True)
    first.shot("5-host-dragged")
    place_five(second, "b", bh[:2], drag=True)
    press_ready(first, "a")
    second.click("LeaveRoomBtn")
    still_open(first, room, ah, log, "5-guest-left")
    second.until("guest is in the lobby", lambda s: s.get("state") == "ROOM_LIST", 30)
    assert free(b, *bh) and not free(a, ah[0])
    third.open_listed(room)
    place_five(third, "b", ch, drag=True)
    third.shot("5-new-guest-dragged")
    first.until("host sees the new lineup", lambda s: s["team_b_hero_ids"] == ch and s["team_a_hero_ids"] == ah)
    press_ready(first, "a")
    press_ready(third, "b")
    results = [first.finish(room), third.finish(room)]
    assert results[0][0] == results[1][0], results
    log("5v5_battle", dict(room=room, results=results))


def play(session, out, log, parts):
    pid = session.history[-1]["api_pid"]
    LocalPlayer("Wind", pid).roster(3)  # Shift hero IDs away from player IDs.
    players = [LocalPlayer(alias, pid) for alias in ("Sun", "Rain", "Fog")]
    for player in players:
        release(player)
    heroes = {player.uid: [hero["id"] for hero in player.roster(5)][:5] for player in players}
    log("players", heroes)
    for mode, scenario in (("one_v_one", duels), ("five_v_five", team_battle)):
        if mode not in parts:
            continue
        time.sleep(61)  # The server allows five logins a minute.
        clients = [Client(player, side, out, mode) for player, side in zip(players, "ABC")]
        try:
            scenario(*clients, heroes, log)
            for client in clients:
                client.send("quit")
                assert client.process.wait(60) == 0, client.side
        finally:
            for client in clients:
                if client.process.poll() is None:
                    client.process.kill()
                    client.process.wait(20)
            for used in (*out.glob("*.cmd.json"), *out.glob("*.ack.json")):
                used.unlink()  # The next clients number their commands from one again.


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--mode", choices=("one_v_one", "five_v_five"), help="run only one part")
    arguments = parser.parse_args()
    out = arguments.out.resolve()
    out.mkdir(parents=True)
    report = {"status": "FAIL"}

    def log(name, value):
        report[name] = value
        (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print("[ManualRoomLeave]", name, json.dumps(value, ensure_ascii=False), flush=True)

    with managed() as session:
        play(session, out, log, (arguments.mode,) if arguments.mode else ("one_v_one", "five_v_five"))
    log("status", "PASS")


if __name__ == "__main__":
    main()
