import asyncio
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Literal, TypeVar
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from app.core.utc import utc_now
from app.models.device import DeviceStatus
from app.repositories.device_repository import DeviceRepository, device_repository
from app.repositories.monitoring_repository import (
    AvailabilityAggregate,
    MonitoringRepository,
)
from app.schemas.monitoring import (
    AvailabilityReport,
    AvailabilityStats,
    DeviceAvailability,
    MonitoringCycleSummary,
    MonitoringSettingsResponse,
    MonitoringSettingsUpdate,
    StatusHistoryItem,
    StatusHistoryResponse,
)
from app.services.device_service import DeviceNotFoundError
from app.services.discovery_service import IcmpProbe, TcpProbe, ping_host, tcp_connect

LOGGER = logging.getLogger(__name__)
Result = TypeVar("Result")


@dataclass(frozen=True)
class StatusDecision:
    status: DeviceStatus
    consecutive_failures: int
    status_changed: bool


@dataclass(frozen=True)
class DeviceCheckResult:
    successful: bool
    latency_ms: float | None
    detection_method: str | None
    failure_reason: str | None
    transitioned: bool
    previous_status: DeviceStatus | None = None
    status: DeviceStatus | None = None


class MonitoringDateRangeError(ValueError):
    """Raised when a requested history range has an invalid order."""


def determine_status(
    *,
    current_status: DeviceStatus,
    consecutive_failures: int,
    successful: bool,
    failure_threshold: int,
) -> StatusDecision:
    if successful:
        status = DeviceStatus.ONLINE
        failures = 0
    else:
        failures = min(consecutive_failures + 1, failure_threshold)
        status = current_status
        if (
            current_status == DeviceStatus.ONLINE
            and failures >= failure_threshold
        ):
            status = DeviceStatus.OFFLINE
    return StatusDecision(
        status=status,
        consecutive_failures=failures,
        status_changed=status != current_status,
    )


