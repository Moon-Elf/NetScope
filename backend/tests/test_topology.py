import ipaddress
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.core.utc import utc_now
from app.models.device import Device, DeviceStatus
from app.models.status_history import StatusHistory
from app.schemas.network import NetworkInterfaceResponse, NetworkInterfacesResponse
from app.services.topology_service import TopologyFilterError, TopologyService


def interface(
    cidr: str,
    gateway: str | None = None,
    name: str = "Ethernet",
) -> NetworkInterfacesResponse:
    network = ipaddress.IPv4Network(cidr, strict=True)
    address = str(network.network_address + 1)
    return NetworkInterfacesResponse(
        interfaces=[
            NetworkInterfaceResponse(
                interface_name=name,
                ipv4_address=address,
                netmask=str(network.netmask),
                cidr=cidr,
                is_up=True,
                mac_address="00:11:22:33:44:55",
                default_gateway=gateway,
            )
        ]
    )


def add_device(
    session_factory: sessionmaker[Session],
    ip_address: str,
    *,
    status: DeviceStatus = DeviceStatus.ONLINE,
    mac_address: str | None = None,
    hostname: str | None = None,
    device_type: str = "unknown",
) -> Device:
    with session_factory() as session:
        device = Device(
            ip_address=ip_address,
            mac_address=mac_address,
            hostname=hostname,
            device_type=device_type,
            status=status,
        )
        session.add(device)
        session.commit()
        session.refresh(device)
        return device


def make_topology_service(
    session_factory: sessionmaker[Session],
    interface_data: NetworkInterfacesResponse,
) -> TopologyService:
    return TopologyService(
        session_factory,
        interface_provider=lambda: interface_data,
    )


def test_empty_topology(session_factory: sessionmaker[Session]) -> None:
    topology = make_topology_service(
        session_factory, interface("192.168.1.0/24")
    ).generate_topology()

    assert topology.nodes == []
    assert topology.relationships == []
    assert len(topology.network_groups) == 1
    assert topology.total_node_count == 0
    assert topology.topology_classification == "logical_network_topology"


def test_single_device_and_gateway_presence(
    session_factory: sessionmaker[Session],
) -> None:
    add_device(
        session_factory,
        "192.168.1.20",
        mac_address=None,
        hostname=None,
    )
    topology = make_topology_service(
        session_factory,
        interface("192.168.1.0/24", gateway="192.168.1.1"),
    ).generate_topology()

    assert len(topology.nodes) == 2
    device_node = next(node for node in topology.nodes if node.device_id is not None)
    gateway_node = next(node for node in topology.nodes if node.node_category == "gateway")
    assert device_node.mac_address is None
    assert gateway_node.confirmed is False
    assert topology.network_groups[0].device_count == 1
    assert topology.network_groups[0].gateway_ip == "192.168.1.1"


def test_gateway_matched_to_inventory_is_not_duplicated(
    session_factory: sessionmaker[Session],
) -> None:
    gateway = add_device(
        session_factory,
        "192.168.2.1",
        mac_address="aa:bb:cc:dd:ee:ff",
        hostname="gateway",
        device_type="router",
    )
    topology = make_topology_service(
        session_factory,
        interface("192.168.2.0/24", gateway="192.168.2.1"),
    ).generate_topology()

    gateway_nodes = [
        node for node in topology.nodes if node.node_category == "gateway"
    ]
    assert len(gateway_nodes) == 1
    assert gateway_nodes[0].device_id == gateway.id
    assert gateway_nodes[0].confirmed is True
    assert topology.gateways[0].confirmed_in_inventory is True
    assert len(
        [node for node in topology.nodes if node.ip_address == "192.168.2.1"]
    ) == 1


def test_multiple_subnet_groups(
    session_factory: sessionmaker[Session],
) -> None:
    add_device(session_factory, "10.0.1.10")
    add_device(session_factory, "10.0.2.10")
    data = NetworkInterfacesResponse(
        interfaces=[
            interface("10.0.1.0/24", "10.0.1.1", "LAN1").interfaces[0],
            interface("10.0.2.0/24", "10.0.2.1", "LAN2").interfaces[0],
        ]
    )

    topology = make_topology_service(session_factory, data).generate_topology()

    assert {group.network_cidr for group in topology.network_groups} == {
        "10.0.1.0/24",
        "10.0.2.0/24",
    }
    assert len(topology.gateways) == 2


