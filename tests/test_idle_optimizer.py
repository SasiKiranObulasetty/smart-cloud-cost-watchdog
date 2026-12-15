"""Tests for idle/underutilized resource detection and right-sizing savings math."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


def test_idle_resource_savings_math_across_tiers(client: TestClient) -> None:
    """Verify exact monthly & annual savings math for unattached, non-prod idle, and 1-tier right-sizing."""
    records = [
        # 1. Unattached EBS volume: $20/day -> $600/mo -> 100% reclaim = $600/mo, $7200/yr
        {
            "usage_date": "2026-12-01",
            "service": "EBS Storage",
            "resource_id": "vol-unattached-01",
            "resource_type": "block_volume",
            "env": "dev",
            "owner": "data-eng",
            "daily_cost": 20.0,
            "cpu_utilization": 0.0,
            "memory_utilization": 0.0,
            "storage_utilization": 0.0,
            "attached_state": "unattached",
        },
        # 2. Severely idle staging VM (CPU 3%, Mem 6%): $40/day -> $1200/mo -> 75% savings = $900/mo, $10800/yr
        {
            "usage_date": "2026-12-01",
            "service": "EC2 Compute",
            "resource_id": "i-stg-idle-01",
            "resource_type": "compute_vm",
            "env": "staging",
            "owner": "ml-ops",
            "daily_cost": 40.0,
            "cpu_utilization": 3.0,
            "memory_utilization": 6.0,
            "attached_state": "idle",
        },
        # 3. Moderately underutilized prod VM (CPU 10%, Mem 14%): $50/day -> $1500/mo -> 40% savings = $600/mo, $7200/yr
        {
            "usage_date": "2026-12-01",
            "service": "EC2 Compute",
            "resource_id": "i-prod-under-01",
            "resource_type": "compute_vm",
            "env": "prod",
            "owner": "checkout-team",
            "daily_cost": 50.0,
            "cpu_utilization": 10.0,
            "memory_utilization": 14.0,
            "attached_state": "attached",
        },
        # 4. Healthy prod VM (CPU 65%, Mem 72%): should NOT be flagged
        {
            "usage_date": "2026-12-01",
            "service": "EC2 Compute",
            "resource_id": "i-prod-healthy-01",
            "resource_type": "compute_vm",
            "env": "prod",
            "owner": "platform-eng",
            "daily_cost": 100.0,
            "cpu_utilization": 65.0,
            "memory_utilization": 72.0,
            "attached_state": "attached",
        },
    ]
    assert client.post("/api/ingest/json", json={"records": records}).status_code == 201

    resp = client.get("/api/recommendations/idle")
    assert resp.status_code == 200
    data = resp.json()

    assert data["candidate_count"] == 3
    by_id = {r["resource_id"]: r for r in data["recommendations"]}
    assert "i-prod-healthy-01" not in by_id

    assert by_id["vol-unattached-01"]["estimated_monthly_savings"] == pytest.approx(600.0)
    assert by_id["vol-unattached-01"]["estimated_annual_savings"] == pytest.approx(7200.0)
    assert by_id["vol-unattached-01"]["savings_pct"] == pytest.approx(100.0)

    assert by_id["i-stg-idle-01"]["estimated_monthly_savings"] == pytest.approx(900.0)
    assert by_id["i-stg-idle-01"]["estimated_annual_savings"] == pytest.approx(10800.0)
    assert by_id["i-stg-idle-01"]["savings_pct"] == pytest.approx(75.0)

    assert by_id["i-prod-under-01"]["estimated_monthly_savings"] == pytest.approx(600.0)
    assert by_id["i-prod-under-01"]["savings_pct"] == pytest.approx(40.0)

    assert data["total_monthly_savings"] == pytest.approx(2100.0)
    assert data["total_annual_savings"] == pytest.approx(25200.0)
