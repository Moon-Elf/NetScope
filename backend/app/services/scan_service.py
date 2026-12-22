import asyncio
import logging
import time
from ipaddress import IPv4Network
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.utc import utc_now
from app.models.scan_session import ScanSession, ScanStatus
from app.repositories.scan_repository import ScanRepository
from app.schemas.discovery import DiscoveryResultResponse
from app.services.device_service import DeviceService, device_service
from app.services.discovery_service import DiscoveryService, ProgressCallback

LOGGER = logging.getLogger(__name__)


class ScanNotFoundError(Exception):
    def __init__(self, scan_id: UUID) -> None:
        self.scan_id = scan_id
        super().__init__(f"Scan {scan_id} was not found")


class ActiveScanError(Exception):
    def __init__(self, scan_id: UUID | None = None) -> None:
        self.scan_id = scan_id
        message = "A network discovery scan is already active"
        if scan_id is not None:
            message = f"{message} ({scan_id})"
        super().__init__(message)


class ScanNotActiveError(Exception):
    def __init__(self, scan_id: UUID) -> None:
        self.scan_id = scan_id
        super().__init__(f"Scan {scan_id} is not active in this application worker")


class ScanService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        discovery_service: DiscoveryService,
        repository: ScanRepository | None = None,
        devices: DeviceService = device_service,
    ) -> None:
        self.session_factory = session_factory
        self.discovery_service = discovery_service
        self.repository = repository or ScanRepository()
        self.devices = devices
        self._lock = asyncio.Lock()
        self._tasks: dict[UUID, asyncio.Task[None]] = {}
        self._active_scan_id: UUID | None = None

    async def start_scan(self, network: IPv4Network) -> ScanSession:
        async with self._lock:
            if self._active_scan_id is not None:
                task = self._tasks.get(self._active_scan_id)
                if task is not None and not task.done():
                    raise ActiveScanError(self._active_scan_id)

            scan = ScanSession(
                network_cidr=network.with_prefixlen,
                status=ScanStatus.PENDING,
                active_key="active",
            )
            with self.session_factory() as session:
                active = self.repository.get_active(session)
                if active is not None:
                    raise ActiveScanError(active.id if active else None)
                try:
                    self.repository.create(session, scan)
                    session.commit()
                except IntegrityError as error:
                    session.rollback()
                    active = self.repository.get_active(session)
                    raise ActiveScanError(active.id if active else None) from error

            self._active_scan_id = scan.id
            self._tasks[scan.id] = asyncio.create_task(
                self._run_scan(scan.id, network), name=f"netscope-scan-{scan.id}"
            )
            return scan

    def get_scan(self, scan_id: UUID) -> ScanSession:
        with self.session_factory() as session:
            scan = self.repository.get_by_id(session, scan_id)
            if scan is None:
                raise ScanNotFoundError(scan_id)
            return scan

    def get_active_scan(self) -> ScanSession | None:
        with self.session_factory() as session:
            return self.repository.get_active(session)

    def list_scans(
        self, *, page: int, page_size: int
    ) -> tuple[list[ScanSession], int]:
        with self.session_factory() as session:
            return self.repository.get_all(
                session, offset=(page - 1) * page_size, limit=page_size
            )

    async def cancel_scan(self, scan_id: UUID) -> ScanSession:
        async with self._lock:
            scan = self.get_scan(scan_id)
            if scan.status not in (ScanStatus.PENDING, ScanStatus.RUNNING):
                raise ScanNotActiveError(scan_id)
            task = self._tasks.get(scan_id)
            if task is None or task.done():
                raise ScanNotActiveError(scan_id)
            task.cancel()

        await asyncio.gather(task, return_exceptions=True)
        scan = self.get_scan(scan_id)
        if scan.status in (ScanStatus.PENDING, ScanStatus.RUNNING):
            self._finish_scan(
                scan_id,
                status=ScanStatus.CANCELLED,
                duration_ms=0,
                error_info="Scan cancelled",
            )
        async with self._lock:
            if self._active_scan_id == scan_id:
                self._active_scan_id = None
            self._tasks.pop(scan_id, None)
        return self.get_scan(scan_id)

    def recover_interrupted_scans(self) -> None:
        now = utc_now()
        with self.session_factory() as session:
            unfinished = self.repository.get_unfinished(session)
            for scan in unfinished:
                scan.status = ScanStatus.FAILED
                scan.completed_at = now
                scan.error_info = "Scan interrupted before application startup"
                scan.active_key = None
                if scan.started_at is not None:
                    scan.duration_ms = max(
                        0, int((now - scan.started_at).total_seconds() * 1000)
                    )
            session.commit()

    async def shutdown(self) -> None:
        async with self._lock:
            active_ids = [
                scan_id
                for scan_id, task in self._tasks.items()
                if not task.done()
            ]
            tasks = [self._tasks[scan_id] for scan_id in active_ids]
            for task in tasks:
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        for scan_id in active_ids:
            scan = self.get_scan(scan_id)
            if scan.status in (ScanStatus.PENDING, ScanStatus.RUNNING):
                self._finish_scan(
                    scan_id,
                    status=ScanStatus.CANCELLED,
                    duration_ms=0,
                    error_info="Application shut down during scan",
                )

    async def _run_scan(self, scan_id: UUID, network: IPv4Network) -> None:
        started = time.monotonic()
        try:
            with self.session_factory() as session:
                scan = self.repository.get_by_id(session, scan_id)
                if scan is None:
                    raise ScanNotFoundError(scan_id)
                scan.status = ScanStatus.RUNNING
                scan.started_at = utc_now()
                session.commit()

            results: list[DiscoveryResultResponse] = []

            async def record_progress(
                checked: int, result: DiscoveryResultResponse | None
            ) -> None:
                with self.session_factory() as session:
                    scan_session = self.repository.get_by_id(session, scan_id)
                    if scan_session is None:
                        raise ScanNotFoundError(scan_id)
                    if result is not None:
                        self.devices.record_discovery(
                            session,
                            ip_address=result.ip_address,
                            mac_address=result.mac_address,
                            hostname=result.hostname,
                            discovered_at=result.discovered_at,
                        )
                        results.append(result)
                    scan_session.addresses_checked = checked
                    scan_session.discovered_count = len(results)
                    scan_session.results = [
                        item.model_dump(mode="json") for item in results
                    ]
                    session.commit()

            callback: ProgressCallback = record_progress
            await self.discovery_service.scan(network, callback)
            self._finish_scan(
                scan_id,
                status=ScanStatus.COMPLETED,
                duration_ms=int((time.monotonic() - started) * 1000),
            )
        except asyncio.CancelledError:
            self._finish_scan(
                scan_id,
                status=ScanStatus.CANCELLED,
                duration_ms=int((time.monotonic() - started) * 1000),
                error_info="Scan cancelled",
            )
            raise
        except Exception as error:
            LOGGER.exception("Discovery scan %s failed", scan_id)
            self._finish_scan(
                scan_id,
                status=ScanStatus.FAILED,
                duration_ms=int((time.monotonic() - started) * 1000),
                error_info=f"{type(error).__name__}: {error}"[:1000],
            )
        finally:
            async with self._lock:
                if self._active_scan_id == scan_id:
                    self._active_scan_id = None
                self._tasks.pop(scan_id, None)

    def _finish_scan(
        self,
        scan_id: UUID,
        *,
        status: ScanStatus,
        duration_ms: int,
        error_info: str | None = None,
    ) -> None:
        with self.session_factory() as session:
            scan = self.repository.get_by_id(session, scan_id)
            if scan is None:
                raise ScanNotFoundError(scan_id)
            scan.status = status
            scan.completed_at = utc_now()
            scan.duration_ms = max(0, duration_ms)
            scan.error_info = error_info
            scan.active_key = None
            session.commit()
