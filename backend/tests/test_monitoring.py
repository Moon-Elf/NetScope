import asyncio
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.database import create_database_engine, initialize_database
from app.core.utc import utc_now
from app.main import create_app
from app.models.device import Device, DeviceStatus
from app.models.status_history import StatusHistory
from app.repositories.device_repository import DeviceRepository
from app.schemas.monitoring import MonitoringSettingsUpdate
from app.services.monitoring_service import (
    MonitoringService,
    determine_status,
)


def configuration(
    *,
    enabled: bool = True,
    max_concurrency: int = 4,
    failure_threshold: int = 3,
) -> MonitoringSettingsUpdate:
    return MonitoringSettingsUpdate(
        monitoring_enabled=enabled,
        monitoring_interval_seconds=60,
        monitoring_timeout_seconds=0.1,
        maximum_concurrent_checks=max_concurrency,
        consecutive_failures_before_offline=failure_threshold,
    )


def make_service(
    session_factory: sessionmaker[Session],
    *,
    config: MonitoringSettingsUpdate | None = None,
    icmp_probe=None,
    tcp_probe=None,
    tcp_ports: tuple[int, ...] = (80,),
) -> MonitoringService:
    service = MonitoringService(
        session_factory,
        default_settings=config or configuration(),
        tcp_ports=tcp_ports,
        icmp_probe=icmp_probe or probe_success,
        tcp_probe=tcp_probe or probe_failure,
    )
    service.initialize_settings()
    return service


async def probe_success(ip_address: str, timeout: float) -> bool:
    await asyncio.sleep(0)
    return True


async def probe_failure(ip_address: str, timeout: float) -> bool:
    await asyncio.sleep(0)
    return False


async def tcp_probe_failure(
    ip_address: str, port: int, timeout: float
) -> bool:
    await asyncio.sleep(0)
    return False


def add_device(
    session_factory: sessionmaker[Session],
    ip_address: str,
    status: DeviceStatus = DeviceStatus.UNKNOWN,
) -> Device:
    with session_factory() as session:
        device = Device(ip_address=ip_address, status=status)
        session.add(device)
        session.commit()
        session.refresh(device)
        return device


def get_device(
    session_factory: sessionmaker[Session], device_id
) -> Device:
    with session_factory() as session:
        device = session.get(Device, device_id)
        assert device is not None
        session.expunge(device)
        return device


def test_successful_check_persists_latency_and_online_status(
    session_factory: sessionmaker[Session],
) -> None:
    device = add_device(session_factory, "192.168.101.2")
    service = make_service(session_factory)

    summary = asyncio.run(service.run_cycle())

    updated = get_device(session_factory, device.id)
    with session_factory() as session:
        history = session.scalar(select(StatusHistory))
        assert history is not None
        assert history.status == DeviceStatus.ONLINE
        assert history.status_changed is True
        assert history.detection_method == "icmp"
        assert history.failure_reason is None
        assert history.latency_ms is not None
        assert history.checked_at.utcoffset().total_seconds() == 0
    assert updated.status == DeviceStatus.ONLINE
    assert updated.consecutive_failures == 0
    assert updated.last_seen >= device.last_seen
    assert summary.devices_checked == 1
    assert summary.successful_checks == 1
    assert summary.failed_checks == 0


def test_tcp_fallback_records_its_detection_method(
    session_factory: sessionmaker[Session],
) -> None:
    async def tcp_probe(ip_address: str, port: int, timeout: float) -> bool:
        return port == 80

    device = add_device(session_factory, "192.168.101.3")
    service = make_service(
        session_factory,
        icmp_probe=probe_failure,
        tcp_probe=tcp_probe,
    )

    asyncio.run(service.run_cycle())

    with session_factory() as session:
        history = session.scalar(select(StatusHistory))
        assert history is not None
        assert history.detection_method == "tcp:80"
        assert history.latency_ms is not None
    assert get_device(session_factory, device.id).status == DeviceStatus.ONLINE


