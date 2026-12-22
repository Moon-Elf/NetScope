import re
from typing import Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    IPvAnyAddress,
    field_validator,
    model_validator,
)

from app.models.device import DeviceStatus, DeviceType

MAC_ADDRESS_PATTERN = re.compile(
    r"^(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}$"
)


def normalize_mac_address(value: str | None) -> str | None:
    if value is None:
        return None
    if not MAC_ADDRESS_PATTERN.fullmatch(value):
        raise ValueError("MAC address must contain six hexadecimal octets")
    return value.replace("-", ":").lower()


class DeviceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ip_address: IPvAnyAddress
    mac_address: str | None = None
    hostname: str | None = Field(default=None, max_length=253)
    vendor: str | None = Field(default=None, max_length=128)
    device_type: DeviceType = DeviceType.UNKNOWN
    status: DeviceStatus = DeviceStatus.UNKNOWN

    @field_validator("mac_address")
    @classmethod
    def validate_mac_address(cls, value: str | None) -> str | None:
        return normalize_mac_address(value)

    @field_validator("hostname", "vendor")
    @classmethod
    def strip_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


class DeviceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ip_address: IPvAnyAddress | None = None
    mac_address: str | None = None
    hostname: str | None = Field(default=None, max_length=253)
    vendor: str | None = Field(default=None, max_length=128)
    device_type: DeviceType | None = None
    status: DeviceStatus | None = None

    @field_validator("mac_address")
    @classmethod
    def validate_mac_address(cls, value: str | None) -> str | None:
        return normalize_mac_address(value)

    @field_validator("hostname", "vendor")
    @classmethod
    def strip_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None

    @model_validator(mode="after")
    def validate_update(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("At least one device field must be provided")
        for field_name in ("ip_address", "device_type", "status"):
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be null")
        return self


class DeviceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    ip_address: str
    mac_address: str | None
    hostname: str | None
    vendor: str | None
    device_type: DeviceType
    status: DeviceStatus
    first_seen: AwareDatetime
    last_seen: AwareDatetime
    created_at: AwareDatetime
    updated_at: AwareDatetime


class DeviceListResponse(BaseModel):
    items: list[DeviceResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class DashboardSummary(BaseModel):
    total_devices: int
    online_devices: int
    offline_devices: int
    unknown_devices: int


class HealthResponse(BaseModel):
    status: str
    database: str


