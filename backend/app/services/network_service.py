import ipaddress
import re
import socket

import psutil

from app.schemas.network import (
    NetworkInterfaceResponse,
    NetworkInterfacesResponse,
)

MAC_ADDRESS_PATTERN = re.compile(r"^(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$")


def _is_link_address(family: int) -> bool:
    link_families = {getattr(psutil, "AF_LINK", None)}
    if hasattr(socket, "AF_PACKET"):
        link_families.add(socket.AF_PACKET)
    link_families.discard(None)
    return family in link_families


def get_local_interfaces() -> NetworkInterfacesResponse:
    addresses = psutil.net_if_addrs()
    statistics = psutil.net_if_stats()
    interfaces: list[NetworkInterfaceResponse] = []

    for name in sorted(addresses):
        interface_addresses = addresses[name]
        stats = statistics.get(name)
        mac_address = next(
            (
                address.address.lower()
                for address in interface_addresses
                if _is_link_address(address.family)
                and MAC_ADDRESS_PATTERN.fullmatch(address.address)
            ),
            None,
        )
        ipv4_addresses = [
            address
            for address in interface_addresses
            if address.family == socket.AF_INET
        ]

        if not ipv4_addresses:
            interfaces.append(
                NetworkInterfaceResponse(
                    interface_name=name,
                    ipv4_address=None,
                    netmask=None,
                    cidr=None,
                    is_up=stats.isup if stats is not None else None,
                    mac_address=mac_address,
                )
            )
            continue

        for address in ipv4_addresses:
            cidr = None
            if address.netmask:
                cidr = ipaddress.IPv4Interface(
                    f"{address.address}/{address.netmask}"
                ).network.with_prefixlen
            interfaces.append(
                NetworkInterfaceResponse(
                    interface_name=name,
                    ipv4_address=address.address,
                    netmask=address.netmask,
                    cidr=cidr,
                    is_up=stats.isup if stats is not None else None,
                    mac_address=mac_address,
                )
            )

    return NetworkInterfacesResponse(interfaces=interfaces)
