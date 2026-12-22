import enum
import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, Enum, Index, Integer, String, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.core.utc import UTCDateTime, utc_now

if TYPE_CHECKING:
    from app.models.status_history import StatusHistory


class DeviceStatus(str, enum.Enum):
    ONLINE = "online"
    OFFLINE = "offline"
    UNKNOWN = "unknown"


class DeviceType(str, enum.Enum):
    UNKNOWN = "unknown"
    ROUTER = "router"
    SWITCH = "switch"
    SERVER = "server"
    WORKSTATION = "workstation"
    PRINTER = "printer"
    MOBILE = "mobile"
    IOT = "iot"
    OTHER = "other"


class Device(Base):
    __tablename__ = "devices"
    __table_args__ = (
        CheckConstraint(
            "device_type IN ('unknown', 'router', 'switch', 'server', "
            "'workstation', 'printer', 'mobile', 'iot', 'other')",
            name="ck_devices_device_type",
        ),
        CheckConstraint(
            "consecutive_failures >= 0",
            name="ck_devices_consecutive_failures",
        ),
        Index("ix_devices_status_last_seen", "status", "last_seen"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    ip_address: Mapped[str] = mapped_column(
        String(45), unique=True, index=True, nullable=False
    )
    mac_address: Mapped[str | None] = mapped_column(String(17), index=True)
    hostname: Mapped[str | None] = mapped_column(String(253), index=True)
    vendor: Mapped[str | None] = mapped_column(String(128))
    device_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default=DeviceType.UNKNOWN.value
    )
    status: Mapped[DeviceStatus] = mapped_column(
        Enum(
            DeviceStatus,
            name="device_status",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
            values_callable=lambda values: [item.value for item in values],
        ),
        nullable=False,
        default=DeviceStatus.UNKNOWN,
    )
    consecutive_failures: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    first_seen: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False, default=utc_now
    )
    last_seen: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False, default=utc_now
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False, default=utc_now, onupdate=utc_now
    )
    status_history: Mapped[list["StatusHistory"]] = relationship(
        back_populates="device", cascade="all, delete-orphan"
    )
