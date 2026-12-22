from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, Float, Integer
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.utc import UTCDateTime, utc_now


class MonitoringSettingsRecord(Base):
    __tablename__ = "monitoring_settings"
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_monitoring_settings_singleton"),
        CheckConstraint(
            "monitoring_interval_seconds BETWEEN 5 AND 3600",
            name="ck_monitoring_settings_interval",
        ),
        CheckConstraint(
            "monitoring_timeout_seconds >= 0.05 AND monitoring_timeout_seconds <= 5",
            name="ck_monitoring_settings_timeout",
        ),
        CheckConstraint(
            "maximum_concurrent_checks BETWEEN 1 AND 128",
            name="ck_monitoring_settings_concurrency",
        ),
        CheckConstraint(
            "consecutive_failures_before_offline BETWEEN 1 AND 10",
            name="ck_monitoring_settings_failures",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    monitoring_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    monitoring_interval_seconds: Mapped[int] = mapped_column(
        Integer, nullable=False, default=60
    )
    monitoring_timeout_seconds: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.75
    )
    maximum_concurrent_checks: Mapped[int] = mapped_column(
        Integer, nullable=False, default=24
    )
    consecutive_failures_before_offline: Mapped[int] = mapped_column(
        Integer, nullable=False, default=3
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), nullable=False, default=utc_now, onupdate=utc_now
    )
