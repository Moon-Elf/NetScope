from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.api.routes.dashboard import router as dashboard_router
from app.api.routes.devices import router as devices_router
from app.api.routes.discovery import router as discovery_router
from app.api.routes.health import router as health_router
from app.api.routes.monitoring import router as monitoring_router
from app.api.routes.network import router as network_router
from app.api.routes.settings import router as settings_router
from app.core.config import settings
from app.core.database import (
    SessionLocal,
    engine,
    get_db,
    initialize_database,
)
from app.models import Device  # noqa: F401
from app.schemas.monitoring import MonitoringSettingsUpdate
from app.services.device_service import DeviceNotFoundError, DuplicateDeviceError
from app.services.discovery_service import DiscoveryService
from app.services.monitoring_service import (
    MonitoringDateRangeError,
    MonitoringService,
)
from app.services.monitoring_worker import MonitoringWorker
from app.services.scan_service import (
    ActiveScanError,
    ScanNotActiveError,
    ScanNotFoundError,
    ScanService,
)
from app.services.topology_service import (
    TopologyFilterError,
    TopologyService,
)


def create_app(
    database_engine: Engine = engine,
    session_factory: sessionmaker[Session] | None = None,
    discovery_service: DiscoveryService | None = None,
    monitoring_settings: MonitoringSettingsUpdate | None = None,
) -> FastAPI:
    app_session_factory = session_factory or (
        SessionLocal
        if database_engine is engine
        else sessionmaker(
            bind=database_engine, autoflush=False, expire_on_commit=False
        )
    )
    scan_service = ScanService(
        app_session_factory,
        discovery_service=discovery_service
        or DiscoveryService(
            timeout=settings.discovery_timeout_seconds,
            max_concurrency=settings.discovery_max_concurrency,
            tcp_ports=tuple(settings.discovery_tcp_ports),
        ),
    )
    monitor_configuration = monitoring_settings or MonitoringSettingsUpdate(
        monitoring_enabled=settings.monitoring_enabled,
        monitoring_interval_seconds=settings.monitoring_interval_seconds,
        monitoring_timeout_seconds=settings.monitoring_timeout_seconds,
        maximum_concurrent_checks=settings.maximum_concurrent_checks,
        consecutive_failures_before_offline=settings.consecutive_failures_before_offline,
    )
    monitoring_service = MonitoringService(
        app_session_factory,
        default_settings=monitor_configuration,
        tcp_ports=tuple(settings.discovery_tcp_ports),
    )
    monitoring_worker = MonitoringWorker(monitoring_service)
    topology_service = TopologyService(app_session_factory)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        initialize_database(database_engine)
        scan_service.recover_interrupted_scans()
        monitoring_service.initialize_settings()
        monitoring_worker.start()
        try:
            yield
        finally:
            await monitoring_worker.stop()
            await scan_service.shutdown()

    application = FastAPI(
        title="NetScope API",
        description="Network discovery and monitoring for authorized networks.",
        version="0.1.0",
        lifespan=lifespan,
    )
    application.state.scan_service = scan_service
    application.state.monitoring_service = monitoring_service
    application.state.monitoring_worker = monitoring_worker
    application.state.topology_service = topology_service

    if app_session_factory is not SessionLocal:
        def get_app_db():
            with app_session_factory() as session:
                yield session

        application.dependency_overrides[get_db] = get_app_db

    @application.exception_handler(DeviceNotFoundError)
    async def device_not_found(
        _: Request, error: DeviceNotFoundError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=404,
            content={"detail": str(error), "device_id": str(error.device_id)},
        )

    @application.exception_handler(DuplicateDeviceError)
    async def duplicate_device(
        _: Request, error: DuplicateDeviceError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content={"detail": str(error), "ip_address": error.ip_address},
        )

    @application.exception_handler(ScanNotFoundError)
    async def scan_not_found(_: Request, error: ScanNotFoundError) -> JSONResponse:
        return JSONResponse(
            status_code=404,
            content={"detail": str(error), "scan_id": str(error.scan_id)},
        )

    @application.exception_handler(ActiveScanError)
    async def active_scan(_: Request, error: ActiveScanError) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content={"detail": str(error), "scan_id": str(error.scan_id) if error.scan_id else None},
        )

    @application.exception_handler(ScanNotActiveError)
    async def scan_not_active(_: Request, error: ScanNotActiveError) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": str(error)})

    @application.exception_handler(MonitoringDateRangeError)
    async def invalid_monitoring_range(
        _: Request, error: MonitoringDateRangeError
    ) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(error)})

    @application.exception_handler(TopologyFilterError)
    async def invalid_topology_filter(
        _: Request, error: TopologyFilterError
    ) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(error)})

    application.include_router(health_router)
    application.include_router(network_router)
    application.include_router(discovery_router)
    application.include_router(monitoring_router)
    application.include_router(settings_router)
    application.include_router(devices_router)
    application.include_router(dashboard_router)
    return application


app = create_app()
