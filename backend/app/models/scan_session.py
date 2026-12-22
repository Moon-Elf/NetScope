import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, CheckConstraint, Enum, Index, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.utc import UTCDateTime, utc_now


class ScanStatus(str, enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ScanSession(Base):
    __tablename__ = "scan_sessions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'failed', 'cancelled')",
            name="ck_scan_sessions_status",
        ),
        CheckConstraint(
            "addresses_checked >= 0 AND discovered_count >= 0 "
            "AND (duration_ms IS NULL OR duration_ms >= 0)",
            name="ck_scan_sessions_nonnegative_counts",
        ),
        Index("ix_scan_sessions_status_created_at", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    network_cidr: Mapped[str] = mapped_column(String(18), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    status: Mapped[ScanStatus] = mapped_column(
        Enum(
            ScanStatus,
            name="scan_status",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
            values_callable=lambda values: [item.value for item in values],
        ),
        nullable=False,
        default=ScanStatus.PENDING,
    )
    addresses_checked: Mapped[int] = mapped_column(nullable=False, default=0)
    discovered_count: Mapped[int] = mapped_column(nullable=False, default=0)
    duration_ms: Mapped[int | None] = mapped_column()
    error_info: Mapped[str | None] = mapped_column(String(1000))
    results: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False, default=utc_now
    )
    active_key: Mapped[str | None] = mapped_column(
        String(16), nullable=True, unique=True
    )
