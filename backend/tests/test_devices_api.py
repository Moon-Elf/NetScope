
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.database import create_database_engine, initialize_database
from app.models.device import Device


def create_device(
    client: TestClient, ip_address: str, status: str = "unknown"
) -> dict[str, object]:
    response = client.post(
        "/api/devices",
        json={"ip_address": ip_address, "status": status},
    )
    assert response.status_code == 201
    return response.json()


def test_database_initialization_preserves_existing_data(
    test_engine, session_factory: sessionmaker[Session]
) -> None:
    initialize_database(test_engine)
    with session_factory() as session:
        session.add(Device(ip_address="192.0.2.10"))
        session.commit()

    initialize_database(test_engine)

    with session_factory() as session:
        device = session.scalar(select(Device).where(Device.ip_address == "192.0.2.10"))
        assert device is not None
        assert device.created_at.utcoffset().total_seconds() == 0
        assert device.first_seen.utcoffset().total_seconds() == 0


def test_database_engine_creates_parent_directory(tmp_path: Path) -> None:
    database_path = tmp_path / "nested" / "data" / "netscope.db"

    engine = create_database_engine(database_path)
    initialize_database(engine)

    assert database_path.is_file()
    engine.dispose()


def test_database_path_uses_environment_configuration(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    configured_path = tmp_path / "custom" / "netscope.db"
    monkeypatch.setenv("NETSCOPE_DATABASE_PATH", str(configured_path))

    assert Settings().resolved_database_path() == configured_path


def test_create_device_and_retrieve_by_id(client: TestClient) -> None:
    created = create_device(client, "192.0.2.11")
    retrieved = client.get(f"/api/devices/{created['id']}")

    assert retrieved.status_code == 200
    assert retrieved.json()["ip_address"] == "192.0.2.11"
    assert retrieved.json()["device_type"] == "unknown"
    assert retrieved.json()["status"] == "unknown"
    assert retrieved.json()["created_at"].endswith(("Z", "+00:00"))


def test_duplicate_ip_is_rejected(client: TestClient) -> None:
    create_device(client, "192.0.2.12")

    response = client.post("/api/devices", json={"ip_address": "192.0.2.12"})

    assert response.status_code == 409
    assert "already exists" in response.json()["detail"]


@pytest.mark.parametrize(
    "payload",
    [
        {"ip_address": "not-an-ip"},
        {"ip_address": "192.0.2.13", "mac_address": "not-a-mac"},
        {"ip_address": "192.0.2.13", "device_type": "spaceship"},
        {"ip_address": "192.0.2.13", "status": "reachable"},
    ],
)
def test_invalid_device_fields_are_rejected(
    client: TestClient, payload: dict[str, str]
) -> None:
    response = client.post("/api/devices", json=payload)

    assert response.status_code == 422


def test_valid_ipv6_and_mac_are_accepted(client: TestClient) -> None:
    response = client.post(
        "/api/devices",
        json={"ip_address": "2001:db8::1", "mac_address": "AA-BB-CC-DD-EE-FF"},
    )

    assert response.status_code == 201
    assert response.json()["ip_address"] == "2001:db8::1"
    assert response.json()["mac_address"] == "aa:bb:cc:dd:ee:ff"


def test_update_device_rejects_managed_timestamps(client: TestClient) -> None:
    device = create_device(client, "192.0.2.14")

    response = client.patch(
        f"/api/devices/{device['id']}",
        json={"hostname": "gateway", "created_at": "2020-01-01T00:00:00Z"},
    )

    assert response.status_code == 422


def test_update_device_fields(client: TestClient) -> None:
    device = create_device(client, "192.0.2.15")

    response = client.patch(
        f"/api/devices/{device['id']}",
        json={"hostname": " gateway ", "device_type": "router", "status": "online"},
    )

    assert response.status_code == 200
    assert response.json()["hostname"] == "gateway"
    assert response.json()["device_type"] == "router"
    assert response.json()["status"] == "online"


def test_update_device_rejects_duplicate_ip(client: TestClient) -> None:
    create_device(client, "192.0.2.26")
    device = create_device(client, "192.0.2.27")

    response = client.patch(
        f"/api/devices/{device['id']}", json={"ip_address": "192.0.2.26"}
    )

    assert response.status_code == 409


def test_delete_device(client: TestClient) -> None:
    device = create_device(client, "192.0.2.16")

    response = client.delete(f"/api/devices/{device['id']}")

    assert response.status_code == 204
    assert client.get(f"/api/devices/{device['id']}").status_code == 404


def test_device_pagination(client: TestClient) -> None:
    for address in ("192.0.2.17", "192.0.2.18", "192.0.2.19"):
        create_device(client, address)

    response = client.get("/api/devices?page=2&page_size=2")

    assert response.status_code == 200
    assert response.json()["total"] == 3
    assert response.json()["page"] == 2
    assert response.json()["total_pages"] == 2
    assert len(response.json()["items"]) == 1


def test_device_list_supports_sorting(client: TestClient) -> None:
    create_device(client, "192.0.2.28")
    create_device(client, "192.0.2.29")

    response = client.get("/api/devices?sort_by=ip_address&sort_order=desc")

    assert response.status_code == 200
    assert [item["ip_address"] for item in response.json()["items"]] == [
        "192.0.2.29",
        "192.0.2.28",
    ]


def test_device_status_filter_and_search(client: TestClient) -> None:
    create_device(client, "192.0.2.20", "online")
    device = create_device(client, "192.0.2.21", "offline")
    client.patch(f"/api/devices/{device['id']}", json={"hostname": "desk-node"})

    response = client.get("/api/devices?status=offline&search=desk-node")

    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert response.json()["items"][0]["hostname"] == "desk-node"


def test_dashboard_uses_database_statistics(client: TestClient) -> None:
    create_device(client, "192.0.2.22", "online")
    create_device(client, "192.0.2.23", "online")
    create_device(client, "192.0.2.24", "offline")
    create_device(client, "192.0.2.25", "unknown")

    response = client.get("/api/dashboard/summary")

    assert response.status_code == 200
    assert response.json() == {
        "total_devices": 4,
        "online_devices": 2,
        "offline_devices": 1,
        "unknown_devices": 1,
    }


@pytest.mark.parametrize("method", ["get", "patch", "delete"])
def test_missing_device_returns_not_found(client: TestClient, method: str) -> None:
    device_id = "1c4f0846-38bc-47c2-9fb5-6da4b1728b90"
    request = getattr(client, method)
    response = (
        request(f"/api/devices/{device_id}", json={"hostname": "unknown"})
        if method == "patch"
        else request(f"/api/devices/{device_id}")
    )

    assert response.status_code == 404


def test_health_checks_database(client: TestClient) -> None:
    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}
