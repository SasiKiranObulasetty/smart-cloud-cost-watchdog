"""Pydantic v2 schemas for billing ingestion, anomaly detection, idle optimization, and budgets."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class BillingRecordIn(BaseModel):
    """Single daily cloud billing and resource telemetry record."""

    usage_date: date
    provider: str = Field(default="aws", min_length=1, max_length=32)
    service: str = Field(..., min_length=1, max_length=64)
    resource_id: str = Field(..., min_length=1, max_length=128)
    resource_type: str = Field(default="compute_vm", min_length=1, max_length=64)
    env: str = Field(..., min_length=1, max_length=32)
    owner: str = Field(..., min_length=1, max_length=64)
    region: str = Field(default="us-east-1", min_length=1, max_length=48)
    daily_cost: float = Field(..., ge=0.0, description="Daily cost in USD; negative costs are rejected.")
    usage_hours: float = Field(default=24.0, ge=0.0, le=24.0)
    cpu_utilization: float = Field(..., ge=0.0, le=100.0)
    memory_utilization: float = Field(default=0.0, ge=0.0, le=100.0)
    storage_utilization: float = Field(default=0.0, ge=0.0, le=100.0)
    attached_state: Literal["attached", "unattached", "idle", "active"] = "attached"

    @field_validator("provider", "service", "resource_id", "resource_type", "env", "owner", "region")
    @classmethod
    def strip_non_empty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field cannot be blank or whitespace-only.")
        return cleaned

    @field_validator("env")
    @classmethod
    def normalize_env(cls, value: str) -> str:
        return value.strip().lower()


class BillingBatchIn(BaseModel):
    """Batch JSON payload for billing record ingestion."""

    records: list[BillingRecordIn] = Field(..., min_length=1, max_length=5000)


class IngestResponse(BaseModel):
    """Summary returned after ingesting CSV or JSON records."""

    inserted_count: int
    total_cost_ingested: float
    services: list[str]
    date_range: dict[str, str]
    alerts_triggered: int = 0


class ServiceSpendItem(BaseModel):
    """Aggregated spend breakdown item."""

    key: str
    total_cost: float
    share_pct: float
    record_count: int
    avg_daily_cost: float


class DailySpendPoint(BaseModel):
    """Daily spend data point for charts."""

    usage_date: str
    total_cost: float
    service_breakdown: dict[str, float]


class SpendSummaryResponse(BaseModel):
    """Comprehensive multi-dimensional spend breakdown."""

    total_cost: float
    record_count: int
    unique_resources: int
    date_range: dict[str, str | None]
    by_service: list[ServiceSpendItem]
    by_env: list[ServiceSpendItem]
    by_owner: list[ServiceSpendItem]
    daily_series: list[DailySpendPoint]


class SpendAnomaly(BaseModel):
    """Detected spend spike from Z-score and/or rolling-threshold analysis."""

    usage_date: str
    service: str
    env: str
    daily_cost: float
    baseline_mean: float
    baseline_std: float
    rolling_mean: float
    z_score: float
    rolling_ratio: float
    delta_pct: float
    detection_methods: list[str]
    severity: Literal["warning", "critical"]
    explanation: str


class AnomalyDetectionResponse(BaseModel):
    """Response wrapper for spend anomaly detection."""

    z_threshold: float
    rolling_window: int
    rolling_multiplier: float
    anomaly_count: int
    anomalies: list[SpendAnomaly]


class IdleResourceRecommendation(BaseModel):
    """Underutilized or unattached resource candidate with right-sizing savings."""

    resource_id: str
    provider: str
    service: str
    resource_type: str
    env: str
    owner: str
    region: str
    attached_state: str
    observed_days: int
    avg_cpu_pct: float
    avg_memory_pct: float
    avg_storage_pct: float
    current_daily_cost: float
    current_monthly_cost: float
    recommended_action: str
    recommended_tier: str
    estimated_monthly_savings: float
    estimated_annual_savings: float
    savings_pct: float
    confidence: Literal["high", "medium"]
    rationale: str


class IdleRecommendationsResponse(BaseModel):
    """Aggregated idle resource savings report."""

    cpu_threshold: float
    utilization_threshold: float
    candidate_count: int
    total_current_monthly_cost: float
    total_monthly_savings: float
    total_annual_savings: float
    recommendations: list[IdleResourceRecommendation]


class BudgetCreateIn(BaseModel):
    """Request body for creating or updating a monthly budget."""

    name: str = Field(..., min_length=2, max_length=100)
    month: str = Field(..., pattern=r"^\d{4}-\d{2}$", description="Month in YYYY-MM format.")
    monthly_limit: float = Field(..., gt=0.0, description="Monthly limit in USD.")
    service: str | None = Field(default=None, max_length=64)
    env: str | None = Field(default=None, max_length=32)
    owner: str | None = Field(default=None, max_length=64)

    @field_validator("service", "env", "owner")
    @classmethod
    def clean_optional_tag(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned if cleaned else None


class BudgetAlertOut(BaseModel):
    """Persisted budget threshold alert (50%, 80%, or 100%)."""

    id: int
    budget_id: int
    budget_name: str | None = None
    month: str
    threshold_pct: Literal[50, 80, 100]
    severity: Literal["info", "warning", "critical"]
    actual_spend: float
    monthly_limit: float
    utilization_pct: float
    message: str
    acknowledged: bool
    triggered_at: str


class BudgetStatusOut(BaseModel):
    """Live monthly budget utilization and status."""

    id: int
    name: str
    month: str
    monthly_limit: float
    service: str | None
    env: str | None
    owner: str | None
    actual_spend: float
    remaining_budget: float
    utilization_pct: float
    projected_monthly_spend: float
    status: Literal["healthy", "notice", "warning", "exceeded"]
    alerts_triggered: list[int]
    created_at: str


class ClearDataResponse(BaseModel):
    """Result of clearing workspace records."""

    deleted_records: int
    deleted_budgets: int
    deleted_alerts: int
