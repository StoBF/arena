#!/usr/bin/env python3
"""Export a compact developer-only Combat V2 replay/debug JSON trace."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1]
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.database.models.combat_v2 import CombatV2Battle
from app.database.session import AsyncSessionLocal
from app.services.combat_v2.replay_debug_export import write_compact_replay_debug_trace


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--battle-uuid", help="Combat V2 battle UUID to export.")
    group.add_argument("--room-id", type=int, help="Battle room id; exports the latest completed Combat V2 battle for the room.")
    parser.add_argument("--output", help="Optional output JSON path. Defaults to Server/data/debug/combat_v2_replay_debug/<battle_uuid>.compact.json.")
    return parser.parse_args()


async def _load_battle(args: argparse.Namespace) -> CombatV2Battle | None:
    async with AsyncSessionLocal() as session:
        stmt = (
            select(CombatV2Battle)
            .options(
                selectinload(CombatV2Battle.events),
                selectinload(CombatV2Battle.manifest),
            )
        )
        if args.battle_uuid:
            stmt = stmt.where(CombatV2Battle.battle_uuid == str(args.battle_uuid))
        else:
            stmt = (
                stmt.where(CombatV2Battle.room_id == int(args.room_id))
                .order_by(CombatV2Battle.id.desc())
                .limit(1)
            )
        result = await session.execute(stmt)
        return result.scalars().first()


async def _main() -> int:
    args = _parse_args()
    battle = await _load_battle(args)
    if battle is None:
        print("[combat-v2-debug-export][ERROR] Combat V2 battle not found.", file=sys.stderr)
        return 2
    if battle.manifest is None:
        print(
            f"[combat-v2-debug-export][ERROR] battle_uuid={battle.battle_uuid} has no replay manifest/initial state.",
            file=sys.stderr,
        )
        return 3
    initial_state = dict(battle.manifest.initial_state_json or {})
    path = write_compact_replay_debug_trace(
        battle_uuid=str(battle.battle_uuid),
        initial_state=initial_state,
        events=list(battle.events or []),
        winner_team=str(battle.winner_team or "draw"),
        end_reason=str((battle.summary_json or {}).get("end_reason") or "unknown"),
        output_path=args.output,
    )
    print(f"[combat-v2-debug-export] wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))
