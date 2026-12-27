"""Per-player limits for bids, lots and coin bets.

A player is counted by account, never by address: several players may share one.
The counters live in this process, so they need neither Redis nor the database.
A server started as several processes would count in each of them separately.
"""
from __future__ import annotations

from collections import deque
import math
import time

from fastapi import Depends, HTTPException

from app.auth import oauth2_scheme
from app.core.config import settings
from app.utils.jwt import get_user_id_from_token


class ActionLimiter:
    """At most ``limit`` admitted actions of one kind in any ``window`` seconds."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._admitted: dict[tuple[str, int], deque[float]] = {}
        self._swept = clock()

    def admit(self, kind: str, player: int, limit: int, window: float) -> int:
        """0 when the action may go on, otherwise whole seconds to wait.

        A refused attempt is not counted, so impatient clicks never extend the wait.
        """
        now = self._clock()
        if now - self._swept >= window:  # Forget players who stopped acting.
            self._swept = now
            self._admitted = {key: times for key, times in self._admitted.items() if times[-1] > now - window}
        times = self._admitted.setdefault((kind, player), deque())
        while times and times[0] <= now - window:
            times.popleft()
        if len(times) >= limit:
            return max(1, math.ceil(times[0] + window - now))
        times.append(now)
        return 0


player_actions = ActionLimiter()


def limit_player_action(setting: str):
    """Route dependency; ``setting`` names both the counter and its size.

    It runs before the login check and the database are reached, which keeps a
    refusal cheap. The token is signed, so nobody can spend another player's limit.
    """
    async def check(token: str = Depends(oauth2_scheme)) -> None:
        player = get_user_id_from_token(token)
        if player is None:
            return  # The route's own login check answers 401.
        wait = player_actions.admit(setting, player, getattr(settings, setting), settings.PLAYER_ACTION_WINDOW_SECONDS)
        if wait:
            raise HTTPException(429, detail={"code": "TOO_MANY_ACTIONS", "retry_after_seconds": wait,
                "message": f"Too many attempts. Wait {wait} s and try again."})
    check.limit_setting = setting
    return Depends(check)


limit_bids = limit_player_action("PLAYER_BIDS_PER_WINDOW")
limit_lots = limit_player_action("PLAYER_LOT_ACTIONS_PER_WINDOW")
limit_coin_bets = limit_player_action("PLAYER_COIN_BETS_PER_WINDOW")
