"""Pydantic request and response schemas."""

from app.schemas.device import (
    DashboardSummary,
    DeviceCreate,
    DeviceListResponse,
    DeviceResponse,
    DeviceUpdate,
)
from app.schemas.discovery import (
    DiscoveryResultResponse,
    DiscoveryStatusResponse,
    ScanHistoryResponse,
    ScanRequest,
    ScanSessionResponse,
)
from app.schemas.monitoring import (
    AvailabilityReport,
    MonitoringSettingsResponse,
    MonitoringSettingsUpdate,
    MonitoringStatusResponse,
    StatusHistoryResponse,
)
from app.schemas.topology import TopologyResponse

__all__ = [
    "AvailabilityReport",
    "DashboardSummary",
    "DeviceCreate",
    "DeviceListResponse",
    "DeviceResponse",
    "DeviceUpdate",
    "DiscoveryResultResponse",
    "DiscoveryStatusResponse",
    "MonitoringSettingsResponse",
    "MonitoringSettingsUpdate",
    "MonitoringStatusResponse",
    "ScanHistoryResponse",
    "ScanRequest",
    "ScanSessionResponse",
    "StatusHistoryResponse",
    "TopologyResponse",
]