def test_failure_threshold_status_transition_and_recovery(
    session_factory: sessionmaker[Session],
) -> None:
    device = add_device(
        session_factory, "192.168.101.4", status=DeviceStatus.ONLINE
    )
    service = make_service(
        session_factory,
        config=configuration(failure_threshold=2),
        icmp_probe=probe_failure,
        tcp_probe=tcp_probe_failure,
    )

    first = asyncio.run(service.run_cycle())
    after_first = get_device(session_factory, device.id)
    assert after_first.status == DeviceStatus.ONLINE
    assert after_first.consecutive_failures == 1
    assert first.failed_checks == 1

    second = asyncio.run(service.run_cycle())
    after_second = get_device(session_factory, device.id)
    assert after_second.status == DeviceStatus.OFFLINE
    assert after_second.consecutive_failures == 2
    assert second.status_transitions == 1

    third = asyncio.run(service.run_cycle())
    assert get_device(session_factory, device.id).status == DeviceStatus.OFFLINE
    assert third.status_transitions == 0

    recovery = make_service(session_factory)
    recovered = asyncio.run(recovery.run_cycle())
    final_device = get_device(session_factory, device.id)
    assert final_device.status == DeviceStatus.ONLINE
    assert final_device.consecutive_failures == 0
    assert recovered.status_transitions == 1

    with session_factory() as session:
        history = list(
            session.scalars(
                select(StatusHistory)
                .where(StatusHistory.device_id == device.id)
                .order_by(StatusHistory.checked_at)
            )
        )
    assert len(history) == 4
    assert [item.status_changed for item in history] == [False, True, False, True]
    assert history[0].failure_reason == "no_response"
    assert history[0].latency_ms is None


def test_unknown_device_stays_unknown_without_positive_evidence() -> None:
    decision = determine_status(
        current_status=DeviceStatus.UNKNOWN,
        consecutive_failures=2,
        successful=False,
        failure_threshold=3,
    )

    assert decision.status == DeviceStatus.UNKNOWN
    assert decision.consecutive_failures == 3
    assert decision.status_changed is False


def test_monitoring_concurrency_is_bounded(
    session_factory: sessionmaker[Session],
) -> None:
    for index in range(6):
        add_device(session_factory, f"192.168.102.{index + 1}")

    active = 0
    peak = 0

    async def bounded_probe(ip_address: str, timeout: float) -> bool:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.02)
        active -= 1
        return True

    service = make_service(
        session_factory,
        config=configuration(max_concurrency=2),
        icmp_probe=bounded_probe,
    )

    summary = asyncio.run(service.run_cycle())

    assert peak == 2
    assert summary.devices_checked == 6
    assert summary.successful_checks == 6


