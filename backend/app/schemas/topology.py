from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel

from app.models.device import DeviceStatus

TopologyNodeCategory = Literal[
    "gateway",
    "router",
    "computer",
    "server",
    "mobile",
    "iot",
    "unknown",
]
TopologyRelationshipType = Literal[
    "gateway_to_network",
    "network_to_device",
]


class TopologyNode(BaseModel):
    node_id: str
    device_id: UUID | None
    display_name: str
    ip_address: str
    mac_address: str | None
    device_type: str
    status: DeviceStatus
    latency_ms: float | None
    last_seen: AwareDatetime | None
    node_category: TopologyNodeCategory
    confirmed: bool


class TopologyRelationship(BaseModel):
    relationship_id: str
    source_node_id: str
    target_node_id: str
    relationship_type: TopologyRelationshipType
    evidence_source: str
    confidence: float
    observed: bool


class TopologyNetworkGroup(BaseModel):
    network_id: str
    network_cidr: str
    display_name: str
    device_count: int
    gateway_ip: str | None
    evidence_source: str
    confidence: float
    inferred: bool


class TopologyGateway(BaseModel):
    gateway_ip: str
    node_id: str
    interface_name: str | None
    network_cidr: str | None
    confirmed_in_inventory: bool
    evidence_source: str


class TopologyResponse(BaseModel):
    nodes: list[TopologyNode]
    relationships: list[TopologyRelationship]
    network_groups: list[TopologyNetworkGroup]
    gateways: list[TopologyGateway]
    total_node_count: int
    total_edge_count: int
    online_count: int
    offline_count: int
    unknown_count: int
    generated_at: datetime
    topology_classification: Literal["logical_network_topology"]
