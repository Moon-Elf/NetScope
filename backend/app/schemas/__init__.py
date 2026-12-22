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

__all__ = [
    "DashboardSummary",
    "DeviceCreate",
    "DeviceListResponse",
    "DeviceResponse",
    "DeviceUpdate",
    "DiscoveryResultResponse",
    "DiscoveryStatusResponse",
    "ScanHistoryResponse",
    "ScanRequest",
    "ScanSessionResponse",
]
