# ============================================================
# src/db/connection.py
# Bot tomonidagi yagona SQLite ulanish nuqtasi.
# Har bir ulanish WAL + busy_timeout + foreign_keys bilan ochiladi.
# ============================================================
from __future__ import annotations

import logging
import sqlite3
from contextlib import asynccontextmanager
from typing import AsyncIterator

import aiosqlite

from config import BASE_DIR

logger = logging.getLogger(__name__)

BUSY_TIMEOUT_MS = 5000
#: Periodic background maintenance (stale-claim reapers) may wait longer for the
#: write lock than a user-facing statement: nobody is waiting on it, and the
#: API's hourly ``wal_checkpoint(TRUNCATE)`` alone can hold the writer lock for
#: its whole 5 s busy timeout while a reader (the nightly backup) is open.
MAINTENANCE_BUSY_TIMEOUT_MS = 15000
# WAL fayli cheksiz o'smasligi uchun (64 MB).
JOURNAL_SIZE_LIMIT = 64 * 1024 * 1024


async def apply_pragmas(conn: aiosqlite.Connection) -> None:
    """Ulanishga standart pragmalarni qo'llaydi (xatolar yutiladi)."""
    conn.row_factory = aiosqlite.Row
    for pragma in (
        "PRAGMA journal_mode=WAL",
        # NORMAL: WAL rejimida xavfsiz va FULL dan sezilarli tez.
        "PRAGMA synchronous=NORMAL",
        f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}",
        "PRAGMA foreign_keys=ON",
        f"PRAGMA journal_size_limit={JOURNAL_SIZE_LIMIT}",
    ):
        try:
            await conn.execute(pragma)
        except Exception as exc:  # pragma: no cover - read-only FS / locked DB
            logger.debug("pragma failed (%s): %s", pragma, exc)


@asynccontextmanager
async def connect(db_path: str | None = None) -> AsyncIterator[aiosqlite.Connection]:
    """`async with connect() as conn:` — row_factory va pragmalar tayyor holda."""
    async with aiosqlite.connect(db_path or BASE_DIR) as conn:
        await apply_pragmas(conn)
        yield conn


def is_lock_error(exc: BaseException) -> bool:
    """True for SQLite's "database is locked" / "database is busy" (another connection holds the lock)."""
    if not isinstance(exc, sqlite3.OperationalError):
        return False
    text = str(exc).lower()
    return "locked" in text or "busy" in text


@asynccontextmanager
async def busy_timeout(conn: aiosqlite.Connection, ms: int) -> AsyncIterator[None]:
    """Run the block with ``PRAGMA busy_timeout=ms`` and restore the previous value afterwards."""
    cursor = await conn.execute("PRAGMA busy_timeout")
    row = await cursor.fetchone()
    previous = int(row[0]) if row is not None else BUSY_TIMEOUT_MS
    await conn.execute(f"PRAGMA busy_timeout={int(ms)}")
    try:
        yield
    finally:
        await conn.execute(f"PRAGMA busy_timeout={previous}")
