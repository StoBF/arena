from __future__ import annotations

from datetime import datetime
from typing import Dict, List

from fastapi import HTTPException
from sqlalchemy import select, and_
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models.battle_room_lobby import (
    BattleRoomLobby,
    BattleRoomParticipant,
    BattleRoomChatMessage,
    BattleRoomMode,
    BattleRoomLifecycle,
    BattleTeam,
)
from app.database.models.hero import Hero
from app.services.hero_operational_state import validate_hero_for_combat_engagement
from app.services.hero_activity import require_owner_epoch


_ACTIVE_ROOM_STATUSES = [
    BattleRoomLifecycle.waiting,
    BattleRoomLifecycle.ready,
    BattleRoomLifecycle.in_progress,
]


class BattleRoomService:
    def __init__(self, session: AsyncSession):
        self.session = session

    def _team_size_for_mode(self, mode: BattleRoomMode) -> int:
        if mode == BattleRoomMode.one_v_one:
            return 1
        if mode == BattleRoomMode.five_v_five:
            return 5
        return 5  # raid: per-user max heroes

    async def _validate_owned_active_heroes(self, user_id: int, hero_ids: List[int], epochs) -> List[Hero]:
        if not hero_ids:
            raise HTTPException(400, "hero_ids cannot be empty")

        result = await self.session.execute(
            select(Hero).where(
                Hero.id.in_(hero_ids),
                Hero.owner_id == user_id,
                Hero.is_deleted == False,
                Hero.is_on_auction == False,
                Hero.is_dead == False,
                Hero.is_permadead == False,
            ).order_by(Hero.id).with_for_update(of=Hero).execution_options(populate_existing=True)
        )
        heroes = list(result.scalars().all())
        if len(heroes) != len(hero_ids):
            raise HTTPException(400, "Invalid hero selection")
        for hero in heroes:
            require_owner_epoch(hero, (epochs or {}).get(hero.id))
            await validate_hero_for_combat_engagement(self.session, hero)
        return heroes

    async def _ensure_heroes_not_assigned_elsewhere(self, hero_ids: List[int]) -> None:
        result = await self.session.execute(
            select(BattleRoomParticipant)
            .join(BattleRoomLobby, BattleRoomParticipant.room_id == BattleRoomLobby.id)
            .where(
                BattleRoomParticipant.hero_id.in_(hero_ids),
                BattleRoomLobby.status.in_(_ACTIVE_ROOM_STATUSES),
            )
        )
        taken = list(result.scalars().all())
        if taken:
            raise HTTPException(409, "One or more heroes are already assigned in an active room")

    async def list_rooms(self, mode: BattleRoomMode, limit: int, offset: int) -> Dict:
        limit = max(1, min(limit, 100))
        offset = max(0, offset)
        result = await self.session.execute(
            select(BattleRoomLobby)
            .where(
                BattleRoomLobby.mode == mode,
                BattleRoomLobby.status.in_([BattleRoomLifecycle.waiting, BattleRoomLifecycle.ready]),
            )
            .order_by(BattleRoomLobby.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        rooms = list(result.scalars().all())
        items = [await self.get_room_state(room.id) for room in rooms]
        return {
            "items": items,
            "limit": limit,
            "offset": offset,
            "total": len(items),
        }

    async def create_room(self, user_id: int, mode: BattleRoomMode, hero_ids: List[int], *, expected_owner_epochs=None) -> Dict:
        team_size = self._team_size_for_mode(mode)
        if mode == BattleRoomMode.one_v_one and len(hero_ids) != 1:
            raise HTTPException(400, "1v1 room requires exactly 1 hero")
        if mode == BattleRoomMode.five_v_five and (len(hero_ids) < 1 or len(hero_ids) > team_size):
            raise HTTPException(400, "5v5 room accepts 1..5 heroes")
        if mode == BattleRoomMode.raid and (len(hero_ids) < 1 or len(hero_ids) > team_size):
            raise HTTPException(400, "Raid room accepts 1..5 heroes per player")

        await self._validate_owned_active_heroes(user_id, hero_ids, expected_owner_epochs)
        await self._ensure_heroes_not_assigned_elsewhere(hero_ids)

        room = BattleRoomLobby(
            mode=mode,
            status=BattleRoomLifecycle.waiting,
            owner_user_id=user_id,
        )
        self.session.add(room)
        await self.session.flush()

        for idx, hero_id in enumerate(hero_ids):
            self.session.add(BattleRoomParticipant(
                room_id=room.id,
                user_id=user_id,
                hero_id=hero_id,
                team=BattleTeam.A,
                slot_index=idx,
                ready_status=0,
            ))

        await self.session.commit()
        return await self.get_room_state(room.id)

    async def join_room(self, room_id: int, user_id: int, hero_ids: List[int], *, expected_owner_epochs=None) -> Dict:
        room = await self.session.get(BattleRoomLobby, room_id, with_for_update=True, populate_existing=True)
        if not room:
            raise HTTPException(404, "Room not found")
        if room.status not in [BattleRoomLifecycle.waiting, BattleRoomLifecycle.ready]:
            raise HTTPException(400, "Room is not joinable")

        user_rows = await self.session.execute(
            select(BattleRoomParticipant).where(
                BattleRoomParticipant.room_id == room_id,
                BattleRoomParticipant.user_id == user_id,
            )
        )
        if user_rows.scalars().first() is not None:
            raise HTTPException(409, "User already joined this room")

        await self._validate_owned_active_heroes(user_id, hero_ids, expected_owner_epochs)
        await self._ensure_heroes_not_assigned_elsewhere(hero_ids)

        team_size = self._team_size_for_mode(room.mode)
        if room.mode == BattleRoomMode.one_v_one and len(hero_ids) != 1:
            raise HTTPException(400, "1v1 join requires exactly 1 hero")
        if room.mode == BattleRoomMode.five_v_five and (len(hero_ids) < 1 or len(hero_ids) > team_size):
            raise HTTPException(400, "5v5 join accepts 1..5 heroes")
        if room.mode == BattleRoomMode.raid and (len(hero_ids) < 1 or len(hero_ids) > team_size):
            raise HTTPException(400, "Raid join accepts 1..5 heroes")

        team: BattleTeam = BattleTeam.A if room.mode == BattleRoomMode.raid else BattleTeam.B
        current_slots_result = await self.session.execute(
            select(BattleRoomParticipant).where(
                BattleRoomParticipant.room_id == room_id,
                BattleRoomParticipant.team == team,
            )
        )
        current_slots = list(current_slots_result.scalars().all())
        next_slot = len(current_slots)

        for hero_id in hero_ids:
            self.session.add(BattleRoomParticipant(
                room_id=room_id,
                user_id=user_id,
                hero_id=hero_id,
                team=team,
                slot_index=next_slot,
                ready_status=0,
            ))
            next_slot += 1

        if room.mode in [BattleRoomMode.one_v_one, BattleRoomMode.five_v_five]:
            room.status = BattleRoomLifecycle.ready
        await self.session.commit()
        return await self.get_room_state(room_id)

    async def leave_room(self, room_id: int, user_id: int) -> Dict:
        room = await self.session.get(BattleRoomLobby, room_id, with_for_update=True, populate_existing=True)
        if not room:
            raise HTTPException(404, "Room not found")

        rows_result = await self.session.execute(
            select(BattleRoomParticipant).where(
                BattleRoomParticipant.room_id == room_id,
                BattleRoomParticipant.user_id == user_id,
            )
        )
        rows = list(rows_result.scalars().all())
        if not rows:
            raise HTTPException(404, "User is not in this room")

        for row in rows:
            await self.session.delete(row)

        left_result = await self.session.execute(
            select(BattleRoomParticipant).where(BattleRoomParticipant.room_id == room_id)
        )
        left_count = len(list(left_result.scalars().all()))
        if left_count == 0 or user_id == room.owner_user_id:
            room.status = BattleRoomLifecycle.finished
        else:
            room.status = BattleRoomLifecycle.waiting

        await self.session.commit()
        return {"ok": True}

    async def get_room_state(self, room_id: int) -> Dict:
        room = await self.session.get(BattleRoomLobby, room_id)
        if not room:
            raise HTTPException(404, "Room not found")

        participants_result = await self.session.execute(
            select(BattleRoomParticipant).where(BattleRoomParticipant.room_id == room_id)
        )
        participants = list(participants_result.scalars().all())
        hero_ids = [p.hero_id for p in participants]
        heroes_map: Dict[int, Hero] = {}
        if hero_ids:
            heroes_result = await self.session.execute(select(Hero).where(Hero.id.in_(hero_ids)))
            heroes = list(heroes_result.scalars().all())
            heroes_map = {h.id: h for h in heroes}

        def _entry(p: BattleRoomParticipant) -> Dict:
            hero = heroes_map.get(p.hero_id)
            return {
                "participant_id": p.id,
                "user_id": p.user_id,
                "hero_id": p.hero_id,
                "team": p.team.value,
                "slot_index": p.slot_index,
                "ready_status": bool(p.ready_status),
                "hero": {
                    "id": hero.id,
                    "name": hero.name,
                    "hero_generation_level": hero.hero_generation_level,
                    "is_deleted": bool(hero.is_deleted),
                } if hero else None,
            }

        team_a = [_entry(p) for p in participants if p.team == BattleTeam.A]
        team_b = [_entry(p) for p in participants if p.team == BattleTeam.B]
        team_a.sort(key=lambda x: x["slot_index"])
        team_b.sort(key=lambda x: x["slot_index"])

        return {
            "id": room.id,
            "mode": room.mode.value,
            "status": room.status.value,
            "owner_user_id": room.owner_user_id,
            "created_at": room.created_at.isoformat(),
            "teams": {
                "A": team_a,
                "B": team_b,
            },
        }

    async def assert_participant(self, room_id: int, user_id: int) -> None:
        result = await self.session.execute(
            select(BattleRoomParticipant).where(
                BattleRoomParticipant.room_id == room_id,
                BattleRoomParticipant.user_id == user_id,
            )
        )
        if result.scalars().first() is None:
            raise HTTPException(403, "Not a room participant")

    async def get_chat_history(self, room_id: int, user_id: int, limit: int, offset: int) -> Dict:
        await self.assert_participant(room_id, user_id)
        limit = max(1, min(limit, 200))
        offset = max(0, offset)
        result = await self.session.execute(
            select(BattleRoomChatMessage)
            .where(BattleRoomChatMessage.room_id == room_id)
            .order_by(BattleRoomChatMessage.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        rows = list(result.scalars().all())
        rows.reverse()
        items = [
            {
                "id": r.id,
                "type": "room_message",
                "room_id": r.room_id,
                "sender_id": r.sender_id,
                "text": r.text,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]
        return {
            "items": items,
            "limit": limit,
            "offset": offset,
            "total": len(items),
        }

    async def send_chat_message(self, room_id: int, user_id: int, text: str) -> Dict:
        await self.assert_participant(room_id, user_id)
        clean = text.strip()
        if not clean:
            raise HTTPException(400, "Message cannot be empty")
        msg = BattleRoomChatMessage(
            room_id=room_id,
            sender_id=user_id,
            text=clean[:500],
            created_at=datetime.utcnow(),
        )
        self.session.add(msg)
        await self.session.commit()
        await self.session.refresh(msg)
        return {
            "id": msg.id,
            "type": "room_message",
            "room_id": msg.room_id,
            "sender_id": msg.sender_id,
            "text": msg.text,
            "created_at": msg.created_at.isoformat(),
        }
