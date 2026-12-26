"""Process-local socket observations, independent of gameplay and token sessions."""
from __future__ import annotations

import threading
from urllib.parse import parse_qs

from app.utils.jwt import get_user_id_from_token


class ConnectionPresence:
    """Keep only connection identities and user IDs; never retain credentials."""

    def __init__(self) -> None:
        self._connections: dict[object, int | None] = {}
        self._lock = threading.Lock()

    def connected(self, connection: object, user_id: int | None) -> None:
        with self._lock:
            self._connections[connection] = user_id

    def disconnected(self, connection: object) -> None:
        with self._lock:
            self._connections.pop(connection, None)

    def snapshot(self) -> dict[str, int]:
        with self._lock:
            return {
                "online_players": len({user for user in self._connections.values() if user is not None}),
                "websocket_connections": len(self._connections),
            }


def _user_id(scope: dict) -> int | None:
    # Existing authenticated WebSocket routes use the token query argument.
    # Validate it only after the actual route accepts; rejected handshakes must
    # never become presence. Public spectator sockets count only as sockets.
    try:
        query = parse_qs(scope.get("query_string", b"").decode("utf-8"), max_num_fields=64)
        token = query.get("token", [None])[0]
        return get_user_id_from_token(token) if token else None
    except (ValueError, UnicodeError):
        return None


class WebSocketPresenceMiddleware:
    """Observe ASGI lifecycle without changing authentication or socket traffic."""

    def __init__(self, app, registry: ConnectionPresence) -> None:
        self.app = app
        self.registry = registry

    async def __call__(self, scope, receive, send):
        if scope["type"] != "websocket":
            return await self.app(scope, receive, send)
        connection = object()

        async def observed_send(message):
            await send(message)
            if message["type"] == "websocket.accept":
                self.registry.connected(connection, _user_id(scope))
            elif message["type"] == "websocket.close":
                self.registry.disconnected(connection)

        async def observed_receive():
            message = await receive()
            if message["type"] == "websocket.disconnect":
                self.registry.disconnected(connection)
            return message

        try:
            await self.app(scope, observed_receive, observed_send)
        finally:
            self.registry.disconnected(connection)