class MonitoringService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        default_settings: MonitoringSettingsUpdate,
        device_repository: DeviceRepository = device_repository,
        repository: MonitoringRepository | None = None,
        tcp_ports: tuple[int, ...] = (22, 80, 443),
        icmp_probe: IcmpProbe = ping_host,
        tcp_probe: TcpProbe = tcp_connect,
    ) -> None:
        self.session_factory = session_factory
        self.default_settings = default_settings
        self.devices = device_repository
        self.repository = repository or MonitoringRepository()
        self.tcp_ports = tcp_ports
        self.icmp_probe = icmp_probe
        self.tcp_probe = tcp_probe

    def initialize_settings(self) -> None:
        with self.session_factory() as session:
            if self.repository.get_settings(session) is None:
                self.repository.create_settings(session, self.default_settings)
                session.commit()

    def get_settings(self) -> MonitoringSettingsResponse:
        with self.session_factory() as session:
            settings = self.repository.get_settings(session)
            if settings is None:
                settings = self.repository.create_settings(
                    session, self.default_settings
                )
                session.commit()
            return MonitoringSettingsResponse.model_validate(settings)

    async def get_settings_async(self) -> MonitoringSettingsResponse:
        return await self._run_in_thread(self.get_settings)

    def update_settings(
        self, values: MonitoringSettingsUpdate
    ) -> MonitoringSettingsResponse:
        with self.session_factory() as session:
            settings = self.repository.get_settings(session)
            if settings is None:
                settings = self.repository.create_settings(
                    session, self.default_settings
                )
            updated = self.repository.update_settings(session, settings, values)
            session.commit()
            return MonitoringSettingsResponse.model_validate(updated)

    async def run_cycle(
        self, configuration: MonitoringSettingsResponse | None = None
    ) -> MonitoringCycleSummary:
        settings = configuration or await self.get_settings_async()
        if not settings.monitoring_enabled:
            return MonitoringCycleSummary(
                devices_checked=0,
                successful_checks=0,
                failed_checks=0,
                status_transitions=0,
                errors=0,
            )

        device_targets = await self._run_in_thread(self._get_monitoring_targets)

        cycle_id = str(uuid.uuid4())
        LOGGER.info(
            "monitoring_cycle_started",
            extra={"cycle_id": cycle_id, "device_count": len(device_targets)},
        )
        semaphore = asyncio.Semaphore(settings.maximum_concurrent_checks)
        persistence_lock = asyncio.Lock()

        async def check_and_record(
            device_id: UUID, ip_address: str
        ) -> DeviceCheckResult | None:
            async with semaphore:
                result = await self._check_device(
                    ip_address, settings.monitoring_timeout_seconds
                )
            async with persistence_lock:
                recorded = await self._run_in_thread(
                    lambda: self._record_observation(
                        device_id,
                        result,
                        settings.consecutive_failures_before_offline,
                    )
                )
            if recorded is None:
                return None
            previous_status, current_status, transitioned = recorded
            result = replace(
                result,
                transitioned=transitioned,
                previous_status=previous_status,
                status=current_status,
            )
            if transitioned:
                LOGGER.info(
                    "device_status_transition",
                    extra={
                        "cycle_id": cycle_id,
                        "device_id": str(device_id),
                        "previous_status": previous_status.value,
                        "status": current_status.value,
                    },
                )
            return result

        outcomes = await asyncio.gather(
            *(
                check_and_record(device_id, ip_address)
                for device_id, ip_address in device_targets
            ),
            return_exceptions=True,
        )
        successful = 0
        failed = 0
        transitions = 0
        errors = 0
        for target, outcome in zip(device_targets, outcomes):
            if isinstance(outcome, BaseException):
                errors += 1
                LOGGER.error(
                    "monitor_device_failed",
                    extra={
                        "cycle_id": cycle_id,
                        "device_id": str(target[0]),
                        "error_type": type(outcome).__name__,
                    },
                )
            elif outcome is not None:
                successful += int(outcome.successful)
                failed += int(not outcome.successful)
                transitions += int(outcome.transitioned)

        summary = MonitoringCycleSummary(
            devices_checked=len(device_targets),
            successful_checks=successful,
            failed_checks=failed,
            status_transitions=transitions,
            errors=errors,
        )
        LOGGER.info(
            "monitoring_cycle_completed",
            extra={
                "cycle_id": cycle_id,
                "devices_checked": summary.devices_checked,
                "successful_checks": summary.successful_checks,
                "failed_checks": summary.failed_checks,
                "status_transitions": summary.status_transitions,
                "errors": summary.errors,
            },
        )
        return summary

    @staticmethod
    async def _run_in_thread(function: Callable[[], Result]) -> Result:
        operation = asyncio.create_task(asyncio.to_thread(function))
        try:
            return await asyncio.shield(operation)
        except asyncio.CancelledError:
            await operation
            raise

    def _get_monitoring_targets(self) -> list[tuple[UUID, str]]:
        with self.session_factory() as session:
            devices = self.devices.get_monitoring_devices(session)
            return [(device.id, device.ip_address) for device in devices]

    def _record_observation(
        self,
        device_id: UUID,
        result: DeviceCheckResult,
        failure_threshold: int,
    ) -> tuple[DeviceStatus, DeviceStatus, bool] | None:
        with self.session_factory() as session:
            device = self.devices.get_by_id(session, device_id)
            if device is None:
                return None
            previous_status = device.status
            decision = determine_status(
                current_status=previous_status,
                consecutive_failures=device.consecutive_failures,
                successful=result.successful,
                failure_threshold=failure_threshold,
            )
            self.devices.record_status_observation(
                session,
                device=device,
                status=decision.status,
                consecutive_failures=decision.consecutive_failures,
                latency_ms=result.latency_ms,
                checked_at=utc_now(),
                detection_method=result.detection_method,
                failure_reason=result.failure_reason,
            )
            session.commit()
        return previous_status, decision.status, decision.status_changed

    async def _check_device(
        self, ip_address: str, timeout: float
    ) -> DeviceCheckResult:
        started = time.perf_counter()
        try:
            if await asyncio.wait_for(
                self.icmp_probe(ip_address, timeout), timeout=timeout + 0.25
            ):
                return DeviceCheckResult(
                    successful=True,
                    latency_ms=self._latency_ms(started),
                    detection_method="icmp",
                    failure_reason=None,
                    transitioned=False,
                )
        except (OSError, TimeoutError):
            pass

        for port in self.tcp_ports:
            started = time.perf_counter()
            try:
                reachable = await asyncio.wait_for(
                    self.tcp_probe(ip_address, port, timeout),
                    timeout=timeout + 0.25,
                )
            except (OSError, TimeoutError):
                reachable = False
            if reachable:
                return DeviceCheckResult(
                    successful=True,
                    latency_ms=self._latency_ms(started),
                    detection_method=f"tcp:{port}",
                    failure_reason=None,
                    transitioned=False,
                )

        return DeviceCheckResult(
            successful=False,
            latency_ms=None,
            detection_method=None,
            failure_reason="no_response",
            transitioned=False,
        )

    @staticmethod
    def _latency_ms(started: float) -> float:
        return round(max(0.0, (time.perf_counter() - started) * 1000), 3)

    def get_history(
        self,
        *,
        page: int,
        page_size: int,
        device_id: UUID | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        latency_only: bool = False,
        transitions_only: bool = False,
    ) -> StatusHistoryResponse:
        self._validate_date_range(start, end)
        with self.session_factory() as session:
            if device_id is not None and self.devices.get_by_id(session, device_id) is None:
                raise DeviceNotFoundError(device_id)
            rows, total = self.repository.get_status_history(
                session,
                offset=(page - 1) * page_size,
                limit=page_size,
                device_id=device_id,
                start=start,
                end=end,
                latency_only=latency_only,
                transitions_only=transitions_only,
            )
            items = [
                StatusHistoryItem(
                    id=history.id,
                    device_id=device.id,
                    ip_address=device.ip_address,
                    hostname=device.hostname,
                    status=history.status,
                    latency_ms=history.latency_ms,
                    checked_at=history.checked_at,
                    detection_method=history.detection_method,
                    failure_reason=history.failure_reason,
                    status_changed=history.status_changed,
                )
                for history, device in rows
            ]
        return StatusHistoryResponse(
            items=items, total=total, page=page, page_size=page_size
        )

    def get_availability(
        self, window: Literal["24h", "7d", "30d"]
    ) -> AvailabilityReport:
        duration = {
            "24h": timedelta(hours=24),
            "7d": timedelta(days=7),
            "30d": timedelta(days=30),
        }[window]
        period_end = utc_now()
        period_start = period_end - duration
        with self.session_factory() as session:
            overall = self.repository.calculate_availability(
                session, start=period_start, end=period_end
            )
            per_device = self.repository.calculate_device_availability(
                session, start=period_start, end=period_end
            )
            devices = [
                DeviceAvailability(
                    device_id=device.id,
                    ip_address=device.ip_address,
                    hostname=device.hostname,
                    **self._availability_values(stats, period_start, period_end),
                )
                for device, stats in per_device
            ]
        return AvailabilityReport(
            window=window,
            overall=AvailabilityStats(
                **self._availability_values(overall, period_start, period_end)
            ),
            devices=devices,
        )

    @staticmethod
    def _availability_values(
        stats: AvailabilityAggregate, start: datetime, end: datetime
    ) -> dict[str, object]:
        total = stats.successful_checks + stats.failed_checks
        percentage = (
            round(stats.successful_checks * 100 / total, 2) if total else None
        )
        return {
            "availability_percent": percentage,
            "successful_checks": stats.successful_checks,
            "failed_checks": stats.failed_checks,
            "average_latency_ms": stats.average_latency_ms,
            "minimum_latency_ms": stats.minimum_latency_ms,
            "maximum_latency_ms": stats.maximum_latency_ms,
            "period_start": start,
            "period_end": end,
        }

    @staticmethod
    def _validate_date_range(
        start: datetime | None, end: datetime | None
    ) -> None:
        if start is not None and end is not None and start > end:
            raise MonitoringDateRangeError("start must be earlier than or equal to end")
