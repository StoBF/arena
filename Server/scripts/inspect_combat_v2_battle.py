#!/usr/bin/env python3
"""Load a persisted Combat V2 battle from the DB and print diagnostics (read-only)."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import sys
from collections import Counter
from pathlib import Path
from typing import Any

SERVER_DIR = Path(__file__).resolve().parents[1]
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.database.models.battle_room import BattleResult
from app.database.models.combat_v2 import (
    CombatV2Battle,
    CombatV2BattleCheckpoint,
    CombatV2BattleEvent,
    CombatV2ReplayManifest,
)
from app.database.session import AsyncSessionLocal


IMPORTANT_TYPES = (
    "TARGET_SPOTTED",
    "TARGET_REVEALED",
    "TARGET_LOCKED",
    "SEARCH_POINT_SELECTED",
    "MOVE",
    "BASIC_ATTACK_START",
    "ATTACK",
    "DAMAGE",
    "MISS",
    "DODGE",
    "BACKPEDAL",
    "PROJECTILE_SPAWNED",
    "PROJECTILE_IMPACT",
    "PROJECTILE_BLOCKED",
    "DEATH",
    "BATTLE_ENDED",
)


def _payload_amount(pl: dict[str, Any]) -> str:
    if not pl:
        return ""
    for key in ("amount", "damage", "final_damage", "hp_delta"):
        v = pl.get(key)
        if v is not None:
            return str(v)
    return ""


def _movement_intent(pl: dict[str, Any]) -> str:
    if not pl:
        return ""
    return str(pl.get("movement_intent") or pl.get("movement_state") or "")


def _ai_state(pl: dict[str, Any]) -> str:
    if not pl:
        return ""
    return str(pl.get("ai_state") or pl.get("state") or "")


def _longest_tick_gap_without_events(*, max_tick: int, ticks_with_any_event: set[int]) -> int:
    best = 0
    run = 0
    for t in range(0, max(0, int(max_tick)) + 1):
        if t in ticks_with_any_event:
            run = 0
        else:
            run += 1
            best = max(best, run)
    return best


def _last_tick_for_type(events: list[CombatV2BattleEvent], event_type: str) -> int | None:
    hits = [int(e.tick) for e in events if str(e.event_type) == event_type]
    return max(hits) if hits else None


def _latest_checkpoint_states(checkpoints: list[CombatV2BattleCheckpoint]) -> dict[str, dict[str, Any]]:
    if not checkpoints:
        return {}
    latest = sorted(checkpoints, key=lambda c: int(c.tick))[-1]
    states: dict[str, dict[str, Any]] = {}
    for raw in list(latest.combatant_states_json or []):
        if not isinstance(raw, dict):
            continue
        combatant_id = raw.get("combatant_id")
        if combatant_id in (None, ""):
            continue
        states[str(combatant_id)] = dict(raw)
    return states


def _state_position(state: dict[str, Any]) -> tuple[int, int] | None:
    try:
        return int(state["position_x_cm"]), int(state["position_z_cm"])
    except (KeyError, TypeError, ValueError):
        return None


def _distance_between_states(source: dict[str, Any], target: dict[str, Any]) -> int | None:
    source_pos = _state_position(source)
    target_pos = _state_position(target)
    if source_pos is None or target_pos is None:
        return None
    dx = int(target_pos[0]) - int(source_pos[0])
    dz = int(target_pos[1]) - int(source_pos[1])
    return int(round(math.sqrt(float(dx * dx + dz * dz))))


def _effective_basic_range_from_state(state: dict[str, Any]) -> int | None:
    for key in ("effective_basic_attack_range_cm", "basic_attack_range_cm", "basic_range_cm"):
        raw = state.get(key)
        if raw is None:
            continue
        try:
            return int(raw)
        except (TypeError, ValueError):
            continue
    return None


async def _load_battle(
    session,
    *,
    battle_uuid: str | None,
    room_id: int | None,
) -> CombatV2Battle | None:
    if battle_uuid:
        q = (
            select(CombatV2Battle)
            .where(CombatV2Battle.battle_uuid == str(battle_uuid).strip())
            .options(
                selectinload(CombatV2Battle.events),
                selectinload(CombatV2Battle.checkpoints),
                selectinload(CombatV2Battle.manifest),
                selectinload(CombatV2Battle.participants),
            )
        )
        res = await session.execute(q)
        return res.scalars().first()
    if room_id is not None:
        q = (
            select(CombatV2Battle)
            .where(CombatV2Battle.room_id == int(room_id))
            .order_by(CombatV2Battle.id.desc())
            .limit(1)
            .options(
                selectinload(CombatV2Battle.events),
                selectinload(CombatV2Battle.checkpoints),
                selectinload(CombatV2Battle.manifest),
                selectinload(CombatV2Battle.participants),
            )
        )
        res = await session.execute(q)
        return res.scalars().first()
    return None


async def _load_battle_result(session, *, room_id: int | None) -> BattleResult | None:
    if room_id is None:
        return None
    res = await session.execute(select(BattleResult).where(BattleResult.room_id == int(room_id)))
    return res.scalars().first()


def _render_markdown(
    *,
    battle: CombatV2Battle,
    manifest: CombatV2ReplayManifest | None,
    battle_result: BattleResult | None,
    events: list[CombatV2BattleEvent],
    counts: Counter[str],
    first_by_type: dict[str, int],
    last_by_type: dict[str, int | None],
    longest_gap: int,
    tail_rows: list[list[str]],
    checkpoints: list[CombatV2BattleCheckpoint],
    end_reason: str | None,
    diag_lines: list[str],
) -> str:
    lines: list[str] = []
    lines.append(f"# Combat V2 battle `{battle.battle_uuid}`")
    lines.append("")
    lines.append(f"- **room_id**: {battle.room_id}")
    lines.append(f"- **status**: {battle.status}")
    lines.append(f"- **mode**: {battle.mode}")
    lines.append(f"- **winner_team**: {battle.winner_team}")
    lines.append(f"- **total_ticks**: {battle.total_ticks}")
    lines.append(f"- **total_events**: {battle.total_events}")
    lines.append(f"- **end_reason** (BATTLE_ENDED / manifest / notes): `{end_reason}`")
    if battle_result is not None:
        lines.append(f"- **BattleResult.winner_team**: {battle_result.winner_team}")
    if manifest is not None:
        lines.append(f"- **manifest.summary** (truncated): `{str(manifest.manifest_json)[:200]}…`")
    lines.append("")
    lines.append("## Event counts")
    lines.append("")
    for k, v in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        lines.append(f"- `{k}`: {v}")
    lines.append("")
    lines.append("## First tick per important type")
    lines.append("")
    for t in IMPORTANT_TYPES:
        ft = first_by_type.get(t)
        lines.append(f"- {t}: {ft if ft is not None else '—'}")
    lines.append("")
    lines.append("## Last tick per important type")
    lines.append("")
    for t in IMPORTANT_TYPES:
        lt = last_by_type.get(t)
        lines.append(f"- {t}: {lt if lt is not None else '—'}")
    lines.append("")
    lines.append("## Gap analysis")
    lines.append("")
    lines.append(f"- longest tick span with **no** events: **{longest_gap}** ticks")
    lines.append(f"- last DAMAGE tick: {last_by_type.get('DAMAGE')}")
    lines.append(f"- last ATTACK tick: {last_by_type.get('ATTACK')}")
    lines.append(f"- last MOVE tick: {last_by_type.get('MOVE')}")
    fc = first_by_type.get("TARGET_SPOTTED") or first_by_type.get("TARGET_REVEALED")
    ld = last_by_type.get("DAMAGE")
    if fc is not None and ld is not None and ld < fc:
        lines.append("- **stall hint**: last DAMAGE before first spot (unexpected ordering); check clock/event data.")
    elif fc is not None and ld is None:
        lines.append("- **stall hint**: had spot/reveal but **no DAMAGE** events in stream.")
    elif fc is not None and ld is not None and (int(battle.total_ticks) - int(ld)) > 200:
        lines.append("- **stall hint**: large tail after last DAMAGE (possible movement / no-resolution phase).")
    lines.append("")
    for d in diag_lines:
        lines.append(d)
    lines.append("")
    lines.append("## Final checkpoint(s)")
    lines.append("")
    for cp in sorted(checkpoints, key=lambda c: int(c.tick)):
        lines.append(f"### tick={cp.tick} seq_after={cp.seq_after}")
        meta = dict(cp.metadata_json or {})
        lines.append(f"- metadata: `{json.dumps(meta, sort_keys=True)}`")
        for st in list(cp.combatant_states_json or []):
            cid = st.get("combatant_id")
            lines.append(
                f"- **{cid}** team={st.get('team_id')} hp={st.get('hp')} state={st.get('state')} "
                f"ai={st.get('ai_state', '')} pos=({st.get('position_x_cm')},{st.get('position_z_cm')}) "
                f"target={st.get('current_target_id')} effects={len(st.get('active_effects') or []) if isinstance(st.get('active_effects'), list) else 'n/a'}"
            )
        lines.append("")
    lines.append("## Event tail (compact)")
    lines.append("")
    lines.append("| tick | seq | actor | target | type | amount | reason | move_intent | ai_state |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for row in tail_rows:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


async def main_async(args: argparse.Namespace) -> int:
    try:
        async with AsyncSessionLocal() as session:
            battle = await _load_battle(session, battle_uuid=args.battle_uuid, room_id=args.room_id)
            if battle is None:
                print("No CombatV2Battle row found for the given filters.", file=sys.stderr)
                return 2

            events = sorted(list(battle.events or []), key=lambda e: (int(e.tick), int(e.seq)))
            manifest = battle.manifest
            checkpoints = sorted(list(battle.checkpoints or []), key=lambda c: int(c.tick))
            battle_result = await _load_battle_result(session, room_id=battle.room_id)

            counts: Counter[str] = Counter(str(e.event_type) for e in events)
            first_by_type: dict[str, int] = {}
            for e in events:
                et = str(e.event_type)
                if et not in first_by_type:
                    first_by_type[et] = int(e.tick)

            last_by_type = {t: _last_tick_for_type(events, t) for t in IMPORTANT_TYPES}

            ticks_with = {int(e.tick) for e in events}
            longest_gap = _longest_tick_gap_without_events(
                max_tick=int(battle.total_ticks or 0),
                ticks_with_any_event=ticks_with,
            )

            ended_payload: dict[str, Any] = {}
            for e in reversed(events):
                if str(e.event_type) == "BATTLE_ENDED":
                    ended_payload = dict(e.payload_json or {})
                    break

            end_reason = ended_payload.get("end_reason")
            if end_reason is None and isinstance(battle.summary_json, dict):
                notes = battle.summary_json.get("notes")
                if isinstance(notes, list) and notes:
                    for note in notes:
                        if isinstance(note, str) and note.startswith("end_reason:"):
                            end_reason = note.split(":", 1)[-1].strip()
                            break
            if end_reason is None and manifest is not None:
                mj = dict(manifest.manifest_json or {})
                summ = mj.get("summary") or {}
                if isinstance(summ, dict):
                    n2 = summ.get("notes")
                    if isinstance(n2, list) and n2:
                        for note in n2:
                            if isinstance(note, str) and note.startswith("end_reason:"):
                                end_reason = note.split(":", 1)[-1].strip()
                                break

            max_t = ended_payload.get("max_ticks")
            diag_lines: list[str] = []
            try:
                max_t_int = int(max_t) if max_t is not None else int(battle.total_ticks or 0)
            except (TypeError, ValueError):
                max_t_int = int(battle.total_ticks or 0)
            if str(end_reason) == "time_limit" and counts.get("DEATH", 0) == 0:
                diag_lines.append(
                    "[DIAG] Battle ended by time_limit with no DEATH events (living combatants or draw-style survival)."
                )
            if max_t_int and int(battle.total_ticks or 0) >= max_t_int and counts.get("DEATH", 0) == 0:
                diag_lines.append("[DIAG] total_ticks reached configured max_ticks with no DEATH in event stream.")

            final_states = _latest_checkpoint_states(checkpoints)
            final_engagement_rows: list[str] = []
            engagement_stall_candidate = bool(
                first_by_type.get("TARGET_SPOTTED") is not None
                and counts.get("ATTACK", 0) == 0
                and counts.get("DAMAGE", 0) == 0
            )
            for combatant_id, state in sorted(final_states.items()):
                target_id = state.get("current_target_id") or state.get("primary_target_id")
                if target_id in (None, ""):
                    continue
                target_state = final_states.get(str(target_id))
                if target_state is None:
                    continue
                distance = _distance_between_states(state, target_state)
                basic_range = _effective_basic_range_from_state(state)
                ai_state = str(state.get("ai_state") or "")
                final_engagement_rows.append(
                    f"[DIAG] final_distance {combatant_id}->{target_id}: distance_cm={distance} "
                    f"basic_attack_range_cm={basic_range} ai_state={ai_state}"
                )
                if (
                    engagement_stall_candidate
                    and ai_state == "engaging"
                    and distance is not None
                    and basic_range is not None
                    and distance > basic_range
                ):
                    diag_lines.append(
                        "[DIAG] Engagement stall: visible targets locked but no legal attack and no continued approach."
                    )
                    diag_lines.append("[DIAG] Engagement stall outside melee range.")
                    if 600 <= distance <= 800 and basic_range <= 130:
                        diag_lines.append("[DIAG] Old preferred range is still being used as melee stop distance.")
                    engagement_stall_candidate = False
            if final_engagement_rows:
                diag_lines.extend(final_engagement_rows)
            last_move_tick = last_by_type.get("MOVE")
            last_spotted_tick = last_by_type.get("TARGET_SPOTTED")
            if last_move_tick is not None:
                diag_lines.append(
                    f"[DIAG] last_MOVE_tick={last_move_tick} ticks_after_last_move_until_end="
                    f"{max(0, int(battle.total_ticks or 0) - int(last_move_tick))}"
                )
            if last_spotted_tick is not None:
                diag_lines.append(f"[DIAG] last_TARGET_SPOTTED_tick={last_spotted_tick}")

            tail_n = max(1, int(args.events_tail))
            tail = events[-tail_n:]
            tail_rows: list[list[str]] = []
            for e in tail:
                pl = dict(e.payload_json or {})
                tgt = e.primary_target_combatant_id or ""
                if not tgt and e.target_ids_json:
                    try:
                        tgt = str(e.target_ids_json[0])
                    except (IndexError, TypeError):
                        tgt = ""
                tail_rows.append(
                    [
                        str(int(e.tick)),
                        str(int(e.seq)),
                        str(e.actor_combatant_id or ""),
                        tgt,
                        str(e.event_type),
                        _payload_amount(pl),
                        str(pl.get("reason") or pl.get("intent_reason") or pl.get("search_trace_reason") or "")[:48],
                        _movement_intent(pl)[:24],
                        _ai_state(pl)[:24],
                    ]
                )

            text_body = {
                "database_url_host": str(settings.DATABASE_URL).split("@")[-1][:120],
                "battle_uuid": battle.battle_uuid,
                "room_id": battle.room_id,
                "status": battle.status,
                "mode": battle.mode,
                "winner_team": battle.winner_team,
                "total_ticks": battle.total_ticks,
                "total_events": battle.total_events,
                "end_reason": end_reason,
                "battle_ended_payload": ended_payload,
                "summary_json": dict(battle.summary_json or {}),
                "event_counts": dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))),
                "first_tick_by_important_type": {k: first_by_type.get(k) for k in IMPORTANT_TYPES},
                "last_tick_by_important_type": last_by_type,
                "longest_tick_gap_without_events": longest_gap,
                "battle_result_winner": getattr(battle_result, "winner_team", None),
            }

            if str(args.format).lower() == "markdown":
                print(
                    _render_markdown(
                        battle=battle,
                        manifest=manifest,
                        battle_result=battle_result,
                        events=events,
                        counts=counts,
                        first_by_type=first_by_type,
                        last_by_type=last_by_type,
                        longest_gap=longest_gap,
                        tail_rows=tail_rows,
                        checkpoints=checkpoints,
                        end_reason=str(end_reason) if end_reason is not None else None,
                        diag_lines=diag_lines,
                    )
                )
            else:
                print(json.dumps(text_body, indent=2, sort_keys=True))
                print("\n--- event tail (tick, seq, actor, target, type, amount, reason, move, ai) ---")
                for row in tail_rows:
                    print("  " + " | ".join(row))
                for d in diag_lines:
                    print(d)
            return 0
    except OSError as exc:
        print(f"[inspect_combat_v2_battle] database connection failed: {exc}", file=sys.stderr)
        return 3
    except Exception as exc:
        print(f"[inspect_combat_v2_battle] error: {exc}", file=sys.stderr)
        return 4


def main() -> int:
    p = argparse.ArgumentParser(description="Inspect persisted Combat V2 battle (read-only DB access).")
    p.add_argument("--battle-uuid", default=None, help="CombatV2Battle.battle_uuid")
    p.add_argument("--room-id", type=int, default=None, help="Latest CombatV2Battle for this room_id (by id desc)")
    p.add_argument("--format", choices=["json", "markdown"], default="json")
    p.add_argument("--events-tail", type=int, default=50)
    args = p.parse_args()
    if not args.battle_uuid and args.room_id is None:
        p.error("Provide --battle-uuid and/or --room-id")
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
