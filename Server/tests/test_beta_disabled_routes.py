"""Routes frozen for the beta do not exist for a player or an anonymous caller."""
from __future__ import annotations

from pathlib import Path
import re
from types import SimpleNamespace

from fastapi import FastAPI
import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.core.config import Settings
from app.main import app, include_optional_routers


SWITCHES = ("CLANS_ENABLED", "EVENTS_ENABLED", "TOURNAMENTS_ENABLED",
            "ANNOUNCEMENT_CREATE_ENABLED", "ANNOUNCEMENT_DELETE_ENABLED", "SYSTEM_CHAT_WS_ENABLED",
            "AUCTION_WS_ENABLED")

DISABLED = {
    "CLANS_ENABLED": """
        GET /clans
        POST /clans
        GET /clans/{clan_id}
        PATCH /clans/{clan_id}
        DELETE /clans/{clan_id}
        POST /clans/{clan_id}/emblem
        DELETE /clans/{clan_id}/emblem
        GET /clans/{clan_id}/members
        DELETE /clans/{clan_id}/members/{target_user_id}
        POST /clans/{clan_id}/members/leave
        PATCH /clans/{clan_id}/members/{target_user_id}/role
        PATCH /clans/{clan_id}/members/{target_user_id}/nickname
        PATCH /clans/{clan_id}/members/{target_user_id}/permissions
        POST /clans/{clan_id}/transfer-leadership
        GET /clans/{clan_id}/applications
        POST /clans/{clan_id}/applications
        POST /clans/{clan_id}/applications/{app_id}/accept
        POST /clans/{clan_id}/applications/{app_id}/reject
        POST /clans/{clan_id}/applications/{app_id}/start-interview
        GET /clans/{clan_id}/storage
        POST /clans/{clan_id}/storage/deposit
        POST /clans/{clan_id}/storage/withdraw
        GET /clans/{clan_id}/storage/logs
        GET /clans/{clan_id}/activity
        GET /clans/{clan_id}/meetups
        POST /clans/{clan_id}/meetups
        POST /clans/meetups/{meetup_id}/generate-qr
        POST /clans/meetups/{meetup_id}/check-in
        POST /clans/meetups/{meetup_id}/close
        GET /clans/raid-tickets/my
        GET /clans/{clan_id}/chat/history
        GET /clans/{clan_id}/craft/recipes
        POST /clans/{clan_id}/craft/start
        WS /ws/clan/{clan_id}
    """,
    "EVENTS_ENABLED": """
        GET /events/definitions
        POST /events/schedule
        POST /events/{instance_id}/activate
        POST /events/{instance_id}/finalize
        POST /events/{instance_id}/join
    """,
    "TOURNAMENTS_ENABLED": """
        POST /tournaments
        POST /tournaments/{tournament_id}/advance
    """,
    "ANNOUNCEMENT_CREATE_ENABLED": "POST /announcements/",
    "ANNOUNCEMENT_DELETE_ENABLED": "DELETE /announcements/{announcement_id}",
    "SYSTEM_CHAT_WS_ENABLED": "WS /ws/system",
    "AUCTION_WS_ENABLED": "WS /ws/auctions",
}
DISABLED = {name: {tuple(line.split()) for line in text.strip().splitlines()} for name, text in DISABLED.items()}
ALL = sorted(set().union(*DISABLED.values()))


def table(target):
    return {(method, route.path) for route in target.routes
            for method in (getattr(route, "methods", None) or {"WS"})}


def concrete(path):
    return re.sub(r"\{\w+\}", "1", path)


def test_switches_are_off_by_default(monkeypatch):
    source = (Path(__file__).resolve().parents[1] / "app/core/config.py").read_text(encoding="utf-8")
    for name in SWITCHES:
        assert f'{name}: bool = _env_bool("{name}", "false")' in source
        assert getattr(Settings, name) is False


@pytest.mark.parametrize("as_player", [False, True], ids=["anonymous", "player"])
@pytest.mark.parametrize("method,path", [r for r in ALL if r[0] != "WS"], ids=" ".join)
async def test_http_route_is_unavailable(test_client, test_user_token, method, path, as_player):
    headers = {"Authorization": f"Bearer {test_user_token}"} if as_player else {}
    response = await test_client.request(method, concrete(path), headers=headers,
                                         json=None if method in {"GET", "DELETE"} else {})
    # Reading announcements stays available, so changing them is 405, not 404.
    assert response.status_code == (405 if path.startswith("/announcements") else 404), response.text
    assert response.json()["detail"] in ("Not Found", "Method Not Allowed")


@pytest.mark.parametrize("as_player", [False, True], ids=["anonymous", "player"])
@pytest.mark.parametrize("path", [r[1] for r in ALL if r[0] == "WS"])
async def test_websocket_is_unavailable(test_user_token, path, as_player):
    url = concrete(path) + (f"?token={test_user_token}" if as_player else "")
    with pytest.raises(WebSocketDisconnect):
        with TestClient(app).websocket_connect(url):
            pytest.fail("disabled socket accepted a connection")


def test_no_other_address_reaches_the_frozen_code():
    modules = {"app.routers.clan", "app.routers.clan_ws", "app.routers.events", "app.routers.tournaments"}
    names = {"create_announcement", "delete_announcement", "ws_system", "ws_auctions"}
    exposed = [(route.path, route.endpoint.__module__) for route in app.routes if hasattr(route, "endpoint")
               and (route.endpoint.__module__ in modules or route.endpoint.__name__ in names)]
    assert exposed == []


@pytest.mark.parametrize("enabled", SWITCHES)
def test_each_switch_restores_exactly_its_own_routes(enabled):
    target = FastAPI(openapi_url=None)
    include_optional_routers(target, SimpleNamespace(**{name: name == enabled for name in SWITCHES}))
    assert table(target) == DISABLED[enabled]


def test_neighbouring_features_stay_registered():
    assert {("GET", "/announcements/"), ("GET", "/announcements/{announcement_id}"),
            ("POST", "/craft/start"), ("GET", "/craft/queue"), ("GET", "/inventory"), ("GET", "/auctions/"),
            ("WS", "/ws/live"), ("WS", "/ws/general"), ("WS", "/ws/trade"), ("WS", "/ws/private"),
            ("GET", "/chat/system-history"), ("GET", "/battle/queue")} <= table(app)
