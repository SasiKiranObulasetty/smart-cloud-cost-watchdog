# Smart Cloud Cost Watchdog

A modular FinOps observability and cost-governance platform built with **FastAPI**, **SQLite**, **pandas**, and a responsive single-page dashboard (`/`) to prevent surprise cloud bills from idle VMs, unattached storage volumes, and runaway APIs.

---

## Overview & Problem

Engineering teams routinely leave non-production VMs running overnight, orphan unattached block storage volumes after decommissions, or miss sudden autoscaling and API traffic spikes until end-of-month invoices arrive. **Smart Cloud Cost Watchdog** ingests multi-service daily cloud billing and resource telemetry (`CSV` / `JSON`), detects statistical spend anomalies, identifies idle right-sizing savings, and enforces monthly budget guardrails with automated threshold alerting.

## Motivation & Objectives

- **Catch Runaway Spend Early:** Flag daily service spikes before they compound across a billing cycle using prior-baseline Z-score and rolling-window thresholds.
- **Eliminate Silent Waste:** Surface low-CPU compute instances, idle provisioned APIs, and unattached volumes with concrete monthly and annual savings estimates.
- **Enforce Team Accountability:** Track spend by `service`, `env`, and `owner` tags against monthly caps with automatic `50%` (`info`), `80%` (`warning`), and `100%` (`critical`) alerts.
- **Provide Zero-Friction Local & Container Deployment:** Ship a self-contained SQLite + FastAPI + static web application with ready-to-use deployment manifests.

## Key Features

- **Multi-Service CSV & JSON Ingestion:** Validates billing & utilization records via Pydantic v2 (`daily_cost >= 0`, `0 <= utilization <= 100`, required CSV headers) and stores them in SQLite using parameterized queries.
- **Spend Anomaly Detector:** Computes shifted (`t-1`) prior expanding Z-scores (with a 5% baseline std floor to prevent false positives on low-variance jitter) and N-day rolling-window ratios per `(service, env)`.
- **Idle Resource & Right-Sizing Optimizer:**
  - Unattached volumes (`attached_state="unattached"` or `<= 5%` storage utilization): `100%` monthly reclaim recommendation.
  - Severely idle non-prod compute (`< 5%` CPU, `< 10%` memory): `75%` off-hours hibernation savings.
  - Severely underutilized prod compute: `50%` two-tier right-sizing savings.
  - Moderately underutilized compute (`< 15%` CPU): `40%` one-tier downsize savings.
  - Idle provisioned APIs/serverless endpoints: `50%` scale-to-zero savings.
- **Monthly Budget Tracker & Alert Feed:** Supports global or tag-scoped (`service`, `env`, `owner`) budgets, end-of-month spend projections, idempotent `50%`/`80%`/`100%` threshold alerts, and alert acknowledgment.
- **Interactive FinOps UI (`/`):** Multi-service spend breakdown, SVG daily spend & anomaly timeline chart, budget progress bars, alerts feed, idle resource savings table, and CSV/JSON upload modal.

## Tech Stack

- **Backend:** Python, FastAPI, Pydantic v2, pandas, SQLite (`sqlite3` with parameterized queries)
- **Frontend:** Vanilla HTML5, CSS3, ES6 JavaScript, inline SVG time-series charting
- **Testing:** pytest, FastAPI `TestClient` (`httpx`)
- **Deployment:** Uvicorn, Docker, Docker Compose, Render blueprint (`deploy/`)

## Architecture

