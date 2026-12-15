"""Monthly budget tracking and 50%/80%/100% threshold alert engine."""

from __future__ import annotations

import calendar
import sqlite3
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from backend.db import get_connection
from backend.models import BudgetAlertOut, BudgetCreateIn, BudgetStatusOut

THRESHOLD_LEVELS: list[tuple[int, str]] = [
    (50, "info"),
    (80, "warning"),
    (100, "critical"),
]


def _days_in_month(month: str) -> int:
    year_str, month_str = month.split("-")
    return calendar.monthrange(int(year_str), int(month_str))[1]


def _compute_budget_spend(
    conn: sqlite3.Connection,
    month: str,
    service: str | None,
    env: str | None,
    owner: str | None,
) -> tuple[float, int]:
    """Return (actual_spend, observed_days) for the given budget scope."""
    clauses = ["strftime('%Y-%m', usage_date) = ?"]
    params: list[Any] = [month]

    if service:
        clauses.append("LOWER(service) = LOWER(?)")
        params.append(service)
    if env:
        clauses.append("LOWER(env) = LOWER(?)")
        params.append(env)
    if owner:
        clauses.append("LOWER(owner) = LOWER(?)")
        params.append(owner)

    sql = f"""
        SELECT
            COALESCE(SUM(daily_cost), 0.0) AS total_spend,
            COUNT(DISTINCT usage_date) AS observed_days
        FROM billing_records
        WHERE {' AND '.join(clauses)}
    """
    row = conn.execute(sql, params).fetchone()
    return float(row["total_spend"]), int(row["observed_days"])


def _evaluate_budget_row(conn: sqlite3.Connection, budget_row: sqlite3.Row) -> int:
    """Evaluate a single budget row and insert crossed 50%/80%/100% alerts idempotently."""
    budget_id = int(budget_row["id"])
    name = str(budget_row["name"])
    month = str(budget_row["month"])
    monthly_limit = float(budget_row["monthly_limit"])

    actual_spend, _ = _compute_budget_spend(
        conn,
        month=month,
        service=budget_row["service"],
        env=budget_row["env"],
        owner=budget_row["owner"],
    )
    utilization_pct = (actual_spend / monthly_limit * 100.0) if monthly_limit > 0 else 0.0

    created_count = 0
    for threshold_pct, severity in THRESHOLD_LEVELS:
        if utilization_pct >= threshold_pct:
            message = (
                f"[{severity.upper()}] Budget '{name}' ({month}) reached "
                f"{utilization_pct:.1f}% (${actual_spend:,.2f} / ${monthly_limit:,.2f}), "
                f"crossing {threshold_pct}% threshold."
            )
            cursor = conn.execute(
                """
                INSERT OR IGNORE INTO budget_alerts (
                    budget_id, month, threshold_pct, severity,
                    actual_spend, monthly_limit, utilization_pct, message
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    budget_id,
                    month,
                    threshold_pct,
                    severity,
                    round(actual_spend, 2),
                    round(monthly_limit, 2),
                    round(utilization_pct, 2),
                    message,
                ),
            )
            if cursor.rowcount > 0:
                created_count += 1
    return created_count


def evaluate_all_budgets(month: str | None = None, db_path: Path | None = None) -> int:
    """Evaluate all configured budgets (optionally for a specific month) and return new alert count."""
    with get_connection(db_path) as conn:
        if month:
            rows = conn.execute("SELECT * FROM budgets WHERE month = ?", (month,)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM budgets").fetchall()

        total_created = 0
        for row in rows:
            total_created += _evaluate_budget_row(conn, row)
    return total_created


def create_budget(
    payload: BudgetCreateIn,
    db_path: Path | None = None,
    ignore_duplicate: bool = False,
) -> BudgetStatusOut:
    """Create a monthly budget and immediately evaluate threshold alerts."""
    with get_connection(db_path) as conn:
        try:
            cursor = conn.execute(
                """
                INSERT INTO budgets (name, month, monthly_limit, service, env, owner)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    payload.name.strip(),
                    payload.month,
                    float(payload.monthly_limit),
                    payload.service,
                    payload.env.lower() if payload.env else None,
                    payload.owner,
                ),
            )
            budget_id = int(cursor.lastrowid)
        except sqlite3.IntegrityError as exc:
            if ignore_duplicate:
                existing = conn.execute(
                    "SELECT id FROM budgets WHERE name = ? AND month = ?",
                    (payload.name.strip(), payload.month),
                ).fetchone()
                budget_id = int(existing["id"])
            else:
                raise HTTPException(
                    status_code=409,
                    detail=f"Budget '{payload.name}' already exists for month {payload.month}.",
                ) from exc

        row = conn.execute("SELECT * FROM budgets WHERE id = ?", (budget_id,)).fetchone()
        _evaluate_budget_row(conn, row)

    return get_budget_status(budget_id, db_path=db_path)


