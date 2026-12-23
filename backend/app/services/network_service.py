import ipaddress
import re
import socket
import subprocess
import sys
from pathlib import Path

import psutil

from app.schemas.network import (
    NetworkInterfaceResponse,
    NetworkInterfacesResponse,
)

MAC_ADDRESS_PATTERN = re.compile(r"^(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$")


def get_default_gateways() -> dict[str, str]:
    """Return interface name to default gateway IP mappings."""
    if sys.platform.startswith("linux"):
        return _get_linux_gateways()
    if sys.platform == "darwin":
        return _get_macos_gateways()
    if sys.platform.startswith("win"):
        return _get_windows_gateways()
    return {}


def _get_linux_gateways() -> dict[str, str]:
    routes = Path("/proc/net/route")
    if not routes.exists():
        return {}
    gateways: dict[str, str] = {}
    try:
        lines = routes.read_text(encoding="ascii").splitlines()
    except OSError:
        return {}
    for line in lines[1:]:
        fields = line.split()
        if len(fields) < 8:
            continue
        interface_name, destination, gateway_hex, flags = (
            fields[0],
            fields[1],
            fields[2],
            fields[3],
        )
        if destination != "00000000":
            continue
        try:
            flags_value = int(flags, 16)
        except ValueError:
            continue
        if flags_value & 0x2 == 0:
            continue
        try:
            packed = bytes.fromhex(gateway_hex)
            gateway = ".".join(str(value) for value in reversed(packed))
            ipaddress.IPv4Address(gateway)
        except (ValueError, TypeError):
            continue
        gateways[interface_name] = gateway
    return gateways


def _get_macos_gateways() -> dict[str, str]:
    try:
        result = subprocess.run(
            ["netstat", "-rn", "-f", "inet"],
            capture_output=True,
            text=True,
            timeout=1,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {}
    gateways: dict[str, str] = {}
    for line in result.stdout.splitlines():
        fields = line.split()
        if len(fields) >= 4 and fields[0] == "default":
            gateways[fields[-1]] = fields[1]
    return gateways


def _get_windows_gateways() -> dict[str, str]:
    try:
        result = subprocess.run(
            ["route", "print", "-4"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {}
    gateways: dict[str, str] = {}
    for line in result.stdout.splitlines():
        fields = line.split()
        if (
            len(fields) >= 5
            and fields[0] == "0.0.0.0"
            and fields[1] == "0.0.0.0"
        ):
            gateways[fields[3]] = fields[2]
    return gateways


def _is_link_address(family: int) -> bool:
    link_families = {getattr(psutil, "AF_LINK", None)}
    if hasattr(socket, "AF_PACKET"):
        link_families.add(socket.AF_PACKET)
    link_families.discard(None)
    return family in link_families


def get_local_interfaces() -> NetworkInterfacesResponse:
    addresses = psutil.net_if_addrs()
    statistics = psutil.net_if_stats()
    gateways = get_default_gateways()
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
                    default_gateway=gateways.get(name),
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
                    default_gateway=gateways.get(name),
                )
            )

    return NetworkInterfacesResponse(interfaces=interfaces)
