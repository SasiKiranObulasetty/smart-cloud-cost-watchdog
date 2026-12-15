"""FastAPI application entrypoint for Smart Cloud Cost Watchdog."""

from __future__ import annotations

import logging
import secrets
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.config import FRONTEND_DIR, get_settings
from backend.db import get_connection, init_db
from backend.models import (
    AnomalyDetectionResponse,
    BillingBatchIn,
    BudgetAlertOut,
    BudgetCreateIn,
    BudgetStatusOut,
    ClearDataResponse,
    IdleRecommendationsResponse,
    IngestResponse,
    SpendSummaryResponse,
)
from backend.services.anomaly_detector import detect_spend_anomalies
from backend.services.budget_tracker import (
    acknowledge_alert,
    create_budget,
    delete_budget,
    get_budget_status,
    list_alerts,
    list_budgets,
)
from backend.services.idle_optimizer import analyze_idle_resources
from backend.services.ingestion import (
    get_filter_options,
    get_spend_summary,
    ingest_records,
    load_sample_dataset,
    parse_csv_bytes,
)

logger = logging.getLogger("smart_cloud_cost_watchdog")


def startup_initialize() -> None:
    """Idempotently initialize database schema and optional sample seed."""
    settings = get_settings()
    init_db(settings.db_path)
    if settings.auto_seed_empty_db:
        with get_connection(settings.db_path) as conn:
            count = int(conn.execute("SELECT COUNT(*) FROM billing_records").fetchone()[0])
        if count == 0:
            load_sample_dataset(db_path=settings.db_path, reset=False)


def require_api_key(x_api_key: str | None = Header(default=None, alias="X-API-Key")) -> None:
    """Enforce X-API-Key authentication only when WATCHDOG_API_KEY is configured."""
    configured_key = get_settings().api_key
    if configured_key is None:
        return
    if x_api_key is None or not x_api_key.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-API-Key header.",
        )
    if not secrets.compare_digest(x_api_key.strip(), configured_key):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid X-API-Key credentials.",
        )


@asynccontextmanager
async def lifespan(_: FastAPI):
    startup_initialize()
    yield


app = FastAPI(
    title="Smart Cloud Cost Watchdog",
    description="FinOps platform for multi-service billing ingestion, spend anomaly detection, idle resource right-sizing, and monthly budget alerting.",
    version="1.0.0",
    lifespan=lifespan,
)


@app.get("/health", tags=["system"])
def health_check() -> dict[str, str | int]:
    """Liveness and database connectivity check."""
    db_path = get_settings().db_path
    init_db(db_path)
    with get_connection(db_path) as conn:
        record_count = int(conn.execute("SELECT COUNT(*) FROM billing_records").fetchone()[0])
        budget_count = int(conn.execute("SELECT COUNT(*) FROM budgets").fetchone()[0])
    return {
        "status": "ok",
        "service": "smart-cloud-cost-watchdog",
        "records": record_count,
        "budgets": budget_count,
    }


@app.get("/api/filters", tags=["analytics"])
def api_filter_options() -> dict[str, list[str]]:
    """Return distinct months, services, environments, and owners for dashboard filtering."""
    return get_filter_options()


@app.post(
    "/api/ingest/json",
    response_model=IngestResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_api_key)],
    tags=["ingestion"],
)
def api_ingest_json(payload: BillingBatchIn) -> IngestResponse:
    """Ingest a JSON batch of daily cloud billing and utilization records."""
    return ingest_records(payload.records)


@app.post(
    "/api/ingest/csv",
    response_model=IngestResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_api_key)],
    tags=["ingestion"],
)
async def api_ingest_csv(file: UploadFile = File(...)) -> IngestResponse:
    """Ingest a multipart CSV file of daily cloud billing and utilization records."""
    if file.filename and not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Only .csv files are supported.")
    raw_bytes = await file.read()
    records = parse_csv_bytes(raw_bytes)
    return ingest_records(records)


@app.post(
    "/api/ingest/seed",
    response_model=IngestResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_api_key)],
    tags=["ingestion"],
)
def api_seed_sample(reset: bool = Query(default=False)) -> IngestResponse:
    """Load the bundled realistic FinOps sample dataset and starter budgets."""
    return load_sample_dataset(reset=reset)


