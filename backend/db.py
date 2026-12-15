"""SQLite persistence layer with parameterized queries and idempotent schema setup."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from backend.config import get_settings

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS billing_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    usage_date TEXT NOT NULL,
    provider TEXT NOT NULL DEFAULT 'aws',
    service TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    resource_type TEXT NOT NULL,
    env TEXT NOT NULL,
    owner TEXT NOT NULL,
    region TEXT NOT NULL DEFAULT 'us-east-1',
    daily_cost REAL NOT NULL CHECK (daily_cost >= 0),
    usage_hours REAL NOT NULL DEFAULT 24.0 CHECK (usage_hours >= 0),
    cpu_utilization REAL NOT NULL CHECK (cpu_utilization >= 0 AND cpu_utilization <= 100),
    memory_utilization REAL NOT NULL DEFAULT 0.0 CHECK (memory_utilization >= 0 AND memory_utilization <= 100),
    storage_utilization REAL NOT NULL DEFAULT 0.0 CHECK (storage_utilization >= 0 AND storage_utilization <= 100),
    attached_state TEXT NOT NULL DEFAULT 'attached',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_billing_date ON billing_records(usage_date);
CREATE INDEX IF NOT EXISTS idx_billing_service_env ON billing_records(service, env);
CREATE INDEX IF NOT EXISTS idx_billing_owner ON billing_records(owner);
CREATE INDEX IF NOT EXISTS idx_billing_resource ON billing_records(resource_id);

CREATE TABLE IF NOT EXISTS budgets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    month TEXT NOT NULL,
    monthly_limit REAL NOT NULL CHECK (monthly_limit > 0),
    service TEXT,
    env TEXT,
    owner TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(name, month)
);

CREATE TABLE IF NOT EXISTS budget_alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    budget_id INTEGER NOT NULL,
    month TEXT NOT NULL,
    threshold_pct INTEGER NOT NULL CHECK (threshold_pct IN (50, 80, 100)),
    severity TEXT NOT NULL CHECK (severity IN ('info', 'warning', 'critical')),
    actual_spend REAL NOT NULL,
    monthly_limit REAL NOT NULL,
    utilization_pct REAL NOT NULL,
    message TEXT NOT NULL,
    acknowledged INTEGER NOT NULL DEFAULT 0,
    triggered_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (budget_id) REFERENCES budgets(id) ON DELETE CASCADE,
    UNIQUE(budget_id, month, threshold_pct)
);
"""


def resolve_db_path(db_path: Path | None = None) -> Path:
    """Resolve the active SQLite database file path."""
    if db_path is not None:
        return Path(db_path)
    return get_settings().db_path


def init_db(db_path: Path | None = None) -> Path:
    """Initialize SQLite tables and indexes idempotently."""
    target = resolve_db_path(db_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(target) as conn:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.executescript(SCHEMA_SQL)
        conn.commit()
    return target


@contextmanager
def get_connection(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    """Yield a SQLite connection configured with Row factory and foreign keys."""
    target = resolve_db_path(db_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
