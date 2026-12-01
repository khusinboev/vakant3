"""SQLite write-lock contention: reapers degrade to a warning, ingest bulk writes stay short and yield the lock.

Production symptom (2026-11): ``bot_jobs_loop`` and the broadcast worker's
stale-claim reset logged ``database is locked`` ERROR tracebacks whenever an
ingest run ended with a burst of back-to-back write transactions (stale close,
save_run, purge) or the API's WAL checkpoint held the writer lock.
"""
from __future__ import annotations

import asyncio
import functools
import logging
import sqlite3
import time

import aiosqlite
import pytest

from src.db.connection import apply_pragmas, busy_timeout, connect, is_lock_error
from src.db.migrate import run_migrations
from src.functions import bot_jobs
from src.functions import broadcast_worker as bw
from src.functions.bot_jobs import STALE_JOB_SECONDS
from src.ingest import repo
from src.ingest.base import NormalizedVacancy

NOW = 1_792_213_200
DAY = 86_400


@pytest.fixture
async def db(tmp_path):
    path = str(tmp_path / "locks.sqlite3")
    connect_db = functools.partial(connect, path)
    async with connect_db() as conn:
        await run_migrations(conn)
    return path, connect_db


class _WriteLock:
    """Holds the write lock from a separate connection until released."""

    def __init__(self, path: str) -> None:
        self.path = path
        self.conn: aiosqlite.Connection | None = None

    async def __aenter__(self) -> "_WriteLock":
        self.conn = await aiosqlite.connect(self.path)
        await self.conn.execute("BEGIN IMMEDIATE")
        return self

    async def release(self) -> None:
        if self.conn is not None:
            await self.conn.rollback()
            await self.conn.close()
            self.conn = None

    async def __aexit__(self, *exc) -> None:
        await self.release()


def _errors(caplog) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.levelno >= logging.ERROR]


# ---------------------------------------------------------------- helpers


async def test_is_lock_error_only_matches_lock_contention():
    assert is_lock_error(sqlite3.OperationalError("database is locked"))
    assert is_lock_error(sqlite3.OperationalError("database table is locked"))
    assert is_lock_error(sqlite3.OperationalError("database is busy"))
    assert not is_lock_error(sqlite3.OperationalError("no such table: bot_jobs"))
    assert not is_lock_error(RuntimeError("database is locked"))


async def test_busy_timeout_applies_and_restores(db):
    _, connect_db = db
    async with connect_db() as conn:
        async with busy_timeout(conn, 1234):
            assert (await (await conn.execute("PRAGMA busy_timeout")).fetchone())[0] == 1234
        assert (await (await conn.execute("PRAGMA busy_timeout")).fetchone())[0] == 5000


# ---------------------------------------------------------------- reapers


async def test_bot_jobs_reaper_warns_on_a_locked_db_and_retries_next_tick(db, caplog, monkeypatch):
    path, connect_db = db
    monkeypatch.setattr(bot_jobs, "REAP_BUSY_TIMEOUT_MS", 50)
    caplog.set_level(logging.WARNING)
    now = int(time.time())
    async with connect_db() as conn:
        cur = await conn.execute(
            "INSERT INTO bot_jobs (kind, payload_json, status, created_at, started_at) "
            "VALUES ('test.locks', '{}', 'running', ?, ?)",
            (now - 1000, now - STALE_JOB_SECONDS - 5),
        )
        await conn.commit()
        job_id = cur.lastrowid

    async def status() -> str:
        async with connect_db() as conn:
            row = await (await conn.execute("SELECT status FROM bot_jobs WHERE id = ?", (job_id,))).fetchone()
            return row[0]

    lock = _WriteLock(path)
    await lock.__aenter__()  # locked before the loop's first tick
    task = asyncio.create_task(bot_jobs.bot_jobs_loop(connect=connect_db, poll_seconds=0.01))
    try:
        for _ in range(200):
            if any("stale job reap skipped" in r.getMessage() for r in caplog.records):
                break
            await asyncio.sleep(0.01)
        assert await status() == "running"
        await lock.release()
        # Not after REAP_INTERVAL_SECONDS: a skipped reap runs again on the next tick.
        for _ in range(300):
            if await status() == "failed":
                break
            await asyncio.sleep(0.01)
    finally:
        await lock.release()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    skipped = [r for r in caplog.records if "stale job reap skipped" in r.getMessage()]
    assert skipped and all(r.levelno == logging.WARNING and r.exc_info is None for r in skipped)
    assert _errors(caplog) == []
    assert await status() == "failed"


