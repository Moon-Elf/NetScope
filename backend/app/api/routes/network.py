from fastapi import APIRouter

from app.schemas.network import NetworkInterfacesResponse
from app.services.network_service import get_local_interfaces

router = APIRouter(prefix="/api/network", tags=["network"])


@router.get("/interfaces", response_model=NetworkInterfacesResponse)
def list_local_interfaces() -> NetworkInterfacesResponse:
    return get_local_interfaces()
