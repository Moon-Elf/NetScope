import asyncio
import socket
import threading
import time
from ipaddress import IPv4Network
from types import SimpleNamespace
from typing import Any

import psutil
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.utc import utc_now
from app.main import create_app
from app.models.device import Device, DeviceStatus
from app.models.scan_session import ScanSession, ScanStatus
from app.schemas.discovery import DiscoveryResultResponse
from app.services.device_service import DeviceService
from app.services.discovery_service import (
    DiscoveryService,
    parse_neighbor_mac,
    resolve_hostname,
)
from app.utils.network_utils import NetworkValidationError, validate_scan_network


@pytest.mark.parametrize(
    "cidr",
    [
        "192.168.1.0",
        "192.168.1.1/24",
        "not-a-network",
        "192.168.1.0/33",
    ],
)
def test_invalid_cidr_is_rejected(cidr: str) -> None:
    with pytest.raises(NetworkValidationError):
        validate_scan_network(cidr)


@pytest.mark.parametrize(
    ("cidr", "message"),
    [
        ("2001:db8::/64", "IPv6"),
        ("8.8.8.0/24", "private or link-local"),
        ("192.168.0.0/23", "too large"),
    ],
)
def test_unsupported_cidr_is_rejected(cidr: str, message: str) -> None:
    with pytest.raises(NetworkValidationError, match=message):
        validate_scan_network(cidr)


def test_private_network_validation() -> None:
    assert str(validate_scan_network("192.168.1.0/24")) == "192.168.1.0/24"
    assert str(validate_scan_network("169.254.2.0/24")) == "169.254.2.0/24"


def test_local_interfaces_endpoint_uses_psutil(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    link_family = getattr(psutil, "AF_LINK", getattr(socket, "AF_PACKET", None))
    addresses = {
        "eth-test": [
            SimpleNamespace(
                family=socket.AF_INET,
                address="192.168.7.12",
                netmask="255.255.255.0",
            ),
            SimpleNamespace(
                family=link_family,
                address="AA:BB:CC:DD:EE:FF",
                netmask=None,
            ),
        ]
    }
    stats = {"eth-test": SimpleNamespace(isup=True)}
    monkeypatch.setattr(
        "app.services.network_service.psutil.net_if_addrs", lambda: addresses
    )
    monkeypatch.setattr(
        "app.services.network_service.psutil.net_if_stats", lambda: stats
    )

    response = client.get("/api/network/interfaces")

    assert response.status_code == 200
    interface = response.json()["interfaces"][0]
    assert interface["interface_name"] == "eth-test"
    assert interface["ipv4_address"] == "192.168.7.12"
    assert interface["cidr"] == "192.168.7.0/24"
    assert interface["is_up"] is True
    assert interface["mac_address"] == "aa:bb:cc:dd:ee:ff"
    assert interface["source"] == "local_machine"


def test_discovery_uses_icmp_tcp_and_resolves_metadata() -> None:
    calls: list[tuple[str, int]] = []

    async def icmp_probe(ip_address: str, timeout: float) -> bool:
        return ip_address.endswith(".1")

    async def tcp_probe(ip_address: str, port: int, timeout: float) -> bool:
        calls.append((ip_address, port))
        return ip_address.endswith(".2") and port == 443

    def hostname_resolver(ip_address: str) -> str | None:
        return "host-two.local" if ip_address.endswith(".2") else None

    def mac_resolver(ip_address: str) -> str | None:
        return "aa:bb:cc:dd:ee:02" if ip_address.endswith(".2") else None

    service = DiscoveryService(
        timeout=0.1,
        max_concurrency=2,
        tcp_ports=(80, 443),
        icmp_probe=icmp_probe,
        tcp_probe=tcp_probe,
        hostname_resolver=hostname_resolver,
        mac_resolver=mac_resolver,
    )

    results, checked = asyncio.run(
        service.scan(validate_scan_network("192.168.50.0/30"))
    )
    by_ip = {result.ip_address: result for result in results}

    assert checked == 2
    assert by_ip["192.168.50.1"].detection_methods == ["icmp"]
    assert by_ip["192.168.50.1"].hostname is None
    assert by_ip["192.168.50.2"].detection_methods == ["tcp:443"]
    assert by_ip["192.168.50.2"].hostname == "host-two.local"
    assert by_ip["192.168.50.2"].mac_address == "aa:bb:cc:dd:ee:02"
    assert by_ip["192.168.50.2"].device_type.value == "unknown"
    assert by_ip["192.168.50.2"].reachability_confidence == "medium"
    assert calls == [
        ("192.168.50.2", 80),
        ("192.168.50.2", 443),
    ]


def test_hostname_resolution_and_neighbor_mac_parsing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        socket,
        "gethostbyaddr",
        lambda address: ("printer.local", [], [address]),
    )

    assert resolve_hostname("192.168.1.25") == "printer.local"
    assert parse_neighbor_mac(
        "192.168.1.25 dev eth0 lladdr AA:BB:CC:DD:EE:FF REACHABLE"
    ) == "aa:bb:cc:dd:ee:ff"
    assert parse_neighbor_mac("no neighbour entry") is None


