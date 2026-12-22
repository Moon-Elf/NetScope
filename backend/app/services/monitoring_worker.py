import asyncio
import logging
from asyncio import AbstractEventLoop
from datetime import datetime

from app.core.utc import utc_now
from app.schemas.monitoring import (
    MonitoringCycleSummary,
    MonitoringStatusResponse,
)
from app.services.monitoring_service import MonitoringService

LOGGER = logging.getLogger(__name__)


class MonitoringWorker:
    def __init__(self, service: MonitoringService) -> None:
        self.service = service
        self._task: asyncio.Task[None] | None = None
        self._wake = asyncio.Event()
        self._loop: AbstractEventLoop | None = None
        self._cycle_running = False
        self._last_cycle_started_at: datetime | None = None
        self._last_cycle_completed_at: datetime | None = None
        self._last_cycle_summary: MonitoringCycleSummary | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def cycle_running(self) -> bool:
        return self._cycle_running

    def start(self) -> None:
        if self.running:
            raise RuntimeError("The monitoring worker is already running")
        self._loop = asyncio.get_running_loop()
        self._task = asyncio.create_task(self._run(), name="netscope-monitoring-worker")

    async def stop(self) -> None:
        task = self._task
        if task is None:
            return
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        self._task = None
        self._loop = None
        self._cycle_running = False

    def wake(self) -> None:
        if self._loop is not None and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._wake.set)

    def status(self) -> MonitoringStatusResponse:
        settings = self.service.get_settings()
        return MonitoringStatusResponse(
            monitoring_enabled=settings.monitoring_enabled,
            worker_running=self.running,
            cycle_running=self._cycle_running,
            last_cycle_started_at=self._last_cycle_started_at,
            last_cycle_completed_at=self._last_cycle_completed_at,
            last_cycle_summary=self._last_cycle_summary,
        )

    async def _run(self) -> None:
        while True:
            self._wake.clear()
            try:
                settings = await self.service.get_settings_async()
            except asyncio.CancelledError:
                raise
            except Exception:
                LOGGER.exception("monitoring_worker_configuration_failed")
                await self._wait_for_next_cycle(5)
                continue

            if settings.monitoring_enabled:
                self._cycle_running = True
                self._last_cycle_started_at = utc_now()
                try:
                    self._last_cycle_summary = await self.service.run_cycle(settings)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    LOGGER.exception("monitoring_worker_cycle_failed")
                finally:
                    self._cycle_running = False
                    self._last_cycle_completed_at = utc_now()

            interval = (
                settings.monitoring_interval_seconds
                if settings.monitoring_enabled
                else 3600
            )
            await self._wait_for_next_cycle(interval)

    async def _wait_for_next_cycle(self, timeout: int) -> None:
        try:
            await asyncio.wait_for(self._wake.wait(), timeout=timeout)
        except TimeoutError:
            return
