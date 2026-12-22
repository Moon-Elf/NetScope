import asyncio
import logging
import math
import os
import re
import shutil
import socket
import subprocess
import sys
from collections.abc import Awaitable, Callable
from ipaddress import IPv4Address, IPv4Network

from app.core.utc import utc_now
from app.models.device import DeviceType
from app.schemas.discovery import DiscoveryResultResponse
from app.utils.network_utils import validate_scan_network

LOGGER = logging.getLogger(__name__)
MAC_ADDRESS_PATTERN = re.compile(
    r"(?<![0-9a-fA-F])(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}(?![0-9a-fA-F])"
)

IcmpProbe = Callable[[str, float], Awaitable[bool]]
TcpProbe = Callable[[str, int, float], Awaitable[bool]]
MetadataResolver = Callable[[str], str | None]
ProgressCallback = Callable[
    [int, DiscoveryResultResponse | None], Awaitable[None]
]


async def ping_host(ip_address: str, timeout: float) -> bool:
    executable = shutil.which("ping")
    if executable is None:
        return False

    if os.name == "nt":
        arguments = [
            executable,
            "-n",
            "1",
            "-w",
            str(max(1, math.ceil(timeout * 1000))),
            ip_address,
        ]
    elif sys.platform == "darwin":
        arguments = [
            executable,
            "-c",
            "1",
            "-W",
            str(max(1, math.ceil(timeout * 1000))),
            ip_address,
        ]
    else:
        arguments = [
            executable,
            "-c",
            "1",
            "-W",
            str(max(1, math.ceil(timeout))),
            ip_address,
        ]

    try:
        process = await asyncio.create_subprocess_exec(
            *arguments,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError as error:
        LOGGER.debug("ICMP check is unavailable: %s", error)
        return False

    try:
        return await asyncio.wait_for(process.wait(), timeout=timeout + 0.25) == 0
    except TimeoutError:
        if process.returncode is None:
            process.kill()
        await process.wait()
        return False
    except asyncio.CancelledError:
        if process.returncode is None:
            process.kill()
        await process.wait()
        raise


async def tcp_connect(ip_address: str, port: int, timeout: float) -> bool:
    writer: asyncio.StreamWriter | None = None
    try:
        _, writer = await asyncio.wait_for(
            asyncio.open_connection(ip_address, port), timeout=timeout
        )
        return True
    except (OSError, TimeoutError):
        return False
    finally:
        if writer is not None:
            writer.close()


def resolve_hostname(ip_address: str) -> str | None:
    try:
        return socket.gethostbyaddr(ip_address)[0] or None
    except OSError:
        return None


def parse_neighbor_mac(output: str) -> str | None:
    match = MAC_ADDRESS_PATTERN.search(output)
    if match is None:
        return None
    return match.group(0).replace("-", ":").lower()


def resolve_mac_address(ip_address: str) -> str | None:
    if os.name == "nt":
        executable = shutil.which("arp")
        command = [executable, "-a", ip_address] if executable else None
    else:
        ip_executable = shutil.which("ip")
        arp_executable = shutil.which("arp")
        if ip_executable:
            command = [ip_executable, "neigh", "show", ip_address]
        elif arp_executable:
            command = [arp_executable, "-n", ip_address]
        else:
            command = None

    if command is None:
        return None
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            check=False,
            text=True,
            timeout=1,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        LOGGER.debug("Neighbour-table lookup is unavailable: %s", error)
        return None
    if result.returncode != 0:
        return None
    return parse_neighbor_mac(result.stdout)


class DiscoveryService:
    def __init__(
        self,
        *,
        timeout: float = 0.75,
        max_concurrency: int = 24,
        tcp_ports: tuple[int, ...] = (22, 80, 443),
        icmp_probe: IcmpProbe = ping_host,
        tcp_probe: TcpProbe = tcp_connect,
        hostname_resolver: MetadataResolver = resolve_hostname,
        mac_resolver: MetadataResolver = resolve_mac_address,
    ) -> None:
        self.timeout = timeout
        self.max_concurrency = max_concurrency
        self.tcp_ports = tcp_ports
        self.icmp_probe = icmp_probe
        self.tcp_probe = tcp_probe
        self.hostname_resolver = hostname_resolver
        self.mac_resolver = mac_resolver

    async def scan(
        self,
        network: IPv4Network,
        on_address_checked: ProgressCallback | None = None,
    ) -> tuple[list[DiscoveryResultResponse], int]:
        supported_network = validate_scan_network(network.with_prefixlen)
        semaphore = asyncio.Semaphore(self.max_concurrency)

        async def bounded_probe(address: IPv4Address) -> DiscoveryResultResponse | None:
            async with semaphore:
                return await self._probe_host(str(address))

        tasks = [
            asyncio.create_task(bounded_probe(address))
            for address in supported_network.hosts()
        ]
        results: list[DiscoveryResultResponse] = []
        addresses_checked = 0

        try:
            for finished_probe in asyncio.as_completed(tasks):
                result = await finished_probe
                addresses_checked += 1
                if result is not None:
                    results.append(result)
                if on_address_checked is not None:
                    await on_address_checked(addresses_checked, result)
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

        return results, addresses_checked

    async def _probe_host(self, ip_address: str) -> DiscoveryResultResponse | None:
        methods: list[str] = []
        try:
            icmp_reachable = await asyncio.wait_for(
                self.icmp_probe(ip_address, self.timeout),
                timeout=self.timeout + 0.25,
            )
        except (OSError, TimeoutError):
            icmp_reachable = False

        if icmp_reachable:
            methods.append("icmp")
            confidence: str = "high"
        else:
            confidence = "medium"
            for port in self.tcp_ports:
                try:
                    reachable = await asyncio.wait_for(
                        self.tcp_probe(ip_address, port, self.timeout),
                        timeout=self.timeout + 0.25,
                    )
                except (OSError, TimeoutError):
                    reachable = False
                if reachable:
                    methods.append(f"tcp:{port}")
                    break

        if not methods:
            return None

        hostname, mac_address = await asyncio.gather(
            asyncio.to_thread(self.hostname_resolver, ip_address),
            asyncio.to_thread(self.mac_resolver, ip_address),
        )
        return DiscoveryResultResponse(
            ip_address=ip_address,
            mac_address=mac_address,
            hostname=hostname,
            device_type=DeviceType.UNKNOWN,
            detection_methods=methods,
            discovered_at=utc_now(),
            reachability_confidence=confidence,
        )
