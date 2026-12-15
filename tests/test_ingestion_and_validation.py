"""Tests for CSV/JSON ingestion, validation, negative cost rejection, and spend breakdown."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_negative_cost_rejected_in_json_and_csv(client: TestClient) -> None:
    """Negative daily_cost must be rejected with HTTP 422 in both JSON and CSV ingestion."""
    bad_json = {
        "records": [
            {
                "usage_date": "2026-12-01",
                "service": "EC2 Compute",
                "resource_id": "i-neg-01",
                "env": "dev",
                "owner": "platform-eng",
                "daily_cost": -15.25,
                "cpu_utilization": 12.0,
            }
        ]
    }
    resp_json = client.post("/api/ingest/json", json=bad_json)
    assert resp_json.status_code == 422

    bad_csv = (
        "usage_date,service,resource_id,env,owner,daily_cost,cpu_utilization\n"
        "2026-12-01,EC2 Compute,i-neg-02,dev,platform-eng,-42.0,10.0\n"
    )
    resp_csv = client.post(
        "/api/ingest/csv",
        files={"file": ("billing.csv", bad_csv.encode("utf-8"), "text/csv")},
    )
    assert resp_csv.status_code == 422
    assert "daily_cost" in resp_csv.json()["detail"]


def test_invalid_utilization_and_missing_columns_rejected(client: TestClient) -> None:
    """CPU utilization > 100% and missing required CSV columns must be rejected with 422."""
    over_cpu = {
        "records": [
            {
                "usage_date": "2026-12-01",
                "service": "EC2 Compute",
                "resource_id": "i-cpu-120",
                "env": "prod",
                "owner": "platform-eng",
                "daily_cost": 25.0,
                "cpu_utilization": 125.0,
            }
        ]
    }
    assert client.post("/api/ingest/json", json=over_cpu).status_code == 422

    missing_col_csv = "usage_date,service,daily_cost\n2026-12-01,EC2 Compute,25.0\n"
    resp = client.post(
        "/api/ingest/csv",
        files={"file": ("bad.csv", missing_col_csv.encode("utf-8"), "text/csv")},
    )
    assert resp.status_code == 422
    assert "missing required columns" in resp.json()["detail"].lower()


def test_non_csv_extension_and_empty_csv_rejected(client: TestClient) -> None:
    """Non-CSV filenames and empty CSV files must return HTTP 400."""
    resp_ext = client.post(
        "/api/ingest/csv",
        files={"file": ("billing.txt", b"a,b\n1,2\n", "text/plain")},
    )
    assert resp_ext.status_code == 400

    resp_empty = client.post(
        "/api/ingest/csv",
        files={"file": ("empty.csv", b"   ", "text/csv")},
    )
    assert resp_empty.status_code == 400


def test_csv_ingestion_and_multi_dimensional_spend_summary(client: TestClient) -> None:
    """Ingesting valid CSV records populates multi-service, env, and owner spend breakdowns."""
    csv_payload = (
        "usage_date,service,resource_id,resource_type,env,owner,daily_cost,cpu_utilization,memory_utilization,attached_state\n"
        "2026-12-01,EC2 Compute,i-01,compute_vm,prod,platform-eng,120.0,65.0,70.0,attached\n"
        "2026-12-01,RDS Postgres,db-01,managed_db,prod,data-eng,80.0,55.0,60.0,attached\n"
        "2026-12-02,EC2 Compute,i-02,compute_vm,dev,ml-ops,50.0,8.0,10.0,idle\n"
    )
    ingest_resp = client.post(
        "/api/ingest/csv",
        files={"file": ("valid.csv", csv_payload.encode("utf-8"), "text/csv")},
    )
    assert ingest_resp.status_code == 201
    data = ingest_resp.json()
    assert data["inserted_count"] == 3
    assert data["total_cost_ingested"] == 250.0

    summary = client.get("/api/spend/summary").json()
    assert summary["total_cost"] == 250.0
    assert summary["record_count"] == 3
    assert summary["unique_resources"] == 3
    assert summary["by_service"][0]["key"] == "EC2 Compute"
    assert summary["by_service"][0]["total_cost"] == 170.0
    assert summary["by_service"][0]["share_pct"] == 68.0

    prod_summary = client.get("/api/spend/summary", params={"env": "prod"}).json()
    assert prod_summary["total_cost"] == 200.0
