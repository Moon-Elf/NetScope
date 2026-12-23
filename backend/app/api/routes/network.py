from typing import Annotated

from fastapi import APIRouter, Query, Request

from app.schemas.network import NetworkInterfacesResponse
from app.schemas.topology import TopologyResponse
from app.services.network_service import get_local_interfaces
from app.services.topology_service import TopologyService

router = APIRouter(prefix="/api/network", tags=["network"])


@router.get("/interfaces", response_model=NetworkInterfacesResponse)
def list_local_interfaces() -> NetworkInterfacesResponse:
    return get_local_interfaces()


@router.get("/topology", response_model=TopologyResponse)
def get_network_topology(
    request: Request,
    network_cidr: Annotated[str | None, Query(max_length=43)] = None,
    include_offline: bool = True,
    include_unknown: bool = True,
) -> TopologyResponse:
    service: TopologyService = request.app.state.topology_service
    return service.generate_topology(
        network_cidr=network_cidr,
        include_offline=include_offline,
        include_unknown=include_unknown,
    )
