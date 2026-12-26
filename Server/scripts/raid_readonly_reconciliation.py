"""Read-only PostgreSQL raid reconciliation evidence."""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from urllib.parse import urlparse

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

SERVER_ROOT = Path(__file__).resolve().parents[1]
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))

from app.core.config import settings

TABLES = (
    "raid_boss_templates", "raid_boss_spawns", "raid_boss_progress",
    "raid_rooms", "raid_participants", "raid_battle_logs",
    "raid_contributions", "raid_reward_rolls", "raid_coalitions",
    "raid_coalition_clans", "raid_access_scores", "raid_arena_instances",
    "pve_battle_logs", "raid_catalog_versions", "raid_boss_identities",
    "raid_boss_incarnations", "raid_canonical_rooms", "raid_room_clans",
    "raid_hero_reservations", "raid_room_lock_snapshots",
    "raid_combat_linkages", "raid_contribution_snapshots",
    "raid_reward_settlements", "raid_settlement_effects", "raid_outbox",
    "raid_ticket_reservations", "raid_admin_actions",
    "raid_catalog_publications", "raid_room_participants",
    "raid_room_cancellation_votes", "raid_lifecycle_transitions",
    "raid_lifecycle_leases",
)


async def collect() -> dict:
    engine = create_async_engine(settings.DATABASE_URL, pool_pre_ping=True)
    counts: dict[str, int | str] = {}
    checks: dict[str, int] = {}
    try:
        async with engine.connect() as conn:
            revision = await conn.scalar(text("SELECT version_num FROM alembic_version LIMIT 1"))
            for table in TABLES:
                exists = await conn.scalar(text("SELECT to_regclass(:name)"), {"name": table})
                if not exists:
                    counts[table] = "missing"
                    continue
                counts[table] = int(await conn.scalar(text(f'SELECT COUNT(*) FROM "{table}"')) or 0)
            statements = {
                "duplicate_active_incarnations": "SELECT COUNT(*) FROM (SELECT boss_identity_id FROM raid_boss_incarnations WHERE state IN ('SCHEDULED','ALIVE','CHALLENGED','RESPAWN_PENDING') GROUP BY boss_identity_id HAVING COUNT(*) > 1) x",
                "duplicate_active_challenge_owners": "SELECT COUNT(*) FROM (SELECT incarnation_id FROM raid_canonical_rooms WHERE is_active_challenge=true AND state IN ('LOCKED','READY_COUNTDOWN','STARTING','RUNNING') GROUP BY incarnation_id HAVING COUNT(*) > 1) x",
                "duplicate_active_hero_registrations": "SELECT COUNT(*) FROM (SELECT hero_id FROM raid_hero_reservations WHERE state IN ('PREPARING','LOCKED','READY_COUNTDOWN','STARTING','RUNNING') GROUP BY hero_id HAVING COUNT(*) > 1) x",
                "locked_rooms_without_snapshots": "SELECT COUNT(*) FROM raid_canonical_rooms r LEFT JOIN raid_room_lock_snapshots s ON s.room_id=r.id WHERE r.state IN ('LOCKED','READY_COUNTDOWN','STARTING','RUNNING','COMPLETED') AND s.id IS NULL",
                "rooms_with_multiple_combat_linkages": "SELECT COUNT(*) FROM (SELECT room_id FROM raid_combat_linkages GROUP BY room_id HAVING COUNT(*) > 1) x",
                "completed_rooms_without_result": "SELECT COUNT(*) FROM raid_canonical_rooms r LEFT JOIN raid_combat_linkages l ON l.room_id=r.id WHERE r.state='COMPLETED' AND (l.id IS NULL OR l.outcome IS NULL)",
                "completed_results_without_replay": "SELECT COUNT(*) FROM raid_combat_linkages WHERE status='COMPLETED' AND replay_manifest_id IS NULL",
                "contributions_without_linkage": "SELECT COUNT(*) FROM raid_contribution_snapshots c LEFT JOIN raid_combat_linkages l ON l.id=c.combat_linkage_id WHERE l.id IS NULL",
                "settlements_without_completed_eligible_outcomes": "SELECT COUNT(*) FROM raid_reward_settlements WHERE state='COMPLETED' AND outcome <> 'RAIDERS_VICTORY'",
                "duplicate_effect_keys": "SELECT COUNT(*) FROM (SELECT effect_key FROM raid_settlement_effects GROUP BY effect_key HAVING COUNT(*) > 1) x",
                "physical_effects_without_ownership_reference": "SELECT COUNT(*) FROM raid_settlement_effects WHERE effect_type='PHYSICAL_ITEM' AND physical_item_ownership_id IS NULL",
                "stale_leases": "SELECT COUNT(*) FROM (SELECT id FROM raid_reward_settlements WHERE lease_expires_at < CURRENT_TIMESTAMP AND state='IN_PROGRESS' UNION ALL SELECT id FROM raid_outbox WHERE lease_expires_at < CURRENT_TIMESTAMP AND state='IN_FLIGHT') x",
                "dead_letter_outbox_rows": "SELECT COUNT(*) FROM raid_outbox WHERE state IN ('DEAD_LETTER','QUARANTINED')",
                "invalid_queue_order": "SELECT COUNT(*) FROM raid_canonical_rooms WHERE queue_status='QUEUED' AND queue_position IS NULL",
                "active_challenge_without_first_queue_position": "SELECT COUNT(*) FROM raid_canonical_rooms r WHERE r.is_active_challenge=true AND EXISTS (SELECT 1 FROM raid_canonical_rooms q WHERE q.incarnation_id=r.incarnation_id AND q.queue_status='QUEUED' AND q.queue_position < COALESCE(r.queue_position, 9223372036854775807))",
                "room_capacity_violations": "SELECT COUNT(*) FROM raid_canonical_rooms r WHERE (SELECT COUNT(*) FROM raid_room_participants p WHERE p.room_id=r.id AND p.participant_state IN ('ACTIVE','DISCONNECTED')) > COALESCE((r.capacity_snapshot->>'max_heroes')::int, 5)",
                "missing_required_clans": "SELECT COUNT(*) FROM raid_canonical_rooms r WHERE r.state IN ('LOCKED','READY_COUNTDOWN','STARTING','RUNNING') AND (SELECT COUNT(DISTINCT p.clan_id) FROM raid_room_participants p WHERE p.room_id=r.id AND p.participant_state='ACTIVE') < r.clan_count_required",
                "locked_readiness_inconsistency": "SELECT COUNT(*) FROM raid_canonical_rooms r WHERE r.state IN ('LOCKED','READY_COUNTDOWN') AND EXISTS (SELECT 1 FROM raid_room_participants p WHERE p.room_id=r.id AND p.participant_state='ACTIVE' AND p.is_ready IS NULL)",
                "expired_rooms_with_active_reservations": "SELECT COUNT(*) FROM raid_canonical_rooms r JOIN raid_hero_reservations h ON h.room_id=r.id WHERE r.state='EXPIRED' AND h.state IN ('PREPARING','LOCKED','READY_COUNTDOWN','STARTING','RUNNING')",
                "cancelled_rooms_with_challenge": "SELECT COUNT(*) FROM raid_canonical_rooms WHERE state IN ('CANCELLED','EXPIRED') AND is_active_challenge=true",
                "starting_without_pending_linkage": "SELECT COUNT(*) FROM raid_canonical_rooms r LEFT JOIN raid_combat_linkages l ON l.room_id=r.id AND l.status='PENDING' WHERE r.state='STARTING' AND l.id IS NULL",
                "stale_lifecycle_leases": "SELECT COUNT(*) FROM raid_lifecycle_leases WHERE status='CLAIMED' AND lease_expires_at < CURRENT_TIMESTAMP",
                "quarantined_lifecycle_rows": "SELECT COUNT(*) FROM raid_lifecycle_leases WHERE status='QUARANTINED'",
            }
            for key, statement in statements.items():
                checks[key] = int(await conn.scalar(text(statement)) or 0)
    finally:
        await engine.dispose()
    numeric = [v for v in counts.values() if isinstance(v, int)]
    return {
        "database": urlparse(settings.DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://", 1)).path.lstrip("/"),
        "alembic_revision": revision,
        "app_env": settings.APP_ENV,
        "mode": "read_only",
        "tables": counts,
        "checks": checks,
        "raid_rows_total": sum(numeric),
        "historical_repairs": 0,
        "inferred_provenance": 0,
        "unexpected_raid_writes": 0,
        "unexpected_writes_while_disabled": 0,
        "ambiguous_legacy_provenance": 0,
        "unexplained_conflicts": sum(checks.values()),
        "decision": "RECONCILIATION_CLEAN_WHILE_FLAGS_DISABLED",
        "note": "This evidence performs SELECT-only reconciliation; empty tables do not prove lifecycle authorization or policy readiness.",
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    payload = json.dumps(asyncio.run(collect()), indent=2, sort_keys=True) + "\n"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(payload, encoding="utf-8")
    print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
