from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.device import DeviceStatus
from app.schemas.device import DashboardSummary
from app.services.device_service import device_service

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("/summary", response_model=DashboardSummary)
def get_dashboard_summary(
    session: Annotated[Session, Depends(get_db)],
) -> DashboardSummary:
    counts = device_service.get_dashboard_counts(session)
    return DashboardSummary(
        total_devices=sum(counts.values()),
        online_devices=counts.get(DeviceStatus.ONLINE, 0),
        offline_devices=counts.get(DeviceStatus.OFFLINE, 0),
        unknown_devices=counts.get(DeviceStatus.UNKNOWN, 0),
    )