def test_availability_uses_persisted_success_and_failure_observations(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as session:
        device = Device(ip_address="192.168.103.10")
        session.add(device)
        session.flush()
        now = utc_now()
        session.add_all(
            [
                StatusHistory(
                    device_id=device.id,
                    status=DeviceStatus.ONLINE,
                    latency_ms=10,
                    checked_at=now - timedelta(minutes=2),
                    detection_method="icmp",
                ),
                StatusHistory(
                    device_id=device.id,
                    status=DeviceStatus.ONLINE,
                    latency_ms=20,
                    checked_at=now - timedelta(minutes=1),
                    detection_method="tcp:80",
                ),
                StatusHistory(
                    device_id=device.id,
                    status=DeviceStatus.ONLINE,
                    latency_ms=None,
                    checked_at=now,
                    failure_reason="no_response",
                ),
                StatusHistory(
                    device_id=device.id,
                    status=DeviceStatus.ONLINE,
                    latency_ms=100,
                    checked_at=now - timedelta(days=2),
                    detection_method="icmp",
                ),
            ]
        )
        session.commit()

    response = client.get("/api/monitoring/availability?window=24h")

    assert response.status_code == 200
    report = response.json()
    assert report["overall"]["successful_checks"] == 2
    assert report["overall"]["failed_checks"] == 1
    assert report["overall"]["availability_percent"] == 66.67
    assert report["overall"]["average_latency_ms"] == 15
    assert report["overall"]["minimum_latency_ms"] == 10
    assert report["overall"]["maximum_latency_ms"] == 20
    assert report["devices"][0]["ip_address"] == "192.168.103.10"


def test_availability_with_no_history_has_no_percentage(
    client: TestClient,
) -> None:
    response = client.get("/api/monitoring/availability?window=30d")

    assert response.status_code == 200
    assert response.json()["overall"]["availability_percent"] is None
    assert response.json()["overall"]["average_latency_ms"] is None


def test_monitoring_history_pagination_and_device_latency(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as session:
        device = Device(ip_address="192.168.104.3")
        session.add(device)
        session.flush()
        now = utc_now()
        session.add_all(
            [
                StatusHistory(
                    device_id=device.id,
                    status=DeviceStatus.ONLINE,
                    latency_ms=8.5,
                    checked_at=now - timedelta(seconds=2),
                    detection_method="icmp",
                    status_changed=True,
                ),
                StatusHistory(
                    device_id=device.id,
                    status=DeviceStatus.ONLINE,
                    latency_ms=None,
                    checked_at=now - timedelta(seconds=1),
                    failure_reason="no_response",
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
        device_id = device.id

    history = client.get("/api/monitoring/history?page=2&page_size=2")
    device_history = client.get(
        f"/api/monitoring/devices/{device_id}/history?page_size=2"
    )
    latency = client.get(
        f"/api/monitoring/devices/{device_id}/latency?page_size=1"
    )
    transitions = client.get("/api/monitoring/history?transitions_only=true")

    assert history.status_code == 200
    assert history.json()["total"] == 3
    assert len(history.json()["items"]) == 1
    assert device_history.status_code == 200
    assert device_history.json()["total"] == 3
    assert latency.status_code == 200
    assert latency.json()["total"] == 2
    assert latency.json()["items"][0]["latency_ms"] == 9.5
    assert transitions.status_code == 200
    assert transitions.json()["total"] == 1

    start = (now - timedelta(milliseconds=1500)).isoformat()
    end = (now - timedelta(milliseconds=500)).isoformat()
    ranged = client.get(
        "/api/monitoring/history",
        params={"start": start, "end": end},
    )
    invalid_range = client.get(
        "/api/monitoring/history",
        params={"start": end, "end": start},
    )
    assert ranged.status_code == 200
    assert ranged.json()["total"] == 1
    assert invalid_range.status_code == 422


def test_monitoring_settings_get_update_and_validation(
    client: TestClient,
) -> None:
    current = client.get("/api/settings/monitoring")
    assert current.status_code == 200
    assert current.json()["monitoring_enabled"] is False

    updated_values = {
        "monitoring_enabled": False,
        "monitoring_interval_seconds": 45,
        "monitoring_timeout_seconds": 1.25,
        "maximum_concurrent_checks": 6,
        "consecutive_failures_before_offline": 4,
    }
    updated = client.put("/api/settings/monitoring", json=updated_values)
    assert updated.status_code == 200
    assert updated.json()["monitoring_interval_seconds"] == 45
    assert updated.json()["maximum_concurrent_checks"] == 6
    persisted = client.get("/api/settings/monitoring")
    assert persisted.json()["monitoring_timeout_seconds"] == 1.25

    invalid = client.put(
        "/api/settings/monitoring",
        json={**updated_values, "monitoring_interval_seconds": 0},
    )
    assert invalid.status_code == 422


def test_monitoring_worker_starts_and_stops_with_application(
    test_engine,
    session_factory: sessionmaker[Session],
    monitoring_settings: MonitoringSettingsUpdate,
) -> None:
    application = create_app(
        test_engine,
        session_factory,
        monitoring_settings=monitoring_settings,
    )
    worker = None
    with TestClient(application) as client:
        worker = application.state.monitoring_worker
        assert worker.running is True
        assert client.get("/api/monitoring/status").json()["worker_running"] is True
        with pytest.raises(RuntimeError, match="already running"):
            worker.start()

    assert worker is not None
    assert worker.running is False


def test_device_deletion_cascades_status_history(
    session_factory: sessionmaker[Session],
) -> None:
    repository = DeviceRepository()
    with session_factory() as session:
        device = Device(ip_address="192.168.105.4")
        device.status_history.append(
            StatusHistory(
                status=DeviceStatus.ONLINE,
                latency_ms=1.5,
                checked_at=utc_now(),
                detection_method="icmp",
            )
        )
        session.add(device)
        session.commit()
        device_id = device.id
        repository.delete(session, device)
        session.commit()

    with session_factory() as session:
        assert session.scalar(
            select(StatusHistory).where(StatusHistory.device_id == device_id)
        ) is None


def test_legacy_device_database_adds_failure_counter_without_data_loss(
    tmp_path: Path,
) -> None:
    engine = create_database_engine(tmp_path / "legacy.db")
    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE devices (id CHAR(32) PRIMARY KEY, "
                "ip_address VARCHAR(45) NOT NULL, status VARCHAR(16) NOT NULL)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO devices (id, ip_address, status) "
                "VALUES ('00000000000000000000000000000001', "
                "'192.168.106.5', 'online')"
            )
        )

    initialize_database(engine)

    columns = {column["name"] for column in inspect(engine).get_columns("devices")}
    with engine.connect() as connection:
        saved = connection.execute(
            text(
                "SELECT ip_address, status, consecutive_failures "
                "FROM devices WHERE id = '00000000000000000000000000000001'"
            )
        ).one()
    assert "consecutive_failures" in columns
    assert tuple(saved) == ("192.168.106.5", "online", 0)
    engine.dispose()