def test_offline_and_unknown_filters(
    session_factory: sessionmaker[Session],
) -> None:
    add_device(
        session_factory,
        "192.168.3.10",
        status=DeviceStatus.OFFLINE,
    )
    add_device(
        session_factory,
        "192.168.3.11",
        status=DeviceStatus.UNKNOWN,
    )

    topology = make_topology_service(
        session_factory, interface("192.168.3.0/24")
    ).generate_topology(include_offline=False, include_unknown=False)

    assert topology.nodes == []
    assert topology.offline_count == 0
    assert topology.unknown_count == 0


def test_network_filter_returns_only_selected_subnet(
    session_factory: sessionmaker[Session],
) -> None:
    add_device(session_factory, "192.168.4.10")
    add_device(session_factory, "192.168.5.10")
    data = NetworkInterfacesResponse(
        interfaces=[
            interface("192.168.4.0/24", "192.168.4.1", "LAN4").interfaces[0],
            interface("192.168.5.0/24", "192.168.5.1", "LAN5").interfaces[0],
        ]
    )

    topology = make_topology_service(
        session_factory, data
    ).generate_topology(network_cidr="192.168.4.0/24")

    device_nodes = [
        node for node in topology.nodes if node.device_id is not None
    ]
    assert all(
        ipaddress.IPv4Address(node.ip_address) in ipaddress.IPv4Network("192.168.4.0/24")
        for node in device_nodes
    )
    assert [group.network_cidr for group in topology.network_groups] == [
        "192.168.4.0/24"
    ]


def test_invalid_cidr_filter(
    session_factory: sessionmaker[Session],
) -> None:
    service = make_topology_service(
        session_factory, interface("192.168.1.0/24")
    )
    with pytest.raises(TopologyFilterError):
        service.generate_topology(network_cidr="8.8.8.0/24")
    with pytest.raises(TopologyFilterError):
        service.generate_topology(network_cidr="192.168.1.1/24")


def test_relationship_evidence_and_duplicate_prevention(
    session_factory: sessionmaker[Session],
) -> None:
    add_device(session_factory, "172.16.0.10")
    topology = make_topology_service(
        session_factory,
        interface("172.16.0.0/24", gateway="172.16.0.1"),
    ).generate_topology()

    evidence = {
        (
            relationship.relationship_type,
            relationship.evidence_source,
            relationship.observed,
        )
        for relationship in topology.relationships
    }
    assert ("gateway_to_network", "local_interface_routing", True) in evidence
    assert ("network_to_device", "ip_subnet_membership", False) in evidence
    keys = [
        (
            relationship.source_node_id,
            relationship.target_node_id,
            relationship.relationship_type,
        )
        for relationship in topology.relationships
    ]
    assert len(keys) == len(set(keys))


def test_latest_latency_is_added_to_node(
    session_factory: sessionmaker[Session],
) -> None:
    device = add_device(session_factory, "192.168.8.10")
    with session_factory() as session:
        now = utc_now()
        session.add_all(
            [
                StatusHistory(
                    device_id=device.id,
                    status=DeviceStatus.ONLINE,
                    latency_ms=12.5,
                    checked_at=now - timedelta(minutes=1),
                    detection_method="icmp",
                ),
                StatusHistory(
                    device_id=device.id,
                    status=DeviceStatus.ONLINE,
                    latency_ms=9.5,
                    checked_at=now,
                    detection_method="tcp:80",
                ),
            ]
        )
        session.commit()

    topology = make_topology_service(
        session_factory, interface("192.168.8.0/24")
    ).generate_topology()
    node = next(node for node in topology.nodes if node.device_id == device.id)
    assert node.latency_ms == 9.5


def test_api_topology_schema_and_filter_validation(
    client: TestClient,
) -> None:
    response = client.get("/api/network/topology")
    assert response.status_code == 200
    body = response.json()
    assert body["topology_classification"] == "logical_network_topology"
    assert "nodes" in body
    assert "relationships" in body
    assert "network_groups" in body

    invalid = client.get(
        "/api/network/topology",
        params={"network_cidr": "8.8.8.0/24"},
    )
    assert invalid.status_code == 422
