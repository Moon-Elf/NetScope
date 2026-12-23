import hashlib
import ipaddress
from collections.abc import Callable
from typing import Literal
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from app.core.utc import utc_now
from app.models.device import Device, DeviceStatus
from app.repositories.device_repository import DeviceRepository, device_repository
from app.repositories.monitoring_repository import MonitoringRepository
from app.schemas.network import NetworkInterfacesResponse
from app.schemas.topology import (
    TopologyGateway,
    TopologyNetworkGroup,
    TopologyNode,
    TopologyRelationship,
    TopologyResponse,
)
from app.services.network_service import get_local_interfaces
from app.utils.network_utils import (
    NetworkValidationError,
    validate_scan_network,
)


class TopologyFilterError(ValueError):
    pass


class TopologyService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        devices: DeviceRepository = device_repository,
        monitoring_repository: MonitoringRepository | None = None,
        interface_provider: Callable[[], NetworkInterfacesResponse] = get_local_interfaces,
    ) -> None:
        self.session_factory = session_factory
        self.devices = devices
        self.monitoring_repository = monitoring_repository or MonitoringRepository()
        self.interface_provider = interface_provider

    def generate_topology(
        self,
        *,
        network_cidr: str | None = None,
        include_offline: bool = True,
        include_unknown: bool = True,
    ) -> TopologyResponse:
        selected_network = self._validate_filter(network_cidr)
        interface_data = self.interface_provider()

        with self.session_factory() as session:
            devices = self.devices.get_all_for_topology(session)
            all_devices = list(devices)
            latencies = self.monitoring_repository.get_latest_latency_by_device(session)

        filtered_devices = [
            device
            for device in devices
            if (include_offline or device.status != DeviceStatus.OFFLINE)
            and (include_unknown or device.status != DeviceStatus.UNKNOWN)
        ]

        known_networks = self._known_networks(interface_data, selected_network)
        if selected_network is not None:
            selected_cidr = selected_network.with_prefixlen
            if not any(str(network) == selected_cidr for network in known_networks):
                known_networks.append(selected_network)

        nodes: dict[str, TopologyNode] = {}
        gateway_records: list[TopologyGateway] = []
        gateway_routes = self._gateway_routes(interface_data)
        gateway_map: dict[str, str] = {}

        for gateway_ip, interface_name, cidr in gateway_routes:
            if selected_network is not None:
                if cidr is None:
                    continue
                try:
                    gateway_cidr = ipaddress.IPv4Network(cidr, strict=True)
                except ValueError:
                    continue
                if not gateway_cidr.subnet_of(selected_network):
                    continue
            gateway_map[gateway_ip] = cidr or ""
            matching_device = next(
                (
                    device
                    for device in all_devices
                    if device.ip_address == gateway_ip
                ),
                None,
            )
            gateway_allowed = (
                matching_device is None
                or (
                    (include_offline or matching_device.status != DeviceStatus.OFFLINE)
                    and (
                        include_unknown
                        or matching_device.status != DeviceStatus.UNKNOWN
                    )
                )
            )
            confirmed = matching_device is not None
            node_id = (
                f"device-{matching_device.id}"
                if matching_device is not None
                else f"gateway-{gateway_ip}"
            )
            gateway_records.append(
                TopologyGateway(
                    gateway_ip=gateway_ip,
                    node_id=node_id,
                    interface_name=interface_name,
                    network_cidr=cidr,
                    confirmed_in_inventory=confirmed,
                    evidence_source="local_interface_routing",
                )
            )
            if confirmed and matching_device is not None and gateway_allowed:
                nodes[node_id] = self._device_node(
                    matching_device,
                    latencies.get(matching_device.id),
                    node_category="gateway",
                    confirmed=True,
                )
            elif include_unknown:
                nodes[node_id] = TopologyNode(
                    node_id=node_id,
                    device_id=None,
                    display_name=f"Gateway {gateway_ip}",
                    ip_address=gateway_ip,
                    mac_address=None,
                    device_type="unknown",
                    status=DeviceStatus.UNKNOWN,
                    latency_ms=None,
                    last_seen=None,
                    node_category="gateway",
                    confirmed=False,
                )

        membership: dict[UUID, ipaddress.IPv4Network] = {}
        for device in filtered_devices:
            try:
                address = ipaddress.IPv4Address(device.ip_address)
            except ipaddress.AddressValueError:
                continue
            if selected_network is not None and address not in selected_network:
                continue

            network = self._find_membership_network(address, known_networks)
            if network is None:
                network = ipaddress.IPv4Network(f"{address}/24", strict=False)
                if selected_network is not None and network != selected_network:
                    continue
            membership[device.id] = network
            node_id = f"device-{device.id}"
            if node_id not in nodes:
                category = self._node_category(device)
                nodes[node_id] = self._device_node(
                    device,
                    latencies.get(device.id),
                    node_category=category,
                    confirmed=True,
                )

        relationships: list[TopologyRelationship] = []
        relationship_keys: set[tuple[str, str, str]] = set()
        network_groups: list[TopologyNetworkGroup] = []

        relevant_networks: dict[str, ipaddress.IPv4Network] = {}
        for network in known_networks:
            network_text = network.with_prefixlen
            if selected_network is not None and network != selected_network:
                continue
            device_count = sum(
                1 for network_for_device in membership.values()
                if network_for_device == network
            )
            gateway_ip = next(
                (
                    gateway_ip
                    for gateway_ip, cidr in gateway_map.items()
                    if cidr and str(ipaddress.IPv4Network(cidr, strict=True)) == network_text
                ),
                None,
            )
            network_id = self._network_id(network_text)
            relevant_networks[network_text] = network
            network_groups.append(
                TopologyNetworkGroup(
                    network_id=network_id,
                    network_cidr=network_text,
                    display_name=f"Subnet {network_text}",
                    device_count=device_count,
                    gateway_ip=gateway_ip,
                    evidence_source="local_interface",
                    confidence=1.0,
                    inferred=False,
                )
            )

        if selected_network is not None:
            network_text = selected_network.with_prefixlen
            if network_text not in relevant_networks:
                relevant_networks[network_text] = selected_network
                network_groups.append(
                    TopologyNetworkGroup(
                        network_id=self._network_id(network_text),
                        network_cidr=network_text,
                        display_name=f"Subnet {network_text}",
                        device_count=sum(
                            network == selected_network
                            for network in membership.values()
                        ),
                        gateway_ip=next(
                            (
                                gateway_ip
                                for gateway_ip, cidr in gateway_map.items()
                                if cidr
                                and ipaddress.IPv4Network(cidr, strict=True).subnet_of(
                                    selected_network
                                )
                            ),
                            None,
                        ),
                        evidence_source="network_filter",
                        confidence=1.0,
                        inferred=True,
                    )
                )

        for gateway in gateway_records:
            if gateway.network_cidr is None:
                continue
            gateway_network = ipaddress.IPv4Network(
                gateway.network_cidr, strict=True
            )
            network_text = gateway_network.with_prefixlen
            if network_text not in relevant_networks:
                continue
            network_id = self._network_id(network_text)
            relationship = self._relationship(
                gateway.node_id,
                network_id,
                "gateway_to_network",
                "local_interface_routing",
                1.0,
                True,
            )
            if (relationship.source_node_id, relationship.target_node_id, relationship.relationship_type) not in relationship_keys:
                relationship_keys.add(
                    (
                        relationship.source_node_id,
                        relationship.target_node_id,
                        relationship.relationship_type,
                    )
                )
                relationships.append(relationship)

        for device_id, network in membership.items():
            device = next(
                (item for item in filtered_devices if item.id == device_id),
                None,
            )
            if device is None:
                continue
            network_id = self._network_id(network.with_prefixlen)
            relationship = self._relationship(
                network_id,
                f"device-{device.id}",
                "network_to_device",
                "ip_subnet_membership",
                0.8,
                False,
            )
            key = (
                relationship.source_node_id,
                relationship.target_node_id,
                relationship.relationship_type,
            )
            if key not in relationship_keys:
                relationship_keys.add(key)
                relationships.append(relationship)

        network_groups.sort(key=lambda group: group.network_cidr)
        ordered_nodes = [nodes[key] for key in sorted(nodes)]
        ordered_relationships = sorted(
            relationships,
            key=lambda relationship: (
                relationship.source_node_id,
                relationship.target_node_id,
                relationship.relationship_id,
            ),
        )
        return TopologyResponse(
            nodes=ordered_nodes,
            relationships=ordered_relationships,
            network_groups=network_groups,
            gateways=gateway_records,
            total_node_count=len(ordered_nodes),
            total_edge_count=len(ordered_relationships),
            online_count=sum(
                node.status == DeviceStatus.ONLINE for node in ordered_nodes
            ),
            offline_count=sum(
                node.status == DeviceStatus.OFFLINE for node in ordered_nodes
            ),
            unknown_count=sum(
                node.status == DeviceStatus.UNKNOWN for node in ordered_nodes
            ),
            generated_at=utc_now(),
            topology_classification="logical_network_topology",
        )

    build_topology = generate_topology

    @staticmethod
    def _validate_filter(
        network_cidr: str | None,
    ) -> ipaddress.IPv4Network | None:
        if network_cidr is None:
            return None
        try:
            return validate_scan_network(network_cidr)
        except NetworkValidationError as error:
            raise TopologyFilterError(str(error)) from error

    @staticmethod
    def _known_networks(
        interface_data: NetworkInterfacesResponse,
        selected_network: ipaddress.IPv4Network | None,
    ) -> list[ipaddress.IPv4Network]:
        networks: list[ipaddress.IPv4Network] = []
        for interface in interface_data.interfaces:
            if not interface.cidr:
                continue
            try:
                network = ipaddress.IPv4Network(interface.cidr, strict=True)
            except ValueError:
                continue
            if selected_network is not None and network != selected_network:
                continue
            if network not in networks:
                networks.append(network)
        return networks

    @staticmethod
    def _gateway_routes(
        interface_data: NetworkInterfacesResponse,
    ) -> list[tuple[str, str | None, str | None]]:
        routes: list[tuple[str, str | None, str | None]] = []
        seen: set[str] = set()
        for interface in interface_data.interfaces:
            gateway = interface.default_gateway
            if gateway is None or gateway in seen:
                continue
            seen.add(gateway)
            routes.append(
                (gateway, interface.interface_name, interface.cidr)
            )
        return routes

    @staticmethod
    def _find_membership_network(
        address: ipaddress.IPv4Address,
        networks: list[ipaddress.IPv4Network],
    ) -> ipaddress.IPv4Network | None:
        for network in networks:
            if address in network:
                return network
        return None

    @staticmethod
    def _node_category(
        device: Device,
    ) -> Literal["gateway", "router", "computer", "server", "mobile", "iot", "unknown"]:
        type_name = str(device.device_type).lower()
        if type_name in {"router", "switch"}:
            return "router"
        if type_name == "server":
            return "server"
        if type_name == "mobile":
            return "mobile"
        if type_name == "iot":
            return "iot"
        if type_name in {"workstation", "printer", "other", "unknown"}:
            return "computer" if type_name == "workstation" else (
                "unknown" if type_name == "unknown" else "computer"
            )
        return "unknown"

    @staticmethod
    def _device_node(
        device: Device,
        latency_ms: float | None,
        *,
        node_category: Literal[
            "gateway", "router", "computer", "server", "mobile", "iot", "unknown"
        ],
        confirmed: bool,
    ) -> TopologyNode:
        return TopologyNode(
            node_id=f"device-{device.id}",
            device_id=device.id,
            display_name=device.hostname or device.ip_address,
            ip_address=device.ip_address,
            mac_address=device.mac_address,
            device_type=device.device_type,
            status=device.status,
            latency_ms=latency_ms,
            last_seen=device.last_seen,
            node_category=node_category,
            confirmed=confirmed,
        )

    @staticmethod
    def _network_id(network_cidr: str) -> str:
        return f"network-{network_cidr.replace('/', '-').replace('.', '-')}"

    @staticmethod
    def _relationship(
        source_node_id: str,
        target_node_id: str,
        relationship_type: Literal[
            "gateway_to_network",
            "network_to_device",
        ],
        evidence_source: str,
        confidence: float,
        observed: bool,
    ) -> TopologyRelationship:
        seed = (
            f"{source_node_id}|{target_node_id}|{relationship_type}"
            f"|{evidence_source}"
        )
        relationship_id = (
            "edge-"
            + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]
        )
        return TopologyRelationship(
            relationship_id=relationship_id,
            source_node_id=source_node_id,
            target_node_id=target_node_id,
            relationship_type=relationship_type,
            evidence_source=evidence_source,
            confidence=confidence,
            observed=observed,
        )
