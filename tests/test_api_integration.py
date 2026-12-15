"""End-to-end API, static UI, seed workflow, and optional API-key auth tests."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


def test_end_to_end_seed_analytics_and_frontend(client: TestClient) -> None:
    """Verify /health, / static HTML, seed dataset analytics, and workspace clearing."""
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert "Smart Cloud Cost Watchdog" in index_resp.text

    seed_resp = client.post("/api/ingest/seed", params={"reset": True})
    assert seed_resp.status_code == 201
    assert seed_resp.json()["inserted_count"] == 120

    summary = client.get("/api/spend/summary").json()
    assert summary["record_count"] == 120
    assert summary["total_cost"] > 0

    anomalies = client.get("/api/anomalies").json()
    assert anomalies["anomaly_count"] >= 2

    idle = client.get("/api/recommendations/idle").json()
    assert idle["candidate_count"] >= 3
    assert idle["total_monthly_savings"] > 0

    budgets = client.get("/api/budgets").json()
    assert len(budgets) == 3

    alerts = client.get("/api/alerts").json()
    assert len(alerts) >= 4

    cleared = client.delete("/api/data")
    assert cleared.status_code == 200
    assert cleared.json()["deleted_records"] == 120


def test_optional_api_key_auth_enforcement(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When WATCHDOG_API_KEY is set, mutating endpoints return 401/403 without valid key."""
    monkeypatch.setenv("WATCHDOG_API_KEY", "super-secret-finops-key")

    # Missing header -> 401
    r_missing = client.post("/api/ingest/seed")
    assert r_missing.status_code == 401

    # Wrong key -> 403
    r_wrong = client.post("/api/ingest/seed", headers={"X-API-Key": "wrong-key"})
    assert r_wrong.status_code == 403

    # Correct key -> 201
    r_ok = client.post(
        "/api/ingest/seed",
        headers={"X-API-Key": "super-secret-finops-key"},
    )
    assert r_ok.status_code == 201
