"""Tests for monthly budget tracking, 50%/80%/100% alert severity triggers, and CRUD."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


def _ingest_spend(client: TestClient, date_str: str, cost: float, env: str = "prod", service: str = "EC2 Compute") -> None:
    payload = {
        "records": [
            {
                "usage_date": date_str,
                "service": service,
                "resource_id": f"i-{env}-01",
                "env": env,
                "owner": "platform-eng",
                "daily_cost": cost,
                "cpu_utilization": 50.0,
            }
        ]
    }
    assert client.post("/api/ingest/json", json=payload).status_code == 201


def test_budget_alert_severity_progression_50_80_100(client: TestClient) -> None:
    """Crossing 50%, 80%, and 100% of a monthly budget triggers info, warning, and critical alerts."""
    budget_resp = client.post(
        "/api/budgets",
        json={
            "name": "Prod Compute Cap",
            "month": "2026-12",
            "monthly_limit": 1000.0,
            "service": "EC2 Compute",
            "env": "prod",
        },
    )
    assert budget_resp.status_code == 201
    budget_id = budget_resp.json()["id"]
    assert budget_resp.json()["status"] == "healthy"

    # 1. Reach 55% -> triggers 50% info alert only
    _ingest_spend(client, "2026-12-01", 550.0)
    b55 = client.get(f"/api/budgets/{budget_id}").json()
    assert b55["status"] == "notice"
    assert b55["alerts_triggered"] == [50]

    # 2. Reach 85% -> triggers 80% warning alert (without duplicating 50%)
    _ingest_spend(client, "2026-12-02", 300.0)
    b85 = client.get(f"/api/budgets/{budget_id}").json()
    assert b85["status"] == "warning"
    assert b85["alerts_triggered"] == [50, 80]

    # 3. Reach 110% -> triggers 100% critical alert
    _ingest_spend(client, "2026-12-03", 250.0)
    b110 = client.get(f"/api/budgets/{budget_id}").json()
    assert b110["status"] == "exceeded"
    assert b110["utilization_pct"] == pytest.approx(110.0)
    assert b110["alerts_triggered"] == [50, 80, 100]

    alerts = client.get("/api/alerts", params={"month": "2026-12"}).json()
    assert len(alerts) == 3
    severity_by_pct = {a["threshold_pct"]: a["severity"] for a in alerts}
    assert severity_by_pct == {50: "info", 80: "warning", 100: "critical"}

    # Acknowledge critical alert and verify unacknowledged_only filter
    crit_alert = next(a for a in alerts if a["threshold_pct"] == 100)
    ack_resp = client.post(f"/api/alerts/{crit_alert['id']}/acknowledge")
    assert ack_resp.status_code == 200
    assert ack_resp.json()["acknowledged"] is True

    unack = client.get("/api/alerts", params={"unacknowledged_only": True}).json()
    assert len(unack) == 2


def test_budget_duplicate_and_not_found_errors(client: TestClient) -> None:
    """Duplicate budget returns 409; unknown budget/alert IDs return 404."""
    payload = {"name": "Global Cap", "month": "2026-12", "monthly_limit": 5000.0}
    first = client.post("/api/budgets", json=payload)
    assert first.status_code == 201
    budget_id = first.json()["id"]

    dup = client.post("/api/budgets", json=payload)
    assert dup.status_code == 409

    assert client.get("/api/budgets/999999").status_code == 404
    assert client.delete("/api/budgets/999999").status_code == 404
    assert client.post("/api/alerts/999999/acknowledge").status_code == 404

    assert client.delete(f"/api/budgets/{budget_id}").status_code == 204
    assert client.get(f"/api/budgets/{budget_id}").status_code == 404
