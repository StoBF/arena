"""Read-only replay visibility policy for canonical raid packages."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.services.raid_combat_bridge import RaidCombatBridgeError


class RaidReplayAccessService:
    def allowed(self, *, principal_user_id: int | None, participant: bool, clan_member: bool, role: str = "user", completed_at: datetime | None = None, public_at: datetime | None = None) -> bool:
        if role in {"admin", "moderator", "read_only_moderator"} or participant:
            return True
        now = datetime.now(timezone.utc)
        if clan_member and completed_at and now >= completed_at + timedelta(minutes=5):
            return True
        return bool(public_at and now >= public_at)

    def require(self, **kwargs) -> None:
        if not self.allowed(**kwargs):
            raise RaidCombatBridgeError("RAID_REPLAY_NOT_VISIBLE", "Replay is not visible to this principal yet.", 403)


__all__ = ["RaidReplayAccessService"]