async def test_reap_still_raises_non_lock_errors(tmp_path):
    async with connect(str(tmp_path / "empty.sqlite3")) as conn:
        with pytest.raises(sqlite3.OperationalError, match="no such table"):
            await bot_jobs._reap(conn)


async def test_broadcast_stale_reset_warns_on_a_locked_db(db, caplog, monkeypatch):
    path, connect_db = db
    monkeypatch.setattr(bw, "RESET_BUSY_TIMEOUT_MS", 50)
    caplog.set_level(logging.WARNING)
    async with connect_db() as conn:
        await conn.execute(
            "INSERT INTO broadcast_targets (broadcast_id, user_id, status, claimed_at) VALUES (1, 900000000001, 'sending', NULL)"
        )
        await conn.commit()

    async with _WriteLock(path):
        assert await bw._reset_stale(connect_db) is None
    skipped = [r for r in caplog.records if "stale claim reset skipped" in r.getMessage()]
    assert len(skipped) == 1 and skipped[0].levelno == logging.WARNING and skipped[0].exc_info is None
    assert _errors(caplog) == []

    assert await bw._reset_stale(connect_db) == 1


async def test_broadcast_loop_retries_a_skipped_reset_on_the_next_tick(db, monkeypatch):
    path, connect_db = db
    monkeypatch.setattr(bw, "RESET_BUSY_TIMEOUT_MS", 50)
    calls: list[int | None] = []
    real = bw._reset_stale

    async def spy(connect):
        result = await real(connect)
        calls.append(result)
        return result

    async def no_work(*a, **kw):
        return False

    monkeypatch.setattr(bw, "_reset_stale", spy)
    monkeypatch.setattr(bw, "process_once", no_work)
    lock = _WriteLock(path)
    await lock.__aenter__()
    task = asyncio.create_task(bw.broadcast_worker_loop(object(), poll_interval=0.01, connect=connect_db))
    try:
        for _ in range(300):
            if None in calls:
                break
            await asyncio.sleep(0.01)
        await lock.release()
        for _ in range(300):
            if calls and calls[-1] is not None:
                break
            await asyncio.sleep(0.01)
    finally:
        await lock.release()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert calls[0] is None and calls[-1] == 0


# ---------------------------------------------------------------- ingest transactions


def vac(i: int, published: int = NOW - 3600) -> NormalizedVacancy:
    return NormalizedVacancy(
        source="osonish", source_id=str(i), title=f"Synthetic role {i}", employer=f"Employer {i}",
        region_soato="1726", salary_min=3_000_000, salary_max=4_000_000, currency="UZS",
        published_at=published, description_text="synthetic", url=f"https://example.test/{i}",
    )


class _TxSpy:
    """Wraps a connection and records, after every commit, the value of ``probe`` (a COUNT query)."""

    def __init__(self, conn, probe: str) -> None:
        self._conn = conn
        self.probe = probe
        self.after_commit: list[int] = []
        self.begins: list[float] = []
        self.ends: list[float] = []

    def __getattr__(self, name):
        return getattr(self._conn, name)

    async def execute(self, sql, *args):
        if sql == "BEGIN IMMEDIATE":
            self.begins.append(time.monotonic())
        return await self._conn.execute(sql, *args)

    async def executemany(self, sql, *args):
        return await self._conn.executemany(sql, *args)

    async def commit(self):
        await self._conn.commit()
        self.ends.append(time.monotonic())
        self.after_commit.append((await (await self._conn.execute(self.probe)).fetchone())[0])

    async def rollback(self):
        await self._conn.rollback()


def _per_tx(counts: list[int], start: int) -> list[int]:
    prev, out = start, []
    for c in counts:
        out.append(abs(c - prev))
        prev = c
    return out


@pytest.fixture
async def store(tmp_path):
    async with aiosqlite.connect(tmp_path / "ingest.sqlite3") as c:
        await apply_pragmas(c)
        await run_migrations(c)
        yield c


