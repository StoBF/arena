import json
from sqlalchemy.future import select
from sqlalchemy import func
from sqlalchemy.orm import selectinload

class NotificationService:
    @staticmethod
    async def send_offline_messages(user_id: int, db, *, send=None):
        # Replay a bounded snapshot in batches. Only a recipient read receipt
        # changes durable state; publishing or writing a socket is not delivery.
        from app.database.models.models import OfflineMessage
        from app.core.redis_pubsub import publish_message
        cutoff = await db.scalar(select(func.max(OfflineMessage.id)).where(OfflineMessage.recipient_id == user_id))
        after = 0
        while cutoff and after < cutoff:
            messages = (await db.execute(
                select(OfflineMessage).options(selectinload(OfflineMessage.sender)).where(
                    OfflineMessage.recipient_id == user_id,
                    OfflineMessage.delivered.is_not(True),
                    OfflineMessage.id > after, OfflineMessage.id <= cutoff,
                ).order_by(OfflineMessage.id).limit(100)
            )).scalars().all()
            if not messages:
                break
            for msg in messages:
                payload = NotificationService.private_payload(msg, offline=True)
                if send is not None:
                    await send(payload)
                else:
                    await publish_message("private", payload, user_id)
            after = messages[-1].id

    @staticmethod
    def private_payload(msg, *, offline=False):
        metadata = getattr(msg, "system_metadata", None)
        return {
            "type": "system" if metadata else "private", "channel": "system" if metadata else "private",
            "system_metadata": metadata,
            "id": msg.chat_message_id or 0, "delivery_id": msg.id,
            "from": msg.sender_id, "sender_id": msg.sender_id,
            "recipient_id": msg.recipient_id, "text": msg.text,
            "created_at": msg.created_at.isoformat(), "offline": offline,
            "nickname": msg.sender.nickname if msg.sender else None,
            "username": msg.sender.username if msg.sender else None,
        }

    @staticmethod
    async def send_system_message(user_id: int, websocket, text: str):
        await websocket.send_text(json.dumps({
            "type": "system",
            "text": text
        }))


    @staticmethod
    async def record_battle_result(db, room, result, *, technical=False):
        """Persist with settlement, before reservation cleanup; no socket side effects."""
        from app.database.models.models import ChatMessage, OfflineMessage
        from app.database.models.hero import Hero
        from app.database.models.combat_v2 import CombatV2Battle, CombatV2ReplayManifest
        battle = await db.scalar(select(CombatV2Battle).where(
            CombatV2Battle.room_id == room.id, CombatV2Battle.status == "completed"
        ).order_by(CombatV2Battle.id.desc()).limit(1))
        manifest = None if battle is None else await db.scalar(select(CombatV2ReplayManifest).where(
            CombatV2ReplayManifest.battle_uuid == battle.battle_uuid).limit(1))
        names = {h.id: h.name for h in (await db.scalars(select(Hero).where(
            Hero.id.in_(list(room.team_a_hero_ids or []) + list(room.team_b_hero_ids or []))
        ))).all()}
        for side, recipients, hero_ids, opposite in (
            ("a", room.team_a_ids, room.team_a_hero_ids, room.team_b_hero_ids),
            ("b", room.team_b_ids, room.team_b_hero_ids, room.team_a_hero_ids),
        ):
            for recipient in set(recipients or []):
                key = f"battle:{room.id}:recipient:{recipient}:result"
                if await db.scalar(select(ChatMessage.id).where(ChatMessage.event_key == key)):
                    continue
                outcome = "cancelled" if technical else "draw" if not result.winner_team else "victory" if result.winner_team == side else "defeat"
                heroes = [{"id": int(hid), "name": str(names.get(hid, f"#{hid}"))} for hid in hero_ids or []]
                opponents = [{"id": int(hid), "name": str(names.get(hid, f"#{hid}"))} for hid in opposite or []]
                metadata = dict(kind="battle_result", event_id=key, room_id=int(room.id), outcome=outcome,
                    heroes=heroes, opponents=opponents, battle_uuid=battle.battle_uuid if manifest else None,
                    replay_available=bool(manifest))
                text = f"{outcome.upper()} · {', '.join(h['name'] for h in heroes)} · {', '.join(h['name'] for h in opponents)} · #{room.id}"
                message = ChatMessage(sender_id=int(recipient), recipient_id=int(recipient),
                    channel="system", text=text, event_key=key, system_metadata=metadata)
                db.add(message)
                await db.flush()
                db.add(OfflineMessage(sender_id=int(recipient), recipient_id=int(recipient), text=text,
                    chat_message_id=message.id, created_at=message.created_at, system_metadata=metadata))
        await db.flush()
