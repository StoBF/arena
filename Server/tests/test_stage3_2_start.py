"""Observe the real child START without changing match windows or waiting inside SQL.

Only the diagnostic pair polls pg_stat_activity. The acceptance series reuses
the Stage 3.1 measured dispatcher and its exact predeclared order, with no poll.
"""
import asyncio
from collections import Counter
import json
import os
from pathlib import Path
import time

import asyncpg
import pytest

from tests import test_stage3_1_queue as bench


def _receipt(tag, value):
    directory = os.getenv("STAGE32_EVIDENCE_DIRECTORY")
    if not directory:
        return
    root = Path(directory).resolve()
    assert root.parent == Path(__file__).resolve().parents[2] / "artifacts"
    assert root.name.startswith("stage3_2-")
    with (root / f"start-{tag}-{time.time_ns()}.json").open("x", encoding="utf-8") as file:
        json.dump(value, file, indent=2, default=str)


async def _observe(url, running, samples):
    # A separate read-only observer. Neither query text nor values are sampled.
    conn = await asyncpg.connect(host=url.host, port=url.port, user=url.username,
        password=url.password, database=url.database, server_settings={"default_transaction_read_only": "on"})
    try:
        assert await conn.fetchval("SELECT current_database()") == url.database
        running.set()
        while True:
            rows = await conn.fetch("""SELECT pid,wait_event_type,wait_event,state
                FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid()
                 AND backend_type='client backend'""")
            now = time.perf_counter_ns()
            samples.extend((now, *row) for row in rows)
            await asyncio.sleep(.025)
    finally:
        await conn.close()


def split(record, samples):
    stats = record["worker_metrics"]["timing"]
    phases = stats["phases"]
    transaction = phases["worker_start_transaction"]
    begin, end = transaction["first_start_ns"], transaction["last_end_ns"]
    pid = stats["start_backend_pid"]
    assert pid and transaction["count"] == 1
    sections = {k: v["wall_ns"] for k, v in phases.items() if k.startswith("start_")}
    nested = {"start_sql", "start_locking_sql"}
    total = sum(v for k, v in sections.items() if k not in nested)
    assert total <= transaction["wall_ns"] and sections["start_sql"] > 0
    wait = [(t, event or state) for t, p, event, _, state in samples if p == pid and begin <= t <= end]
    intervals = [(b[0]-a[0], a[1]) for a,b in zip(wait, wait[1:])]
    assert wait
    return dict(backend_pid=pid, duration_s=transaction["wall_ns"]/1e9,
        cpu_s=transaction["process_cpu_ns"]/1e9, eligible_to_commit_s=(end-record["eligibility_observed_ns"])/1e9,
        sections_s={k: v/1e9 for k, v in sections.items() if k not in nested},
        session_overhead_s=(transaction["wall_ns"]-total)/1e9, sql_calls=phases["start_sql"]["count"],
        locking_statements=phases["start_locking_sql"]["count"],
        driver_s=sections["start_sql"]/1e9, locking_statement_s=sections["start_locking_sql"]/1e9,
        samples=len(wait), wait_types=dict(Counter(v for _, v in wait)),
        max_sample_gap_s=max([wait[0][0]-begin, end-wait[-1][0], *[dt for dt,_ in intervals]])/1e9,
        observed_lock_wait_s=sum(dt for dt, event in intervals if event == "Lock")/1e9,
        note="Driver intervals are nested, not additive. Cursor calls are not wire packet counts. Lock wait is a sample estimate, not the elapsed time of SELECT FOR UPDATE.")


@pytest.mark.asyncio
@pytest.mark.parametrize("index", [0, 1])
async def test_profile_first_transaction(async_session, test_client, monkeypatch, index):
    items = []
    monkeypatch.setattr(bench, "evidence", lambda tag, record: items.append(record))
    running = asyncio.Event()
    samples = []
    observer = asyncio.create_task(_observe(async_session.bind.url, running, samples))
    try:
        await asyncio.wait_for(running.wait(), 10)
        await bench._bench_case("idle-cold", index, async_session, test_client, monkeypatch, True)
        assert not observer.done()
        items[0]["breakdown"] = split(items[0], samples)
    finally:
        observer.cancel()
        await asyncio.gather(observer, return_exceptions=True)
        for record in items:
            _receipt("profile", record)


@pytest.mark.asyncio
@pytest.mark.parametrize("index,mode", list(enumerate(bench.ORDER)))
async def test_native_unperturbed(async_session, test_client, monkeypatch, index, mode):
    # Only route test evidence to this run's directory.
    monkeypatch.setattr(bench, "evidence", _receipt)
    await bench._bench_case(mode, index, async_session, test_client, monkeypatch, True)


@pytest.mark.asyncio
@pytest.mark.parametrize("index,mode", list(enumerate(bench.ORDER)))
async def test_direct_unperturbed(async_session, test_client, monkeypatch, index, mode):
    monkeypatch.setattr(bench, "evidence", _receipt)
    await bench._bench_case(mode, index, async_session, test_client, monkeypatch, False)