@app.delete(
    "/api/data",
    response_model=ClearDataResponse,
    dependencies=[Depends(require_api_key)],
    tags=["ingestion"],
)
def api_clear_data() -> ClearDataResponse:
    """Delete all billing records, budgets, and alerts."""
    with get_connection() as conn:
        alerts = int(conn.execute("DELETE FROM budget_alerts").rowcount)
        budgets = int(conn.execute("DELETE FROM budgets").rowcount)
        records = int(conn.execute("DELETE FROM billing_records").rowcount)
    return ClearDataResponse(
        deleted_records=records,
        deleted_budgets=budgets,
        deleted_alerts=alerts,
    )


@app.get("/api/spend/summary", response_model=SpendSummaryResponse, tags=["analytics"])
def api_spend_summary(
    month: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    service: str | None = Query(default=None),
    env: str | None = Query(default=None),
    owner: str | None = Query(default=None),
) -> SpendSummaryResponse:
    """Return multi-service, environment, owner, and daily time-series spend breakdown."""
    return get_spend_summary(month=month, service=service, env=env, owner=owner)


@app.get("/api/anomalies", response_model=AnomalyDetectionResponse, tags=["analytics"])
def api_detect_anomalies(
    month: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    service: str | None = Query(default=None),
    env: str | None = Query(default=None),
    owner: str | None = Query(default=None),
    z_threshold: float = Query(default=2.0, gt=0.5, le=10.0),
    rolling_window: int = Query(default=7, ge=3, le=30),
    rolling_multiplier: float = Query(default=1.6, gt=1.0, le=10.0),
) -> AnomalyDetectionResponse:
    """Detect spend spikes using prior-baseline Z-score and rolling-window thresholds."""
    return detect_spend_anomalies(
        month=month,
        service=service,
        env=env,
        owner=owner,
        z_threshold=z_threshold,
        rolling_window=rolling_window,
        rolling_multiplier=rolling_multiplier,
    )


@app.get(
    "/api/recommendations/idle",
    response_model=IdleRecommendationsResponse,
    tags=["optimization"],
)
def api_idle_recommendations(
    month: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    service: str | None = Query(default=None),
    env: str | None = Query(default=None),
    owner: str | None = Query(default=None),
    cpu_threshold: float = Query(default=15.0, gt=0.0, le=80.0),
    utilization_threshold: float = Query(default=20.0, gt=0.0, le=90.0),
) -> IdleRecommendationsResponse:
    """Detect idle/underutilized resources and compute right-sizing savings."""
    return analyze_idle_resources(
        month=month,
        service=service,
        env=env,
        owner=owner,
        cpu_threshold=cpu_threshold,
        utilization_threshold=utilization_threshold,
    )


@app.post(
    "/api/budgets",
    response_model=BudgetStatusOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_api_key)],
    tags=["budgets"],
)
def api_create_budget(payload: BudgetCreateIn) -> BudgetStatusOut:
    """Create a monthly budget and evaluate 50%/80%/100% threshold alerts."""
    return create_budget(payload)


@app.get("/api/budgets", response_model=list[BudgetStatusOut], tags=["budgets"])
def api_list_budgets(
    month: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
) -> list[BudgetStatusOut]:
    """List monthly budgets with live utilization and end-of-month projections."""
    return list_budgets(month=month)


@app.get("/api/budgets/{budget_id}", response_model=BudgetStatusOut, tags=["budgets"])
def api_get_budget(budget_id: int) -> BudgetStatusOut:
    """Fetch a single monthly budget status by ID."""
    return get_budget_status(budget_id)


@app.delete(
    "/api/budgets/{budget_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_api_key)],
    tags=["budgets"],
)
def api_delete_budget(budget_id: int) -> None:
    """Delete a monthly budget and its associated alerts."""
    delete_budget(budget_id)


@app.get("/api/alerts", response_model=list[BudgetAlertOut], tags=["alerts"])
def api_list_alerts(
    month: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    severity: str | None = Query(default=None),
    unacknowledged_only: bool = Query(default=False),
) -> list[BudgetAlertOut]:
    """List budget threshold alerts (50% info, 80% warning, 100% critical)."""
    return list_alerts(month=month, severity=severity, unacknowledged_only=unacknowledged_only)


@app.post(
    "/api/alerts/{alert_id}/acknowledge",
    response_model=BudgetAlertOut,
    dependencies=[Depends(require_api_key)],
    tags=["alerts"],
)
def api_acknowledge_alert(alert_id: int) -> BudgetAlertOut:
    """Acknowledge a budget threshold alert."""
    return acknowledge_alert(alert_id)


@app.get("/", include_in_schema=False)
def serve_index() -> FileResponse:
    """Serve the FinOps Watchdog single-page dashboard."""
    index_path = FRONTEND_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Frontend index.html not found.")
    return FileResponse(index_path)


if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")