```mermaid
flowchart LR
    UI["FinOps Dashboard (/)"] -->|REST & Multipart CSV| API["FastAPI App (backend/app.py)"]
    API --> ING["Ingestion & Validation (services/ingestion.py)"]
    API --> ANOM["Anomaly Detector (services/anomaly_detector.py)"]
    API --> IDLE["Idle Optimizer (services/idle_optimizer.py)"]
    API --> BUD["Budget Tracker (services/budget_tracker.py)"]
    ING -->|Parameterized SQL| DB[("SQLite (watchdog.db)")]
    ANOM -->|pandas DataFrame| DB
    IDLE -->|pandas DataFrame| DB
    BUD -->|Spend Queries & Alerts| DB
    ING -->|Evaluate Thresholds| BUD
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for schema details, algorithm formulas, and the complete API endpoint reference.

## Directory Structure

```text
Smart_Cloud_Cost_Watchdog/
├── backend/
│   ├── __init__.py
│   ├── app.py                   # FastAPI routes, lifespan, optional X-API-Key guard, static mount
│   ├── config.py                # Environment-driven runtime configuration
│   ├── db.py                    # SQLite schema initialization and parameterized connection helper
│   ├── models.py                # Pydantic v2 request/response schemas
│   └── services/
│       ├── __init__.py
│       ├── anomaly_detector.py  # Prior-baseline Z-score & rolling-threshold spike detection
│       ├── budget_tracker.py    # Monthly budget CRUD, EOM projections, 50%/80%/100% alerts
│       ├── idle_optimizer.py    # Idle/unattached resource detection & right-sizing math
│       └── ingestion.py         # CSV/JSON validation, multi-dimensional spend summary, demo seeder
├── frontend/
│   ├── index.html               # Single-page FinOps dashboard
│   ├── styles.css               # Responsive dark-mode FinOps styling
│   └── app.js                   # Interactive API wiring, SVG charting, filters, upload modal
├── data/
│   ├── sample_cloud_billing.csv # 120-row multi-service sample dataset (zero PII)
│   └── sample_cloud_billing.json# Sample JSON batch payload
├── docs/
│   └── ARCHITECTURE.md          # Detailed architecture, formulas, and API specification
├── deploy/
│   ├── .env.example             # Sample environment configuration
│   ├── Dockerfile               # Python 3.12-slim container image definition
│   ├── docker-compose.yml       # Local container orchestration with persistent volume
│   └── render.yaml              # Render web service deployment manifest
├── tests/
│   ├── conftest.py              # Isolated tmp_path SQLite DB and TestClient fixtures
│   ├── test_anomaly_detector.py
│   ├── test_api_integration.py
│   ├── test_budget_tracker.py
│   ├── test_idle_optimizer.py
│   └── test_ingestion_and_validation.py
├── .gitignore
├── requirements.txt
└── README.md
```

## Prerequisites & Setup

- Python 3.11+ (verified on Python 3.14)
- Virtual environment with dependencies from `requirements.txt`:

```bash
python -m venv .venv
# Activate virtual environment:
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS/Linux:        source .venv/bin/activate

pip install -r requirements.txt
```

## Environment Variables

Copy `deploy/.env.example` to `.env` if you want to customize runtime behavior:

| Variable | Default | Description |
| :--- | :--- | :--- |
| `WATCHDOG_DB_PATH` | `./data/watchdog.db` | SQLite database file path |
| `WATCHDOG_API_KEY` | *(unset)* | Optional `X-API-Key` required on mutating endpoints (`401`/`403` when enabled) |
| `WATCHDOG_AUTO_SEED` | `false` | Set `true` to auto-load `data/sample_cloud_billing.csv` when DB is empty |
| `WATCHDOG_Z_THRESHOLD` | `2.0` | Default Z-score threshold for anomaly detection |
| `WATCHDOG_ROLLING_WINDOW` | `7` | Prior-day rolling window length |
| `WATCHDOG_ROLLING_MULTIPLIER` | `1.6` | Rolling mean spike multiplier |
| `WATCHDOG_IDLE_CPU_THRESHOLD` | `15.0` | Average CPU % ceiling for idle/underutilized compute |
| `WATCHDOG_IDLE_UTIL_THRESHOLD` | `20.0` | Peak CPU/Memory % ceiling for idle candidates |
| `WATCHDOG_LOG_LEVEL` | `INFO` | Application logging level |

## Verified Run & Test Commands

### Start the Application

```bash
uvicorn backend.app:app --host 127.0.0.1 --port 8000 --reload
```

Then open:
- Dashboard UI: `http://127.0.0.1:8000/` (click **Load Demo Dataset** to populate sample data immediately)
- Interactive OpenAPI Docs: `http://127.0.0.1:8000/docs`
- Health Check: `http://127.0.0.1:8000/health`

### Run the Test Suite

```bash
python -m pytest tests -v
```

**Verified Test Result:** `13 passed, 0 failed` (`pytest` across `test_anomaly_detector.py`, `test_api_integration.py`, `test_budget_tracker.py`, `test_idle_optimizer.py`, and `test_ingestion_and_validation.py` using isolated temporary SQLite databases via `tmp_path`).

## Deployment (`deploy/`)

Container and PaaS manifests are provided in `deploy/`:
- **Docker / Compose:** `deploy/Dockerfile` and `deploy/docker-compose.yml` configure Uvicorn on port `8000` with a persistent `/app/data` volume and `WATCHDOG_AUTO_SEED=true`. *(Note: container build/run was not executed locally because a Docker daemon is not installed on the local Windows host.)*
- **Render:** `deploy/render.yaml` defines a Python web service with `/health` healthchecks.

## Limitations

- **Single-Node SQLite Persistence:** Ideal for single-instance FinOps teams and portfolios; high-concurrency multi-tenant production deployments should swap `backend/db.py` to PostgreSQL.
- **Heuristic Right-Sizing Ratios:** Savings estimates (`40%`, `50%`, `75%`, `100%`) use standard tier-reduction ratios rather than live cloud provider SKU pricing APIs.
- **CSV/JSON Ingestion Only:** Designed for exported billing/telemetry CSV or JSON feeds rather than direct IAM/Billing API polling.
