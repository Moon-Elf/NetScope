from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.models.device import DeviceStatus


class MonitoringSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    monitoring_enabled: bool
    monitoring_interval_seconds: int = Field(ge=5, le=3600)
    monitoring_timeout_seconds: float = Field(ge=0.05, le=5)
    maximum_concurrent_checks: int = Field(ge=1, le=128)
    consecutive_failures_before_offline: int = Field(ge=1, le=10)


class MonitoringSettingsResponse(MonitoringSettingsUpdate):
    model_config = ConfigDict(from_attributes=True)

    updated_at: AwareDatetime


class StatusHistoryItem(BaseModel):
    id: UUID
    device_id: UUID
    ip_address: str
    hostname: str | None
    status: DeviceStatus
    latency_ms: float | None
    checked_at: AwareDatetime
    detection_method: str | None
    failure_reason: str | None
    status_changed: bool


class StatusHistoryResponse(BaseModel):
    items: list[StatusHistoryItem]
    total: int
    page: int
    page_size: int


class AvailabilityStats(BaseModel):
    availability_percent: float | None
    successful_checks: int
    failed_checks: int
    average_latency_ms: float | None
    minimum_latency_ms: float | None
    maximum_latency_ms: float | None
    period_start: AwareDatetime
    period_end: AwareDatetime


class DeviceAvailability(AvailabilityStats):
    device_id: UUID
    ip_address: str
    hostname: str | None


class AvailabilityReport(BaseModel):
    window: Literal["24h", "7d", "30d"]
    overall: AvailabilityStats
    devices: list[DeviceAvailability]


class MonitoringCycleSummary(BaseModel):
    devices_checked: int
    successful_checks: int
    failed_checks: int
    status_transitions: int
    errors: int


class MonitoringStatusResponse(BaseModel):
    monitoring_enabled: bool
    worker_running: bool
    cycle_running: bool
    last_cycle_started_at: AwareDatetime | None
    last_cycle_completed_at: AwareDatetime | None
    last_cycle_summary: MonitoringCycleSummary | None
