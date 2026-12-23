from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import Session

from app.models.device import Device
from app.models.monitoring_settings import MonitoringSettingsRecord
from app.models.status_history import StatusHistory
from app.schemas.monitoring import MonitoringSettingsUpdate


@dataclass(frozen=True)
class AvailabilityAggregate:
    successful_checks: int
    failed_checks: int
    average_latency_ms: float | None
    minimum_latency_ms: float | None
    maximum_latency_ms: float | None


class MonitoringRepository:
    def get_latest_latency_by_device(
        self, session: Session
    ) -> dict[UUID, float]:
        statement = (
            select(StatusHistory.device_id, func.max(StatusHistory.checked_at))
            .where(StatusHistory.latency_ms.is_not(None))
            .group_by(StatusHistory.device_id)
        )
        latest: dict[UUID, float] = {}
        for device_id, checked_at in session.execute(statement):
            observation = session.scalar(
                select(StatusHistory)
                .where(
                    StatusHistory.device_id == device_id,
                    StatusHistory.checked_at == checked_at,
                    StatusHistory.latency_ms.is_not(None),
                )
                .order_by(StatusHistory.id.desc())
                .limit(1)
            )
            if observation is not None:
                latest[device_id] = float(observation.latency_ms)
        return latest
    def get_settings(self, session: Session) -> MonitoringSettingsRecord | None:
        return session.get(MonitoringSettingsRecord, 1)

    def create_settings(
        self, session: Session, values: MonitoringSettingsUpdate
    ) -> MonitoringSettingsRecord:
        settings = MonitoringSettingsRecord(id=1, **values.model_dump())
        session.add(settings)
        session.flush()
        session.refresh(settings)
        return settings

    def update_settings(
        self,
        session: Session,
        settings: MonitoringSettingsRecord,
        values: MonitoringSettingsUpdate,
    ) -> MonitoringSettingsRecord:
        for name, value in values.model_dump().items():
            setattr(settings, name, value)
        session.flush()
        session.refresh(settings)
        return settings

    def get_status_history(
        self,
        session: Session,
        *,
        offset: int,
        limit: int,
        device_id: UUID | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        latency_only: bool = False,
        transitions_only: bool = False,
    ) -> tuple[list[tuple[StatusHistory, Device]], int]:
        statement = select(StatusHistory, Device).join(
            Device, Device.id == StatusHistory.device_id
        )
        count_statement = (
            select(func.count())
            .select_from(StatusHistory)
            .join(Device, Device.id == StatusHistory.device_id)
        )
        filters = self._date_filters(start, end)
        if device_id is not None:
            filters.append(StatusHistory.device_id == device_id)
        if latency_only:
            filters.append(StatusHistory.latency_ms.is_not(None))
        if transitions_only:
            filters.append(StatusHistory.status_changed.is_(True))
        if filters:
            statement = statement.where(*filters)
            count_statement = count_statement.where(*filters)

        statement = (
            statement.order_by(StatusHistory.checked_at.desc(), StatusHistory.id.desc())
            .offset(offset)
            .limit(limit)
        )
        rows = [(history, device) for history, device in session.execute(statement)]
        total = int(session.scalar(count_statement) or 0)
        return rows, total

    def get_recent_status_transitions(
        self,
        session: Session,
        *,
        offset: int,
        limit: int,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> tuple[list[tuple[StatusHistory, Device]], int]:
        return self.get_status_history(
            session,
            offset=offset,
            limit=limit,
            start=start,
            end=end,
            transitions_only=True,
        )

    def get_recent_latency_measurements(
        self,
        session: Session,
        *,
        device_id: UUID,
        offset: int,
        limit: int,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> tuple[list[tuple[StatusHistory, Device]], int]:
        return self.get_status_history(
            session,
            offset=offset,
            limit=limit,
            device_id=device_id,
            start=start,
            end=end,
            latency_only=True,
        )

    def calculate_availability(
        self,
        session: Session,
        *,
        start: datetime,
        end: datetime,
        device_id: UUID | None = None,
    ) -> AvailabilityAggregate:
        statement = select(*self._aggregate_columns()).where(
            StatusHistory.checked_at >= start,
            StatusHistory.checked_at <= end,
        )
        if device_id is not None:
            statement = statement.where(StatusHistory.device_id == device_id)
        return self._aggregate(session.execute(statement).one())

    def calculate_device_availability(
        self, session: Session, *, start: datetime, end: datetime
    ) -> list[tuple[Device, AvailabilityAggregate]]:
        join_condition = and_(
            StatusHistory.device_id == Device.id,
            StatusHistory.checked_at >= start,
            StatusHistory.checked_at <= end,
        )
        statement = (
            select(Device, *self._aggregate_columns())
            .outerjoin(StatusHistory, join_condition)
            .group_by(Device.id)
            .order_by(Device.ip_address)
        )
        return [
            (row[0], self._aggregate(row[1:]))
            for row in session.execute(statement)
        ]

    @staticmethod
    def _date_filters(
        start: datetime | None, end: datetime | None
    ) -> list[object]:
        filters: list[object] = []
        if start is not None:
            filters.append(StatusHistory.checked_at >= start)
        if end is not None:
            filters.append(StatusHistory.checked_at <= end)
        return filters

    @staticmethod
    def _aggregate_columns() -> tuple[object, ...]:
        successful = and_(
            StatusHistory.latency_ms.is_not(None),
            StatusHistory.failure_reason.is_(None),
        )
        failed = StatusHistory.failure_reason.is_not(None)
        return (
            func.coalesce(func.sum(case((successful, 1), else_=0)), 0),
            func.coalesce(func.sum(case((failed, 1), else_=0)), 0),
            func.avg(StatusHistory.latency_ms),
            func.min(StatusHistory.latency_ms),
            func.max(StatusHistory.latency_ms),
        )

    @staticmethod
    def _aggregate(row: tuple[object, ...]) -> AvailabilityAggregate:
        average = row[2]
        minimum = row[3]
        maximum = row[4]
        return AvailabilityAggregate(
            successful_checks=int(row[0] or 0),
            failed_checks=int(row[1] or 0),
            average_latency_ms=float(average) if average is not None else None,
            minimum_latency_ms=float(minimum) if minimum is not None else None,
            maximum_latency_ms=float(maximum) if maximum is not None else None,
        )
