from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.device import Device, DeviceStatus
from app.models.status_history import StatusHistory


class DeviceRepository:
    def create(self, session: Session, device: Device) -> Device:
        session.add(device)
        session.flush()
        session.refresh(device)
        return device

    def get_by_id(self, session: Session, device_id: UUID) -> Device | None:
        return session.get(Device, device_id)

    def get_by_ip(self, session: Session, ip_address: str) -> Device | None:
        statement = select(Device).where(Device.ip_address == ip_address)
        return session.scalar(statement)

    def get_all(
        self,
        session: Session,
        *,
        offset: int,
        limit: int,
        status: DeviceStatus | None,
        search: str | None,
        sort_by: str,
        sort_order: str,
    ) -> tuple[list[Device], int]:
        statement = select(Device)
        count_statement = select(func.count()).select_from(Device)

        if status is not None:
            statement = statement.where(Device.status == status)
            count_statement = count_statement.where(Device.status == status)
        if search:
            pattern = f"%{search}%"
            search_filter = or_(
                Device.ip_address.ilike(pattern),
                Device.hostname.ilike(pattern),
                Device.mac_address.ilike(pattern),
            )
            statement = statement.where(search_filter)
            count_statement = count_statement.where(search_filter)

        sort_column: Any = getattr(Device, sort_by)
        ordering = sort_column.asc() if sort_order == "asc" else sort_column.desc()
        statement = statement.order_by(ordering, Device.id.asc())
        statement = statement.offset(offset).limit(limit)

        return list(session.scalars(statement)), int(session.scalar(count_statement) or 0)

    def update(
        self, session: Session, device: Device, values: dict[str, Any]
    ) -> Device:
        for field_name, value in values.items():
            setattr(device, field_name, value)
        session.flush()
        session.refresh(device)
        return device

    def delete(self, session: Session, device: Device) -> None:
        session.delete(device)
        session.flush()

    def count_by_status(self, session: Session) -> dict[DeviceStatus, int]:
        rows = session.execute(
            select(Device.status, func.count(Device.id)).group_by(Device.status)
        )
        return {status: count for status, count in rows}

    def get_monitoring_devices(self, session: Session) -> list[Device]:
        statement = select(Device).order_by(Device.id)
        return list(session.scalars(statement))

    def get_all_for_topology(self, session: Session) -> list[Device]:
        statement = select(Device).order_by(Device.ip_address, Device.id)
        return list(session.scalars(statement))

    def record_status_observation(
        self,
        session: Session,
        *,
        device: Device,
        status: DeviceStatus,
        consecutive_failures: int,
        latency_ms: float | None,
        checked_at: datetime,
        detection_method: str | None,
        failure_reason: str | None,
    ) -> tuple[StatusHistory, bool]:
        status_changed = device.status != status
        device.status = status
        device.consecutive_failures = consecutive_failures
        if latency_ms is not None:
            device.last_seen = checked_at

        observation = StatusHistory(
            device_id=device.id,
            status=status,
            latency_ms=latency_ms,
            checked_at=checked_at,
            detection_method=detection_method,
            failure_reason=failure_reason,
            status_changed=status_changed,
        )
        session.add(observation)
        session.flush()
        return observation, status_changed


device_repository = DeviceRepository()
