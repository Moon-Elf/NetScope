from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import AwareDatetime

from app.schemas.monitoring import (
    AvailabilityReport,
    MonitoringStatusResponse,
    StatusHistoryResponse,
)
from app.services.monitoring_service import MonitoringService
from app.services.monitoring_worker import MonitoringWorker

router = APIRouter(prefix="/api/monitoring", tags=["monitoring"])


def get_monitoring_service(request: Request) -> MonitoringService:
    return request.app.state.monitoring_service


def get_monitoring_worker(request: Request) -> MonitoringWorker:
    return request.app.state.monitoring_worker


Monitoring = Annotated[MonitoringService, Depends(get_monitoring_service)]
Worker = Annotated[MonitoringWorker, Depends(get_monitoring_worker)]


@router.get("/status", response_model=MonitoringStatusResponse)
def monitoring_status(worker: Worker) -> MonitoringStatusResponse:
    return worker.status()


@router.get("/history", response_model=StatusHistoryResponse)
def monitoring_history(
    service: Monitoring,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
    start: Annotated[AwareDatetime | None, Query()] = None,
    end: Annotated[AwareDatetime | None, Query()] = None,
    transitions_only: bool = False,
) -> StatusHistoryResponse:
    return service.get_history(
        page=page,
        page_size=page_size,
        start=start,
        end=end,
        transitions_only=transitions_only,
    )


@router.get(
    "/devices/{device_id}/history", response_model=StatusHistoryResponse
)
def device_history(
    device_id: UUID,
    service: Monitoring,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
    start: Annotated[AwareDatetime | None, Query()] = None,
    end: Annotated[AwareDatetime | None, Query()] = None,
) -> StatusHistoryResponse:
    return service.get_history(
        page=page,
        page_size=page_size,
        device_id=device_id,
        start=start,
        end=end,
    )


@router.get(
    "/devices/{device_id}/latency", response_model=StatusHistoryResponse
)
def device_latency(
    device_id: UUID,
    service: Monitoring,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
    start: Annotated[AwareDatetime | None, Query()] = None,
    end: Annotated[AwareDatetime | None, Query()] = None,
) -> StatusHistoryResponse:
    return service.get_history(
        page=page,
        page_size=page_size,
        device_id=device_id,
        start=start,
        end=end,
        latency_only=True,
    )


@router.get("/availability", response_model=AvailabilityReport)
def availability(
    service: Monitoring,
    window: Literal["24h", "7d", "30d"] = "24h",
) -> AvailabilityReport:
    return service.get_availability(window)
