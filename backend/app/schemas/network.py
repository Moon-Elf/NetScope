from pydantic import BaseModel


class NetworkInterfaceResponse(BaseModel):
    interface_name: str
    ipv4_address: str | None
    netmask: str | None
    cidr: str | None
    is_up: bool | None
    mac_address: str | None
    source: str = "local_machine"


class NetworkInterfacesResponse(BaseModel):
    interfaces: list[NetworkInterfaceResponse]
