from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.api.routes.monitoring import get_monitoring_service
from app.schemas.monitoring import MonitoringSettingsResponse, MonitoringSettingsUpdate
from app.services.monitoring_service import MonitoringService

router = APIRouter(prefix="/api/settings", tags=["settings"])
Monitoring = Annotated[MonitoringService, Depends(get_monitoring_service)]


@router.get("/monitoring", response_model=MonitoringSettingsResponse)
def get_monitoring_settings(
    service: Monitoring,
) -> MonitoringSettingsResponse:
    return service.get_settings()


@router.put("/monitoring", response_model=MonitoringSettingsResponse)
def update_monitoring_settings(
    values: MonitoringSettingsUpdate,
    request: Request,
    service: Monitoring,
) -> MonitoringSettingsResponse:
    updated = service.update_settings(values)
    request.app.state.monitoring_worker.wake()
    return updated
