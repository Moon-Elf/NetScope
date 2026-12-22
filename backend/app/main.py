from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.api.routes.dashboard import router as dashboard_router
from app.api.routes.devices import router as devices_router
from app.api.routes.health import router as health_router
from app.core.database import (
    SessionLocal,
    engine,
    get_db,
    initialize_database,
)
from app.models import Device  # noqa: F401
from app.services.device_service import DeviceNotFoundError, DuplicateDeviceError


def create_app(
    database_engine: Engine = engine,
    session_factory: sessionmaker[Session] | None = None,
) -> FastAPI:
    app_session_factory = session_factory or (
        SessionLocal
        if database_engine is engine
        else sessionmaker(
            bind=database_engine, autoflush=False, expire_on_commit=False
        )
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        initialize_database(database_engine)
        yield

    application = FastAPI(
        title="NetScope API",
        description="Network discovery and monitoring for authorized networks.",
        version="0.1.0",
        lifespan=lifespan,
    )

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

    application.include_router(health_router)
    application.include_router(devices_router)
    application.include_router(dashboard_router)
    return application


app = create_app()
