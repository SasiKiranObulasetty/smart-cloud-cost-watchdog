"""Pytest fixtures providing isolated temporary SQLite databases and TestClient."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

PROJ_DIR = Path(__file__).resolve().parent.parent
if str(PROJ_DIR) not in sys.path:
    sys.path.insert(0, str(PROJ_DIR))

from backend.app import app, startup_initialize
from backend.db import init_db


@pytest.fixture()
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create an isolated per-test SQLite database inside pytest tmp_path."""
    db_file = tmp_path / "test_watchdog.db"
    monkeypatch.setenv("WATCHDOG_DB_PATH", str(db_file))
    monkeypatch.delenv("WATCHDOG_API_KEY", raising=False)
    monkeypatch.setenv("WATCHDOG_AUTO_SEED", "false")
    init_db(db_file)
    return db_file


@pytest.fixture()
def client(isolated_db: Path) -> TestClient:
    """Provide a FastAPI TestClient wired to the isolated temporary SQLite database."""
    startup_initialize()
    with TestClient(app) as test_client:
        yield test_client
