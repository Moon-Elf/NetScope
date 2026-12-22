from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.device import DeviceStatus
from app.schemas.device import (
    DeviceCreate,
    DeviceListResponse,
    DeviceResponse,
    DeviceUpdate,
)
from app.services.device_service import device_service

router = APIRouter(prefix="/api/devices", tags=["devices"])
DatabaseSession = Annotated[Session, Depends(get_db)]


@router.get("", response_model=DeviceListResponse)
def list_devices(
    session: DatabaseSession,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
    status_filter: Annotated[DeviceStatus | None, Query(alias="status")] = None,
    search: Annotated[str | None, Query(max_length=253)] = None,
    sort_by: Literal["ip_address", "hostname", "last_seen", "created_at", "status"] = (
        "ip_address"
    ),
    sort_order: Literal["asc", "desc"] = "asc",
) -> DeviceListResponse:
    devices, total, total_pages = device_service.list_devices(
        session,
        page=page,
        page_size=page_size,
        status=status_filter,
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
    )
    return DeviceListResponse(
        items=devices,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.post("", response_model=DeviceResponse, status_code=status.HTTP_201_CREATED)
def create_device(
    payload: DeviceCreate, session: DatabaseSession
) -> DeviceResponse:
    return device_service.register_device(session, payload)


@router.get("/{device_id}", response_model=DeviceResponse)
def get_device(device_id: UUID, session: DatabaseSession) -> DeviceResponse:
    return device_service.get_device(session, device_id)


@router.patch("/{device_id}", response_model=DeviceResponse)
def update_device(
    device_id: UUID, payload: DeviceUpdate, session: DatabaseSession
) -> DeviceResponse:
    return device_service.update_device(session, device_id, payload)


@router.delete("/{device_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_device(device_id: UUID, session: DatabaseSession) -> Response:
    device_service.delete_device(session, device_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
