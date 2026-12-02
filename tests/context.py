"""Test bootstrap: make ``backend`` importable and isolate the test database."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = TESTS_DIR.parent
BACKEND_DIR = PROJECT_ROOT / "backend"

# Deterministic, dependency-free test environment (must be set before imports).
os.environ.setdefault("PROVIDER", "mock")
os.environ.setdefault("INTELLIGENCE_PROVIDER", "none")
os.environ.setdefault("CACHE_ENABLED", "false")
os.environ.setdefault("APP_ENV", "test")

_TEST_DB = Path(tempfile.gettempdir()) / "chaintrace_test.db"
os.environ["DATABASE_URL"] = f"sqlite:///{_TEST_DB}"

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Silence INFO logging so test output stays readable.
import logging  # noqa: E402

from app.core.logging_config import setup_logging  # noqa: E402

setup_logging()
logging.getLogger("chaintrace").setLevel(logging.ERROR)

DEMO_WALLETS = {
    "CASE-001": "0xa1000000000000000000000000000000000000c1",
    "CASE-002": "0xa2000000000000000000000000000000000000c2",
    "CASE-003": "0xa3000000000000000000000000000000000000c3",
    "CASE-004": "0xa4000000000000000000000000000000000000c4",
    "CASE-005": "0xa5000000000000000000000000000000000000c5",
}


def fresh_database() -> None:
    """Drop and recreate all tables so tests never share state."""
    from app.db import database

    database.reset_db()
