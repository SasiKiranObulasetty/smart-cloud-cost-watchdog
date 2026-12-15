"""Spend anomaly detection using prior-baseline Z-score and rolling-window thresholds."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from backend.config import get_settings
from backend.models import AnomalyDetectionResponse, SpendAnomaly
from backend.services.ingestion import fetch_billing_dataframe


def detect_spend_anomalies(
    db_path: Path | None = None,
    month: str | None = None,
    service: str | None = None,
    env: str | None = None,
    owner: str | None = None,
    z_threshold: float | None = None,
    rolling_window: int | None = None,
    rolling_multiplier: float | None = None,
) -> AnomalyDetectionResponse:
    """Detect daily spend spikes per (service, env) using Z-score and rolling thresholds.

    Uses strictly prior days (shifted by 1) when computing baseline statistics so
    an extreme spike does not inflate its own reference window.
    """
    settings = get_settings()
    z_thresh = z_threshold if z_threshold is not None else settings.default_z_threshold
    window = rolling_window if rolling_window is not None else settings.default_rolling_window
    roll_mult = (
        rolling_multiplier
        if rolling_multiplier is not None
        else settings.default_rolling_multiplier
    )

    df = fetch_billing_dataframe(
        db_path=db_path,
        month=month,
        service=service,
        env=env,
        owner=owner,
    )
    if df.empty:
        return AnomalyDetectionResponse(
            z_threshold=z_thresh,
            rolling_window=window,
            rolling_multiplier=roll_mult,
            anomaly_count=0,
            anomalies=[],
        )

    daily = (
        df.groupby(["service", "env", "usage_date"], as_index=False)["daily_cost"]
        .sum()
        .sort_values(["service", "env", "usage_date"])
    )

    anomalies: list[SpendAnomaly] = []

    for (svc, environment), group in daily.groupby(["service", "env"]):
        grp = group.sort_values("usage_date").reset_index(drop=True)
        if len(grp) < 4:
            # Insufficient historical baseline for meaningful statistical spike detection.
            continue

        costs = grp["daily_cost"].astype(float)
        prior_costs = costs.shift(1)

        # Expanding prior mean/std up to t-1, requiring at least 3 prior observations.
        expanding_mean = prior_costs.expanding(min_periods=3).mean()
        expanding_std = prior_costs.expanding(min_periods=3).std(ddof=0)

        # Rolling window mean up to t-1.
        rolling_mean = prior_costs.rolling(window=window, min_periods=3).mean()

        for idx in range(3, len(grp)):
            cost = float(costs.iloc[idx])
            b_mean = float(expanding_mean.iloc[idx])
            b_std = float(expanding_std.iloc[idx]) if pd.notna(expanding_std.iloc[idx]) else 0.0
            r_mean = float(rolling_mean.iloc[idx]) if pd.notna(rolling_mean.iloc[idx]) else b_mean

            if b_mean <= 0 and cost <= 0:
                continue

            # Apply a 5% baseline floor so tiny 2-3% daily jitter on low-variance
            # workloads does not trigger false-positive Z-score alerts.
            effective_std = max(b_std, b_mean * 0.05, 1.0)
            z_score = (cost - b_mean) / effective_std if cost != b_mean else 0.0
            rolling_ratio = (cost / r_mean) if r_mean > 1e-6 else 1.0
            delta_pct = ((cost - r_mean) / r_mean * 100.0) if r_mean > 1e-6 else 0.0

            methods: list[str] = []
            if z_score >= z_thresh and cost > b_mean:
                methods.append("z_score")
            if rolling_ratio >= roll_mult and cost > r_mean:
                methods.append("rolling_threshold")

            if not methods:
                continue

            is_critical = (
                z_score >= z_thresh * 1.5
                or rolling_ratio >= roll_mult * 1.4
                or (len(methods) == 2 and delta_pct >= 100.0)
            )
            severity = "critical" if is_critical else "warning"

            explanation = (
                f"{svc} ({environment}) spent ${cost:,.2f} vs "
                f"${r_mean:,.2f} {window}d rolling avg (+{delta_pct:.1f}%, z={z_score:.2f})."
            )

            anomalies.append(
                SpendAnomaly(
                    usage_date=str(grp["usage_date"].iloc[idx]),
                    service=str(svc),
                    env=str(environment),
                    daily_cost=round(cost, 2),
                    baseline_mean=round(b_mean, 2),
                    baseline_std=round(b_std, 2),
                    rolling_mean=round(r_mean, 2),
                    z_score=round(z_score, 2),
                    rolling_ratio=round(rolling_ratio, 2),
                    delta_pct=round(delta_pct, 1),
                    detection_methods=methods,
                    severity=severity,
                    explanation=explanation,
                )
            )

    anomalies.sort(key=lambda a: (a.usage_date, a.z_score), reverse=True)

    return AnomalyDetectionResponse(
        z_threshold=z_thresh,
        rolling_window=window,
        rolling_multiplier=roll_mult,
        anomaly_count=len(anomalies),
        anomalies=anomalies,
    )
