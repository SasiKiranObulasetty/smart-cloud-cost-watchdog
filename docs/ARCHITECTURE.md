# Architecture — Smart Cloud Cost Watchdog

## 1. System Overview
Smart Cloud Cost Watchdog is a modular FinOps telemetry, anomaly detection, and cloud cost-governance platform built with **FastAPI**, **SQLite**, **pandas**, and a vanilla **HTML/CSS/JS** dashboard served from `/`.

```mermaid
flowchart LR
    UI["FinOps Dashboard (/)"] -->|REST / Multipart| API["FastAPI App (backend/app.py)"]
    API --> ING["Ingestion & Validation (ingestion.py)"]
    API --> ANOM["Anomaly Detector (anomaly_detector.py)"]
    API --> IDLE["Idle Right-Sizing Optimizer (idle_optimizer.py)"]
    API --> BUD["Budget Tracker & Alerts (budget_tracker.py)"]
    ING -->|Parameterized SQL| DB[("SQLite (watchdog.db)")]
    ANOM -->|pandas DataFrame| DB
    IDLE -->|pandas DataFrame| DB
    BUD -->|Read Spend / Write Alerts| DB
    ING -->|Trigger Evaluation| BUD
```

## 2. Data Model (`backend/db.py`)
1. `billing_records`: Daily cost and utilization telemetry keyed by `usage_date`, `provider`, `service`, `resource_id`, `resource_type`, `env`, `owner`, `region`, `daily_cost` (`CHECK >= 0`), `usage_hours`, `cpu_utilization`, `memory_utilization`, `storage_utilization`, and `attached_state`.
2. `budgets`: Monthly spend caps scoped globally or filtered by `service`, `env`, and/or `owner`, unique per `(name, month)`.
3. `budget_alerts`: Idempotent threshold alerts at `50%` (`info`), `80%` (`warning`), and `100%` (`critical`) with acknowledgment tracking (`UNIQUE(budget_id, month, threshold_pct)`).

## 3. Core Algorithms
### 3.1 Spend Anomaly Detection (`backend/services/anomaly_detector.py`)
- Aggregates `daily_cost` by `(service, env, usage_date)` in ascending chronological order.
- Shifts prior observations by 1 day (`shift(1)`) so a spike never inflates its own reference window.
- Computes:
  - **Prior Expanding Z-Score**: `z = (cost - prior_mean) / effective_std`, where `effective_std` uses a safe floor (`max(prior_mean * 0.05, 1.0)`) if prior variance is zero.
  - **Rolling-Window Threshold**: compares `cost` against the prior `N`-day rolling mean (`cost / rolling_mean >= rolling_multiplier`).
- Flags anomalies whenever either or both methods fire, and classifies severity as `critical` vs `warning`.

### 3.2 Idle Resource Right-Sizing (`backend/services/idle_optimizer.py`)
- Aggregates mean CPU, memory, storage utilization, and daily cost per `resource_id` (`monthly_cost = avg_daily_cost * 30`).
- **Unattached Volumes / Orphaned Storage** (`attached_state == "unattached"` or storage utilization <= 5%): recommends **Snapshot & Delete** (`100%` monthly reclaim).
- **Idle Non-Prod Compute** (`cpu < 5%`, `mem < 10%`, `env` in `dev/staging/test/sandbox`): recommends **Off-Hours Hibernation** (`75%` savings).
- **Severely Underutilized Prod Compute** (`cpu < 5%`, `mem < 10%`): recommends **2-Tier Downsize** (`50%` savings).
- **Moderately Underutilized Compute** (`5% <= cpu < cpu_threshold`): recommends **1-Tier Right-Size** (`40%` savings).
- **Idle Provisioned APIs/Serverless**: recommends **Scale-to-Zero / Trim Provisioned Concurrency** (`50%` savings).

### 3.3 Monthly Budget Guardrails (`backend/services/budget_tracker.py`)
- Evaluates month-to-date spend against each budget's optional `(service, env, owner)` tags.
- Calculates end-of-month projection from observed active days: `(actual_spend / observed_days) * days_in_month`.
- Emits idempotent alerts when utilization crosses `50%`, `80%`, and `100%`.

## 4. API Surface
| Method | Path | Purpose |
| :--- | :--- | :--- |
| `GET` | `/health` | Service health & database counts |
| `GET` | `/api/filters` | Distinct months, services, envs, owners |
| `POST` | `/api/ingest/json` | Ingest validated JSON billing batch |
| `POST` | `/api/ingest/csv` | Upload & validate billing CSV |
| `POST` | `/api/ingest/seed` | Load bundled sample FinOps dataset |
| `DELETE` | `/api/data` | Clear workspace records, budgets, alerts |
| `GET` | `/api/spend/summary` | Multi-service, env, owner & daily breakdown |
| `GET` | `/api/anomalies` | Z-score & rolling-threshold spend spikes |
| `GET` | `/api/recommendations/idle` | Idle candidates & right-sizing savings |
| `POST` | `/api/budgets` | Create monthly budget & evaluate alerts |
| `GET` | `/api/budgets` | List budgets with live utilization |
| `GET` | `/api/budgets/{id}` | Get single budget status |
| `DELETE` | `/api/budgets/{id}` | Delete budget & cascade alerts |
| `GET` | `/api/alerts` | List 50%/80%/100% threshold alerts |
| `POST` | `/api/alerts/{id}/acknowledge` | Acknowledge an alert |
