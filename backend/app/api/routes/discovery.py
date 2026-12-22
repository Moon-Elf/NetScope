from ipaddress import ip_network
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status

from app.models.scan_session import ScanSession
from app.schemas.discovery import (
    DiscoveryStatusResponse,
    ScanHistoryResponse,
    ScanRequest,
    ScanSessionResponse,
)
from app.services.scan_service import ScanService

router = APIRouter(prefix="/api/discovery", tags=["discovery"])


def get_scan_service(request: Request) -> ScanService:
    return request.app.state.scan_service


ScanManager = Annotated[ScanService, Depends(get_scan_service)]


def to_response(scan: ScanSession) -> ScanSessionResponse:
    return ScanSessionResponse.model_validate(scan)


@router.post(
    "/scan", response_model=ScanSessionResponse, status_code=status.HTTP_202_ACCEPTED
)
async def start_scan(payload: ScanRequest, manager: ScanManager) -> ScanSessionResponse:
    network = ip_network(payload.network_cidr)
    scan = await manager.start_scan(network)
    return to_response(scan)


@router.get("/status", response_model=DiscoveryStatusResponse)
def discovery_status(manager: ScanManager) -> DiscoveryStatusResponse:
    active_scan = manager.get_active_scan()
    return DiscoveryStatusResponse(
        is_scanning=active_scan is not None,
        active_scan=to_response(active_scan) if active_scan is not None else None,
    )


@router.get("/history", response_model=ScanHistoryResponse)
def scan_history(
    manager: ScanManager,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> ScanHistoryResponse:
    scans, total = manager.list_scans(page=page, page_size=page_size)
    return ScanHistoryResponse(
        items=[to_response(scan) for scan in scans],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/history/{scan_id}", response_model=ScanSessionResponse)
def get_scan_history(scan_id: UUID, manager: ScanManager) -> ScanSessionResponse:
    return to_response(manager.get_scan(scan_id))


@router.post(
    "/cancel/{scan_id}",
    response_model=ScanSessionResponse,
    status_code=status.HTTP_200_OK,
)
async def cancel_scan(scan_id: UUID, manager: ScanManager) -> ScanSessionResponse:
    return to_response(await manager.cancel_scan(scan_id))
