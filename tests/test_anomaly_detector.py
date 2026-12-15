"""Tests for Z-score and rolling-threshold spend anomaly detection."""

from __future__ import annotations

from fastapi.testclient import TestClient


def _seed_series(client: TestClient, service: str, env: str, costs: list[float]) -> None:
    records = [
        {
            "usage_date": f"2026-12-{day:02d}",
            "service": service,
            "resource_id": f"res-{service.lower().replace(' ', '-')}",
            "resource_type": "compute_vm",
            "env": env,
            "owner": "platform-eng",
            "daily_cost": cost,
            "cpu_utilization": 50.0,
        }
        for day, cost in enumerate(costs, start=1)
    ]
    resp = client.post("/api/ingest/json", json={"records": records})
    assert resp.status_code == 201


def test_spend_anomaly_spike_detected_by_both_z_score_and_rolling(client: TestClient) -> None:
    """A sudden runaway spend spike should trigger both Z-score and rolling-threshold flags."""
    baseline = [100.0, 102.0, 98.0, 101.0, 99.0, 100.0, 103.0]
    _seed_series(client, "EC2 Compute", "prod", baseline + [410.0])

    resp = client.get("/api/anomalies", params={"z_threshold": 2.0, "rolling_multiplier": 1.6})
    assert resp.status_code == 200
    payload = resp.json()

    assert payload["anomaly_count"] == 1
    spike = payload["anomalies"][0]
    assert spike["usage_date"] == "2026-12-08"
    assert spike["daily_cost"] == 410.0
    assert spike["severity"] == "critical"
    assert "z_score" in spike["detection_methods"]
    assert "rolling_threshold" in spike["detection_methods"]
    assert spike["z_score"] > 10.0
    assert spike["rolling_ratio"] > 3.5


def test_steady_baseline_produces_no_false_positives(client: TestClient) -> None:
    """Flat or gently varying baseline spend must yield zero spend anomalies."""
    steady = [100.0, 102.0, 99.0, 101.0, 100.0, 103.0, 98.0, 101.0]
    _seed_series(client, "RDS Postgres", "prod", steady)

    resp = client.get("/api/anomalies")
    assert resp.status_code == 200
    assert resp.json()["anomaly_count"] == 0


def test_constant_baseline_spike_is_caught_without_zero_division(client: TestClient) -> None:
    """Constant prior daily cost followed by a spike must not divide by zero."""
    _seed_series(client, "API Gateway", "prod", [50.0, 50.0, 50.0, 50.0, 220.0])

    resp = client.get("/api/anomalies")
    assert resp.status_code == 200
    data = resp.json()
    assert data["anomaly_count"] == 1
    assert data["anomalies"][0]["usage_date"] == "2026-12-05"
    assert data["anomalies"][0]["baseline_std"] == 0.0
    assert data["anomalies"][0]["rolling_ratio"] == 4.4


def test_short_history_does_not_error(client: TestClient) -> None:
    """Fewer than 4 days of history should gracefully return zero anomalies."""
    _seed_series(client, "S3 Storage", "dev", [10.0, 12.0, 80.0])

    resp = client.get("/api/anomalies")
    assert resp.status_code == 200
    assert resp.json()["anomaly_count"] == 0
