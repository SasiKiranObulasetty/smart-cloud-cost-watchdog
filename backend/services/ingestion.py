"""CSV and JSON billing record ingestion, validation, and spend aggregation."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi import HTTPException
from pydantic import ValidationError

from backend.config import SAMPLE_CSV_PATH
from backend.db import get_connection
from backend.models import (
    BillingRecordIn,
    DailySpendPoint,
    IngestResponse,
    ServiceSpendItem,
    SpendSummaryResponse,
)

REQUIRED_CSV_COLUMNS = {
    "usage_date",
    "service",
    "resource_id",
    "env",
    "owner",
    "daily_cost",
    "cpu_utilization",
}


def _records_to_tuples(records: list[BillingRecordIn]) -> list[tuple[Any, ...]]:
    return [
        (
            r.usage_date.isoformat(),
            r.provider,
            r.service,
            r.resource_id,
            r.resource_type,
            r.env,
            r.owner,
            r.region,
            float(r.daily_cost),
            float(r.usage_hours),
            float(r.cpu_utilization),
            float(r.memory_utilization),
            float(r.storage_utilization),
            r.attached_state,
        )
        for r in records
    ]


def ingest_records(records: list[BillingRecordIn], db_path: Path | None = None) -> IngestResponse:
    """Persist validated billing records and re-evaluate monthly budget thresholds."""
    if not records:
        raise HTTPException(status_code=400, detail="No billing records provided.")

    insert_sql = """
        INSERT INTO billing_records (
            usage_date, provider, service, resource_id, resource_type,
            env, owner, region, daily_cost, usage_hours,
            cpu_utilization, memory_utilization, storage_utilization, attached_state
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """

    rows = _records_to_tuples(records)
    with get_connection(db_path) as conn:
        conn.executemany(insert_sql, rows)

    from backend.services.budget_tracker import evaluate_all_budgets

    affected_months = sorted({r.usage_date.strftime("%Y-%m") for r in records})
    new_alerts = 0
    for month in affected_months:
        new_alerts += evaluate_all_budgets(month=month, db_path=db_path)

    dates = sorted(r.usage_date.isoformat() for r in records)
    services = sorted({r.service for r in records})
    total_cost = round(sum(r.daily_cost for r in records), 2)

    return IngestResponse(
        inserted_count=len(records),
        total_cost_ingested=total_cost,
        services=services,
        date_range={"start": dates[0], "end": dates[-1]},
        alerts_triggered=new_alerts,
    )


def parse_csv_bytes(raw_bytes: bytes) -> list[BillingRecordIn]:
    """Parse and strictly validate uploaded CSV billing data via pandas + Pydantic."""
    if not raw_bytes or not raw_bytes.strip():
        raise HTTPException(status_code=400, detail="Uploaded CSV file is empty.")

    try:
        df = pd.read_csv(io.BytesIO(raw_bytes))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid CSV syntax: {exc}") from exc

    if df.empty:
        raise HTTPException(status_code=400, detail="CSV contains headers but no data rows.")

    df.columns = [str(c).strip().lower() for c in df.columns]
    missing = sorted(REQUIRED_CSV_COLUMNS - set(df.columns))
    if missing:
        raise HTTPException(
            status_code=422,
            detail=f"CSV missing required columns: {', '.join(missing)}",
        )

    defaults: dict[str, Any] = {
        "provider": "aws",
        "resource_type": "compute_vm",
        "region": "us-east-1",
        "usage_hours": 24.0,
        "memory_utilization": 0.0,
        "storage_utilization": 0.0,
        "attached_state": "attached",
    }
    for col, default_val in defaults.items():
        if col not in df.columns:
            df[col] = default_val
        else:
            df[col] = df[col].fillna(default_val)

    validated: list[BillingRecordIn] = []
    errors: list[str] = []
    for idx, row in df.iterrows():
        payload = {
            "usage_date": str(row["usage_date"]).strip(),
            "provider": str(row["provider"]).strip(),
            "service": str(row["service"]).strip(),
            "resource_id": str(row["resource_id"]).strip(),
            "resource_type": str(row["resource_type"]).strip(),
            "env": str(row["env"]).strip(),
            "owner": str(row["owner"]).strip(),
            "region": str(row["region"]).strip(),
            "daily_cost": row["daily_cost"],
            "usage_hours": row["usage_hours"],
            "cpu_utilization": row["cpu_utilization"],
            "memory_utilization": row["memory_utilization"],
            "storage_utilization": row["storage_utilization"],
            "attached_state": str(row["attached_state"]).strip().lower(),
        }
        try:
            validated.append(BillingRecordIn(**payload))
        except ValidationError as exc:
            first_err = exc.errors()[0]
            field = ".".join(str(x) for x in first_err.get("loc", []))
            errors.append(f"Row {int(idx) + 2} ({field}): {first_err.get('msg')}")
            if len(errors) >= 5:
                break

    if errors:
        raise HTTPException(status_code=422, detail="; ".join(errors))

    return validated


def fetch_billing_dataframe(
    db_path: Path | None = None,
    month: str | None = None,
    service: str | None = None,
    env: str | None = None,
    owner: str | None = None,
) -> pd.DataFrame:
    """Load filtered billing records into a pandas DataFrame using parameterized SQL."""
    clauses: list[str] = []
    params: list[Any] = []

    if month:
        clauses.append("strftime('%Y-%m', usage_date) = ?")
        params.append(month)
    if service:
        clauses.append("LOWER(service) = LOWER(?)")
        params.append(service.strip())
    if env:
        clauses.append("LOWER(env) = LOWER(?)")
        params.append(env.strip())
    if owner:
        clauses.append("LOWER(owner) = LOWER(?)")
        params.append(owner.strip())

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    query = f"""
        SELECT
            id, usage_date, provider, service, resource_id, resource_type,
            env, owner, region, daily_cost, usage_hours,
            cpu_utilization, memory_utilization, storage_utilization, attached_state
        FROM billing_records
        {where_sql}
        ORDER BY usage_date ASC, id ASC
    """

    with get_connection(db_path) as conn:
        rows = conn.execute(query, params).fetchall()

    if not rows:
        return pd.DataFrame(
            columns=[
                "id",
                "usage_date",
                "provider",
                "service",
                "resource_id",
                "resource_type",
                "env",
                "owner",
                "region",
                "daily_cost",
                "usage_hours",
                "cpu_utilization",
                "memory_utilization",
                "storage_utilization",
                "attached_state",
            ]
        )

    return pd.DataFrame([dict(r) for r in rows])


def _aggregate_dimension(df: pd.DataFrame, column: str, total_cost: float) -> list[ServiceSpendItem]:
    if df.empty:
        return []
    grouped = (
        df.groupby(column, as_index=False)
        .agg(
            total_cost=("daily_cost", "sum"),
            record_count=("id", "count"),
            avg_daily_cost=("daily_cost", "mean"),
        )
        .sort_values("total_cost", ascending=False)
    )
    items: list[ServiceSpendItem] = []
    for _, row in grouped.iterrows():
        cost = round(float(row["total_cost"]), 2)
        share = round((cost / total_cost * 100.0) if total_cost > 0 else 0.0, 2)
        items.append(
            ServiceSpendItem(
                key=str(row[column]),
                total_cost=cost,
                share_pct=share,
                record_count=int(row["record_count"]),
                avg_daily_cost=round(float(row["avg_daily_cost"]), 2),
            )
        )
    return items


def get_spend_summary(
    db_path: Path | None = None,
    month: str | None = None,
    service: str | None = None,
    env: str | None = None,
    owner: str | None = None,
) -> SpendSummaryResponse:
    """Compute multi-service, environment, owner, and daily spend breakdowns."""
    df = fetch_billing_dataframe(
        db_path=db_path,
        month=month,
        service=service,
        env=env,
        owner=owner,
    )
    if df.empty:
        return SpendSummaryResponse(
            total_cost=0.0,
            record_count=0,
            unique_resources=0,
            date_range={"start": None, "end": None},
            by_service=[],
            by_env=[],
            by_owner=[],
            daily_series=[],
        )

    total_cost = round(float(df["daily_cost"].sum()), 2)
    by_service = _aggregate_dimension(df, "service", total_cost)
    by_env = _aggregate_dimension(df, "env", total_cost)
    by_owner = _aggregate_dimension(df, "owner", total_cost)

    daily_grouped = (
        df.groupby(["usage_date", "service"], as_index=False)["daily_cost"]
        .sum()
        .sort_values("usage_date")
    )
    daily_map: dict[str, dict[str, float]] = {}
    for _, row in daily_grouped.iterrows():
        dt = str(row["usage_date"])
        svc = str(row["service"])
        daily_map.setdefault(dt, {})[svc] = round(float(row["daily_cost"]), 2)

    daily_series = [
        DailySpendPoint(
            usage_date=dt,
            total_cost=round(sum(svc_map.values()), 2),
            service_breakdown=svc_map,
        )
        for dt, svc_map in sorted(daily_map.items())
    ]

    return SpendSummaryResponse(
        total_cost=total_cost,
        record_count=int(len(df)),
        unique_resources=int(df["resource_id"].nunique()),
        date_range={
            "start": str(df["usage_date"].min()),
            "end": str(df["usage_date"].max()),
        },
        by_service=by_service,
        by_env=by_env,
        by_owner=by_owner,
        daily_series=daily_series,
    )


def get_filter_options(db_path: Path | None = None) -> dict[str, list[str]]:
    """Return distinct months, services, environments, and owners present in the database."""
    with get_connection(db_path) as conn:
        months = [
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT strftime('%Y-%m', usage_date) AS m FROM billing_records ORDER BY m DESC"
            ).fetchall()
        ]
        services = [
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT service FROM billing_records ORDER BY service ASC"
            ).fetchall()
        ]
        envs = [
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT env FROM billing_records ORDER BY env ASC"
            ).fetchall()
        ]
        owners = [
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT owner FROM billing_records ORDER BY owner ASC"
            ).fetchall()
        ]
    return {"months": months, "services": services, "envs": envs, "owners": owners}


def load_sample_dataset(db_path: Path | None = None, reset: bool = False) -> IngestResponse:
    """Load the bundled sample FinOps CSV dataset and seed starter budgets."""
    if not SAMPLE_CSV_PATH.exists():
        raise HTTPException(status_code=404, detail="Sample dataset file not found.")

    if reset:
        with get_connection(db_path) as conn:
            conn.execute("DELETE FROM budget_alerts")
            conn.execute("DELETE FROM budgets")
            conn.execute("DELETE FROM billing_records")

    raw_bytes = SAMPLE_CSV_PATH.read_bytes()
    records = parse_csv_bytes(raw_bytes)
    result = ingest_records(records, db_path=db_path)

    # Seed realistic monthly budgets for the latest month in sample data
    from backend.models import BudgetCreateIn
    from backend.services.budget_tracker import create_budget

    latest_month = result.date_range["end"][:7]
    starter_budgets = [
        BudgetCreateIn(
            name="Global Cloud Monthly Cap",
            month=latest_month,
            monthly_limit=11500.0,
        ),
        BudgetCreateIn(
            name="Production Compute Guardrail",
            month=latest_month,
            monthly_limit=3200.0,
            service="EC2 Compute",
            env="prod",
        ),
        BudgetCreateIn(
            name="Data Engineering Infra",
            month=latest_month,
            monthly_limit=3500.0,
            owner="data-eng",
        ),
    ]
    for b in starter_budgets:
        try:
            create_budget(b, db_path=db_path, ignore_duplicate=True)
        except HTTPException:
            pass

    return result