def test_discovered_device_merge_preserves_custom_properties(
    session_factory: sessionmaker[Session],
) -> None:
    service = DeviceService()
    with session_factory() as session:
        device = Device(
            ip_address="192.168.60.5",
            mac_address="00:11:22:33:44:55",
            hostname="custom-device-name",
            device_type="router",
            status=DeviceStatus.OFFLINE,
        )
        session.add(device)
        session.commit()
        original_first_seen = device.first_seen

        updated = service.record_discovery(
            session,
            ip_address="192.168.60.5",
            mac_address="aa:bb:cc:dd:ee:ff",
            hostname="reverse-dns-name",
            discovered_at=utc_now(),
        )

        assert updated.id == device.id
        assert updated.hostname == "custom-device-name"
        assert updated.device_type == "router"
        assert updated.mac_address == "00:11:22:33:44:55"
        assert updated.status == DeviceStatus.ONLINE
        assert updated.first_seen == original_first_seen


class ImmediateDiscoveryService(DiscoveryService):
    async def scan(
        self,
        network: IPv4Network,
        on_address_checked: Any = None,
    ) -> tuple[list[DiscoveryResultResponse], int]:
        result = DiscoveryResultResponse(
            ip_address=str(next(network.hosts())),
            mac_address=None,
            hostname="lab-host.local",
            detection_methods=["tcp:80"],
            discovered_at=utc_now(),
            reachability_confidence="medium",
        )
        if on_address_checked is not None:
            await on_address_checked(1, result)
        return [result], 1


class BlockingDiscoveryService(DiscoveryService):
    def __init__(self) -> None:
        self.started = threading.Event()

    async def scan(
        self,
        network: IPv4Network,
        on_address_checked: Any = None,
    ) -> tuple[list[DiscoveryResultResponse], int]:
        self.started.set()
        await asyncio.Future()


@pytest.fixture
def immediate_scan_client(
    test_engine,
    session_factory: sessionmaker[Session],
    monitoring_settings,
):
    with TestClient(
        create_app(
            test_engine,
            session_factory,
            discovery_service=ImmediateDiscoveryService(),
            monitoring_settings=monitoring_settings,
        )
    ) as test_client:
        yield test_client


def wait_for_scan(
    client: TestClient, scan_id: str, expected: str
) -> dict[str, Any]:
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        response = client.get(f"/api/discovery/history/{scan_id}")
        assert response.status_code == 200
        scan = response.json()
        if scan["status"] == expected:
            return scan
        time.sleep(0.01)
    raise AssertionError(f"Scan {scan_id} did not reach {expected}")


def test_scan_session_creation_completion_and_history(
    immediate_scan_client: TestClient,
) -> None:
    response = immediate_scan_client.post(
        "/api/discovery/scan", json={"network_cidr": "192.168.70.0/30"}
    )

    assert response.status_code == 202
    scan_id = response.json()["id"]
    assert response.json()["network_cidr"] == "192.168.70.0/30"
    completed = wait_for_scan(immediate_scan_client, scan_id, "completed")
    assert completed["addresses_checked"] == 1
    assert completed["discovered_count"] == 1
    assert completed["duration_ms"] is not None
    assert completed["results"][0]["detection_methods"] == ["tcp:80"]

    history = immediate_scan_client.get("/api/discovery/history")
    assert history.status_code == 200
    assert history.json()["total"] == 1
    assert history.json()["items"][0]["id"] == scan_id


def test_discovery_api_rejects_unsupported_cidr(client: TestClient) -> None:
    response = client.post(
        "/api/discovery/scan", json={"network_cidr": "8.8.8.0/24"}
    )

    assert response.status_code == 422


def test_scan_cancellation_and_concurrent_scan_protection(
    test_engine, session_factory: sessionmaker[Session], monitoring_settings
) -> None:
    blocking_discovery = BlockingDiscoveryService()
    with TestClient(
        create_app(
            test_engine,
            session_factory,
            discovery_service=blocking_discovery,
            monitoring_settings=monitoring_settings,
        )
    ) as scan_client:
        started = scan_client.post(
            "/api/discovery/scan", json={"network_cidr": "192.168.80.0/30"}
        )
        assert started.status_code == 202
        scan_id = started.json()["id"]
        assert blocking_discovery.started.wait(timeout=1)
        status_response = scan_client.get("/api/discovery/status")
        assert status_response.json()["is_scanning"] is True
        assert status_response.json()["active_scan"]["id"] == scan_id

        second = scan_client.post(
            "/api/discovery/scan", json={"network_cidr": "192.168.81.0/30"}
        )
        assert second.status_code == 409

        cancelled = scan_client.post(f"/api/discovery/cancel/{scan_id}")
        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "cancelled"


def test_device_is_created_from_scan_observation(
    immediate_scan_client: TestClient,
    session_factory: sessionmaker[Session],
) -> None:
    started = immediate_scan_client.post(
        "/api/discovery/scan", json={"network_cidr": "192.168.70.0/30"}
    )
    scan_id = started.json()["id"]
    wait_for_scan(immediate_scan_client, scan_id, "completed")

    with session_factory() as session:
        device = session.scalar(
            select(Device).where(Device.ip_address == "192.168.70.1")
        )
        assert device is not None
        assert device.status == DeviceStatus.ONLINE
        assert device.hostname == "lab-host.local"
        assert device.device_type == "unknown"


def test_scan_history_missing_id_returns_404(client: TestClient) -> None:
    response = client.get(
        "/api/discovery/history/1c4f0846-38bc-47c2-9fb5-6da4b1728b90"
    )

    assert response.status_code == 404


def test_scan_session_model_is_registered(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        scan = ScanSession(
            network_cidr="192.168.90.0/24",
            status=ScanStatus.COMPLETED,
            active_key=None,
        )
        session.add(scan)
        session.commit()
        assert scan.id is not None
