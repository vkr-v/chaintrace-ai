"""SQLite persistence (stdlib sqlite3, no ORM dependency).

The specification suggested SQLAlchemy; for a one-hour prototype with zero
install friction this uses Python's built-in sqlite3 behind a small repository
layer. The schema is plain SQL and portable to PostgreSQL later: swapping the
connection factory and the ``AUTOINCREMENT`` clause is sufficient.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Optional

from ..core.config import settings
from ..core.logging_config import get_logger

log = get_logger("db")

_LOCK = threading.Lock()
_INITIALISED = False

SCHEMA = """
CREATE TABLE IF NOT EXISTS investigations (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id            TEXT    NOT NULL,
    wallet             TEXT    NOT NULL,
    chain              TEXT    NOT NULL,
    analysis_id        TEXT    NOT NULL UNIQUE,
    provider           TEXT    NOT NULL,
    data_origin        TEXT    NOT NULL,
    nearest_vasp       TEXT,
    attribution_score  REAL,
    attribution_strength TEXT,
    risk_score         REAL,
    risk_level         TEXT,
    path_distance      INTEGER,
    requested_at       TEXT    NOT NULL,
    completed_at       TEXT    NOT NULL,
    duration_ms        INTEGER DEFAULT 0,
    payload_json       TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_investigations_case ON investigations(case_id);
CREATE INDEX IF NOT EXISTS idx_investigations_wallet ON investigations(wallet);

CREATE TABLE IF NOT EXISTS provider_cache (
    cache_key   TEXT PRIMARY KEY,
    payload     TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    epoch       REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    at          TEXT NOT NULL,
    action      TEXT NOT NULL,
    case_id     TEXT,
    wallet      TEXT,
    detail      TEXT
);
"""


def database_path() -> Path:
    path = settings.sqlite_path
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def get_connection() -> sqlite3.Connection:
    """New connection per call (safe across FastAPI's thread pool)."""
    connection = sqlite3.connect(str(database_path()), timeout=15.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL;")
    connection.execute("PRAGMA foreign_keys=ON;")
    return connection


def init_db(force: bool = False) -> None:
    global _INITIALISED
    with _LOCK:
        if _INITIALISED and not force:
            return
        connection = get_connection()
        try:
            connection.executescript(SCHEMA)
            connection.commit()
        finally:
            connection.close()
        _INITIALISED = True
        log.info("SQLite ready at %s", database_path())


def reset_db() -> None:
    """Test helper: drop and recreate all tables."""
    connection = get_connection()
    try:
        for table in ("investigations", "provider_cache", "audit_log"):
            connection.execute(f"DROP TABLE IF EXISTS {table}")
        connection.commit()
    finally:
        connection.close()
    init_db(force=True)


def healthcheck() -> Optional[str]:
    """Return None when healthy, otherwise an error message."""
    try:
        connection = get_connection()
        try:
            connection.execute("SELECT 1").fetchone()
        finally:
            connection.close()
        return None
    except Exception as exc:  # pragma: no cover - defensive
        return str(exc)
