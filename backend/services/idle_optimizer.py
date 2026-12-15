"""Idle & underutilized cloud resource detector with right-sizing savings calculator."""

from __future__ import annotations

from pathlib import Path

from backend.config import get_settings
from backend.models import IdleRecommendationsResponse, IdleResourceRecommendation
from backend.services.ingestion import fetch_billing_dataframe

MONTHLY_DAYS = 30.0


def _classify_recommendation(
    resource_type: str,
    env: str,
    attached_state: str,
    avg_cpu: float,
    avg_mem: float,
    avg_storage: float,
    cpu_threshold: float,
    util_threshold: float,
) -> tuple[str, str, float, str] | None:
    """Return (action, tier, savings_ratio, rationale) if resource is idle/underutilized."""
    rtype = resource_type.lower()
    env_lower = env.lower()

    # 1. Unattached block storage volumes or orphaned disks -> 100% reclaimable.
    if attached_state == "unattached" or (
        any(tok in rtype for tok in ("volume", "disk", "ebs", "storage"))
        and avg_storage <= 5.0
        and avg_cpu <= 1.0
    ):
        return (
            "Snapshot & Delete Unattached Volume",
            "Decommission (0 B active)",
            1.0,
            f"Volume state is '{attached_state}' with {avg_storage:.1f}% utilization.",
        )

    # 2. Idle or runaway API/serverless provisioned capacity.
    if any(tok in rtype for tok in ("api", "serverless", "gateway", "lambda", "function")):
        if avg_cpu < cpu_threshold and max(avg_cpu, avg_mem) < util_threshold:
            return (
                "Switch to On-Demand / Trim Provisioned Concurrency",
                "Scale-to-Zero Tier",
                0.50,
                f"Low active throughput (CPU {avg_cpu:.1f}%, Mem {avg_mem:.1f}%) on provisioned endpoint.",
            )
        return None

    # 3. Compute VMs, Kubernetes nodes, and managed databases.
    peak_compute_util = max(avg_cpu, avg_mem)
    if avg_cpu < cpu_threshold and peak_compute_util < util_threshold:
        if avg_cpu < 5.0 and avg_mem < 10.0:
            if env_lower in {"dev", "staging", "test", "sandbox"}:
                return (
                    "Hibernate / Auto-Stop Non-Prod Idle Resource",
                    "Scheduled Off-Hours (75% cut)",
                    0.75,
                    f"Non-prod {env_lower} resource averaged {avg_cpu:.1f}% CPU and {avg_mem:.1f}% memory.",
                )
            return (
                "Right-Size 2 Tiers Down",
                "Half-vCPU / Memory-Matched Tier",
                0.50,
                f"Prod resource severely underutilized ({avg_cpu:.1f}% CPU, {avg_mem:.1f}% memory).",
            )

        return (
            "Right-Size 1 Tier Down",
            "Next-Smaller Instance Family",
            0.40,
            f"Sustained low utilization ({avg_cpu:.1f}% CPU, {avg_mem:.1f}% memory) below {cpu_threshold:.0f}% target.",
        )

    return None


def analyze_idle_resources(
    db_path: Path | None = None,
    month: str | None = None,
    service: str | None = None,
    env: str | None = None,
    owner: str | None = None,
    cpu_threshold: float | None = None,
    utilization_threshold: float | None = None,
) -> IdleRecommendationsResponse:
    """Identify idle/underutilized resources and compute projected monthly & annual savings."""
    settings = get_settings()
    cpu_thresh = cpu_threshold if cpu_threshold is not None else settings.idle_cpu_threshold
    util_thresh = (
        utilization_threshold
        if utilization_threshold is not None
        else settings.idle_utilization_threshold
    )

    df = fetch_billing_dataframe(
        db_path=db_path,
        month=month,
        service=service,
        env=env,
        owner=owner,
    )
    if df.empty:
        return IdleRecommendationsResponse(
            cpu_threshold=cpu_thresh,
            utilization_threshold=util_thresh,
            candidate_count=0,
            total_current_monthly_cost=0.0,
            total_monthly_savings=0.0,
            total_annual_savings=0.0,
            recommendations=[],
        )

    grouped = df.groupby("resource_id", as_index=False).agg(
        provider=("provider", "last"),
        service=("service", "last"),
        resource_type=("resource_type", "last"),
        env=("env", "last"),
        owner=("owner", "last"),
        region=("region", "last"),
        attached_state=("attached_state", "last"),
        observed_days=("usage_date", "nunique"),
        avg_cpu=("cpu_utilization", "mean"),
        avg_mem=("memory_utilization", "mean"),
        avg_storage=("storage_utilization", "mean"),
        avg_daily_cost=("daily_cost", "mean"),
    )

    recommendations: list[IdleResourceRecommendation] = []

    for _, row in grouped.iterrows():
        avg_cpu = float(row["avg_cpu"])
        avg_mem = float(row["avg_mem"])
        avg_storage = float(row["avg_storage"])
        attached_state = str(row["attached_state"])
        daily_cost = float(row["avg_daily_cost"])

        if daily_cost <= 0:
            continue

        decision = _classify_recommendation(
            resource_type=str(row["resource_type"]),
            env=str(row["env"]),
            attached_state=attached_state,
            avg_cpu=avg_cpu,
            avg_mem=avg_mem,
            avg_storage=avg_storage,
            cpu_threshold=cpu_thresh,
            util_threshold=util_thresh,
        )
        if decision is None:
            continue

        action, tier, savings_ratio, rationale = decision
        current_monthly = round(daily_cost * MONTHLY_DAYS, 2)
        monthly_savings = round(current_monthly * savings_ratio, 2)
        annual_savings = round(monthly_savings * 12.0, 2)
        observed_days = int(row["observed_days"])

        recommendations.append(
            IdleResourceRecommendation(
                resource_id=str(row["resource_id"]),
                provider=str(row["provider"]),
                service=str(row["service"]),
                resource_type=str(row["resource_type"]),
                env=str(row["env"]),
                owner=str(row["owner"]),
                region=str(row["region"]),
                attached_state=attached_state,
                observed_days=observed_days,
                avg_cpu_pct=round(avg_cpu, 1),
                avg_memory_pct=round(avg_mem, 1),
                avg_storage_pct=round(avg_storage, 1),
                current_daily_cost=round(daily_cost, 2),
                current_monthly_cost=current_monthly,
                recommended_action=action,
                recommended_tier=tier,
                estimated_monthly_savings=monthly_savings,
                estimated_annual_savings=annual_savings,
                savings_pct=round(savings_ratio * 100.0, 1),
                confidence="high" if observed_days >= 5 else "medium",
                rationale=rationale,
            )
        )

    recommendations.sort(key=lambda r: r.estimated_monthly_savings, reverse=True)

    total_current_monthly = round(sum(r.current_monthly_cost for r in recommendations), 2)
    total_monthly_savings = round(sum(r.estimated_monthly_savings for r in recommendations), 2)
    total_annual_savings = round(sum(r.estimated_annual_savings for r in recommendations), 2)

    return IdleRecommendationsResponse(
        cpu_threshold=cpu_thresh,
        utilization_threshold=util_thresh,
        candidate_count=len(recommendations),
        total_current_monthly_cost=total_current_monthly,
        total_monthly_savings=total_monthly_savings,
        total_annual_savings=total_annual_savings,
        recommendations=recommendations,
    )