async def test_upsert_commits_large_batches_in_chunks(store):
    spy = _TxSpy(store, "SELECT COUNT(*) FROM vacancies")
    n = repo.BATCH_SIZE * 2 + 7
    assert await repo.upsert_batch(spy, [vac(i) for i in range(n)], NOW) == n
    sizes = _per_tx(spy.after_commit, 0)
    assert sum(sizes) == n
    assert max(sizes) <= repo.BATCH_SIZE <= 100 and len(sizes) == 3


async def test_close_commits_in_chunks(store):
    n = repo.WRITE_CHUNK * 3 + 1
    await repo.upsert_batch(store, [vac(i) for i in range(n)], NOW)
    spy = _TxSpy(store, "SELECT COUNT(*) FROM vacancies WHERE status = 'closed'")
    assert await repo.close(spy, [f"osonish_{i}" for i in range(n)], "stale", NOW) == n
    sizes = _per_tx(spy.after_commit, 0)
    assert sum(sizes) == n and max(sizes) <= repo.WRITE_CHUNK <= 50 and len(sizes) == 4


async def test_purge_deletes_in_chunks_up_to_the_limit(store, monkeypatch):
    monkeypatch.setattr(repo, "PURGE_CHUNK", 40)
    await repo.upsert_batch(store, [vac(i) for i in range(130)], NOW)
    await repo.close(store, [f"osonish_{i}" for i in range(130)], "gone", NOW - 61 * DAY)
    spy = _TxSpy(store, "SELECT COUNT(*) FROM vacancies")
    assert await repo.purge_closed(spy, NOW - 60 * DAY, limit=100) == 100
    assert _per_tx(spy.after_commit, 130) == [40, 40, 20]
    spy.after_commit.clear()
    assert await repo.purge_closed(spy, NOW - 60 * DAY) == 30
    assert _per_tx(spy.after_commit, 30) == [30]
    fts = await (await store.execute("SELECT COUNT(*) FROM vacancies_fts")).fetchone()
    assert fts[0] == 0


async def test_back_to_back_writes_yield_the_lock_after_a_streak(store, monkeypatch):
    monkeypatch.setattr(repo, "WRITE_STREAK_SECONDS", 0.0)
    monkeypatch.setattr(repo, "WRITE_GAP_SECONDS", 0.05)
    spy = _TxSpy(store, "SELECT 0")
    for i in range(4):
        await repo.mark_checked(spy, f"osonish_{i}", NOW)
    gaps = [b - e for b, e in zip(spy.begins[1:], spy.ends[:-1])]
    assert len(gaps) == 3 and min(gaps) >= 0.045


async def test_short_writes_are_not_delayed_before_the_streak_limit(store):
    spy = _TxSpy(store, "SELECT 0")
    started = time.monotonic()
    for i in range(5):
        await repo.mark_checked(spy, f"osonish_{i}", NOW)
    assert time.monotonic() - started < repo.WRITE_GAP_SECONDS


async def test_another_writer_gets_the_lock_during_a_long_run_of_write_transactions(tmp_path, monkeypatch):
    """The production failure: back-to-back transactions starve a waiter's busy handler.

    The ingest connection writes 20 transactions of 80 ms each (1.6 s) back to
    back; a second writer with a 1 s busy timeout must still get in.
    """
    path = str(tmp_path / "starve.sqlite3")
    monkeypatch.setattr(repo, "WRITE_STREAK_SECONDS", 0.3)
    async with aiosqlite.connect(path) as conn:
        await apply_pragmas(conn)
        await conn.execute("CREATE TABLE t (x)")
        await conn.commit()

        def other_writer() -> float:
            w = sqlite3.connect(path, timeout=1.0, isolation_level=None)
            try:
                t0 = time.monotonic()
                w.execute("INSERT INTO t VALUES (2)")
                return time.monotonic() - t0
            finally:
                w.close()

        async def burst() -> None:
            for _ in range(20):
                async with repo.write_tx(conn):
                    await conn.execute("INSERT INTO t VALUES (1)")
                    await asyncio.to_thread(time.sleep, 0.08)

        burst_task = asyncio.create_task(burst())
        await asyncio.sleep(0.05)
        waited = await asyncio.to_thread(other_writer)
        await burst_task
    assert waited < 1.0
