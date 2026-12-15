"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = BASE_DIR / "data" / "watchdog.db"
SAMPLE_CSV_PATH = BASE_DIR / "data" / "sample_cloud_billing.csv"
FRONTEND_DIR = BASE_DIR / "frontend"


@dataclass(frozen=True)
class Settings:
    """Runtime settings for Smart Cloud Cost Watchdog."""

    db_path: Path
    api_key: str | None
    log_level: str
    default_z_threshold: float
    default_rolling_window: int
    default_rolling_multiplier: float
    idle_cpu_threshold: float
    idle_utilization_threshold: float
    auto_seed_empty_db: bool


def get_settings() -> Settings:
    """Read current settings from environment variables."""
    db_env = os.getenv("WATCHDOG_DB_PATH", "").strip()
    db_path = Path(db_env) if db_env else DEFAULT_DB_PATH

    api_key_raw = os.getenv("WATCHDOG_API_KEY", "").strip()
    api_key = api_key_raw if api_key_raw else None

    return Settings(
        db_path=db_path,
        api_key=api_key,
        log_level=os.getenv("WATCHDOG_LOG_LEVEL", "INFO").upper(),
        default_z_threshold=float(os.getenv("WATCHDOG_Z_THRESHOLD", "2.0")),
        default_rolling_window=int(os.getenv("WATCHDOG_ROLLING_WINDOW", "7")),
        default_rolling_multiplier=float(os.getenv("WATCHDOG_ROLLING_MULTIPLIER", "1.6")),
        idle_cpu_threshold=float(os.getenv("WATCHDOG_IDLE_CPU_THRESHOLD", "15.0")),
        idle_utilization_threshold=float(os.getenv("WATCHDOG_IDLE_UTIL_THRESHOLD", "20.0")),
        auto_seed_empty_db=os.getenv("WATCHDOG_AUTO_SEED", "false").lower() in {"1", "true", "yes"},
    )
