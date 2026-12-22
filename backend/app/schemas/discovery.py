from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from app.models.device import DeviceType
from app.models.scan_session import ScanStatus
from app.utils.network_utils import validate_scan_network


class ScanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    network_cidr: str = Field(min_length=1, max_length=18)

    @field_validator("network_cidr")
    @classmethod
    def validate_network_cidr(cls, value: str) -> str:
        return validate_scan_network(value).with_prefixlen


class DiscoveryResultResponse(BaseModel):
    ip_address: str
    mac_address: str | None
    hostname: str | None
    device_type: DeviceType = DeviceType.UNKNOWN
    detection_methods: list[str]
    discovered_at: AwareDatetime
    reachability_confidence: Literal["high", "medium"]


class ScanSessionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    network_cidr: str
    started_at: AwareDatetime | None
    completed_at: AwareDatetime | None
    status: ScanStatus
    addresses_checked: int
    discovered_count: int
    duration_ms: int | None
    error_info: str | None
    created_at: AwareDatetime
    results: list[DiscoveryResultResponse]


class ScanHistoryResponse(BaseModel):
    items: list[ScanSessionResponse]
    total: int
    page: int
    page_size: int


class DiscoveryStatusResponse(BaseModel):
    is_scanning: bool
    active_scan: ScanSessionResponse | None