def _row_to_budget_status(conn: sqlite3.Connection, row: sqlite3.Row) -> BudgetStatusOut:
    budget_id = int(row["id"])
    month = str(row["month"])
    monthly_limit = float(row["monthly_limit"])

    actual_spend, observed_days = _compute_budget_spend(
        conn,
        month=month,
        service=row["service"],
        env=row["env"],
        owner=row["owner"],
    )
    utilization_pct = round((actual_spend / monthly_limit * 100.0) if monthly_limit > 0 else 0.0, 2)
    remaining = round(monthly_limit - actual_spend, 2)

    if observed_days > 0:
        projected = round((actual_spend / observed_days) * _days_in_month(month), 2)
    else:
        projected = 0.0

    if utilization_pct >= 100.0:
        status = "exceeded"
    elif utilization_pct >= 80.0:
        status = "warning"
    elif utilization_pct >= 50.0:
        status = "notice"
    else:
        status = "healthy"

    alert_rows = conn.execute(
        "SELECT threshold_pct FROM budget_alerts WHERE budget_id = ? ORDER BY threshold_pct ASC",
        (budget_id,),
    ).fetchall()

    return BudgetStatusOut(
        id=budget_id,
        name=str(row["name"]),
        month=month,
        monthly_limit=round(monthly_limit, 2),
        service=row["service"],
        env=row["env"],
        owner=row["owner"],
        actual_spend=round(actual_spend, 2),
        remaining_budget=remaining,
        utilization_pct=utilization_pct,
        projected_monthly_spend=projected,
        status=status,
        alerts_triggered=[int(a["threshold_pct"]) for a in alert_rows],
        created_at=str(row["created_at"]),
    )


def get_budget_status(budget_id: int, db_path: Path | None = None) -> BudgetStatusOut:
    """Return live utilization status for a single budget."""
    with get_connection(db_path) as conn:
        row = conn.execute("SELECT * FROM budgets WHERE id = ?", (budget_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Budget {budget_id} not found.")
        return _row_to_budget_status(conn, row)


def list_budgets(month: str | None = None, db_path: Path | None = None) -> list[BudgetStatusOut]:
    """List all budgets with live month-to-date utilization and projections."""
    with get_connection(db_path) as conn:
        if month:
            rows = conn.execute(
                "SELECT * FROM budgets WHERE month = ? ORDER BY month DESC, id DESC",
                (month,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM budgets ORDER BY month DESC, id DESC").fetchall()

        return [_row_to_budget_status(conn, r) for r in rows]


def delete_budget(budget_id: int, db_path: Path | None = None) -> None:
    """Delete a budget and cascade-remove its alerts."""
    with get_connection(db_path) as conn:
        cursor = conn.execute("DELETE FROM budgets WHERE id = ?", (budget_id,))
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail=f"Budget {budget_id} not found.")


def list_alerts(
    month: str | None = None,
    severity: str | None = None,
    unacknowledged_only: bool = False,
    db_path: Path | None = None,
) -> list[BudgetAlertOut]:
    """List generated budget threshold alerts."""
    clauses: list[str] = []
    params: list[Any] = []

    if month:
        clauses.append("a.month = ?")
        params.append(month)
    if severity:
        clauses.append("LOWER(a.severity) = LOWER(?)")
        params.append(severity)
    if unacknowledged_only:
        clauses.append("a.acknowledged = 0")

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = f"""
        SELECT
            a.id, a.budget_id, b.name AS budget_name, a.month,
            a.threshold_pct, a.severity, a.actual_spend, a.monthly_limit,
            a.utilization_pct, a.message, a.acknowledged, a.triggered_at
        FROM budget_alerts a
        JOIN budgets b ON b.id = a.budget_id
        {where_sql}
        ORDER BY a.threshold_pct DESC, a.triggered_at DESC, a.id DESC
    """
    with get_connection(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()

    return [
        BudgetAlertOut(
            id=int(r["id"]),
            budget_id=int(r["budget_id"]),
            budget_name=str(r["budget_name"]),
            month=str(r["month"]),
            threshold_pct=int(r["threshold_pct"]),
            severity=str(r["severity"]),
            actual_spend=float(r["actual_spend"]),
            monthly_limit=float(r["monthly_limit"]),
            utilization_pct=float(r["utilization_pct"]),
            message=str(r["message"]),
            acknowledged=bool(r["acknowledged"]),
            triggered_at=str(r["triggered_at"]),
        )
        for r in rows
    ]


def acknowledge_alert(alert_id: int, db_path: Path | None = None) -> BudgetAlertOut:
    """Mark an alert as acknowledged."""
    with get_connection(db_path) as conn:
        cursor = conn.execute(
            "UPDATE budget_alerts SET acknowledged = 1 WHERE id = ?",
            (alert_id,),
        )
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail=f"Alert {alert_id} not found.")

        row = conn.execute(
            """
            SELECT
                a.id, a.budget_id, b.name AS budget_name, a.month,
                a.threshold_pct, a.severity, a.actual_spend, a.monthly_limit,
                a.utilization_pct, a.message, a.acknowledged, a.triggered_at
            FROM budget_alerts a
            JOIN budgets b ON b.id = a.budget_id
            WHERE a.id = ?
            """,
            (alert_id,),
        ).fetchone()

    return BudgetAlertOut(
        id=int(row["id"]),
        budget_id=int(row["budget_id"]),
        budget_name=str(row["budget_name"]),
        month=str(row["month"]),
        threshold_pct=int(row["threshold_pct"]),
        severity=str(row["severity"]),
        actual_spend=float(row["actual_spend"]),
        monthly_limit=float(row["monthly_limit"]),
        utilization_pct=float(row["utilization_pct"]),
        message=str(row["message"]),
        acknowledged=bool(row["acknowledged"]),
        triggered_at=str(row["triggered_at"]),
    )
