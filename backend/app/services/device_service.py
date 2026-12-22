from datetime import datetime
from math import ceil
from typing import Any
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.utc import utc_now
from app.models.device import Device, DeviceStatus, DeviceType
from app.repositories.device_repository import DeviceRepository, device_repository
from app.schemas.device import DeviceCreate, DeviceUpdate


class DeviceNotFoundError(Exception):
    def __init__(self, device_id: UUID) -> None:
        self.device_id = device_id
        super().__init__(f"Device {device_id} was not found")


class DuplicateDeviceError(Exception):
    def __init__(self, ip_address: str) -> None:
        self.ip_address = ip_address
        super().__init__(f"A device with IP address {ip_address} already exists")


class DeviceService:
    def __init__(self, repository: DeviceRepository = device_repository) -> None:
        self.repository = repository

    def register_device(self, session: Session, payload: DeviceCreate) -> Device:
        ip_address = str(payload.ip_address)
        if self.repository.get_by_ip(session, ip_address) is not None:
            raise DuplicateDeviceError(ip_address)

        now = utc_now()
        device = Device(
            ip_address=ip_address,
            mac_address=payload.mac_address,
            hostname=payload.hostname,
            vendor=payload.vendor,
            device_type=payload.device_type.value,
            status=payload.status,
            first_seen=now,
            last_seen=now,
            created_at=now,
            updated_at=now,
        )
        try:
            self.repository.create(session, device)
            session.commit()
        except IntegrityError as error:
            session.rollback()
            if self.repository.get_by_ip(session, ip_address) is not None:
                raise DuplicateDeviceError(ip_address) from error
            raise
        return device

    def record_discovery(
        self,
        session: Session,
        *,
        ip_address: str,
        mac_address: str | None,
        hostname: str | None,
        discovered_at: datetime,
    ) -> Device:
        existing = self.repository.get_by_ip(session, ip_address)
        if existing is not None:
            return self._update_discovered_device(
                session, existing, mac_address, hostname, discovered_at
            )

        device = Device(
            ip_address=ip_address,
            mac_address=mac_address,
            hostname=hostname,
            device_type=DeviceType.UNKNOWN.value,
            status=DeviceStatus.ONLINE,
            first_seen=discovered_at,
            last_seen=discovered_at,
            created_at=discovered_at,
            updated_at=discovered_at,
        )
        try:
            self.repository.create(session, device)
            session.commit()
            return device
        except IntegrityError:
            session.rollback()
            existing = self.repository.get_by_ip(session, ip_address)
            if existing is None:
                raise
            return self._update_discovered_device(
                session, existing, mac_address, hostname, discovered_at
            )

    def _update_discovered_device(
        self,
        session: Session,
        device: Device,
        mac_address: str | None,
        hostname: str | None,
        discovered_at: datetime,
    ) -> Device:
        values: dict[str, Any] = {
            "status": DeviceStatus.ONLINE,
            "last_seen": discovered_at,
        }
        if device.mac_address is None and mac_address is not None:
            values["mac_address"] = mac_address
        if device.hostname is None and hostname is not None:
            values["hostname"] = hostname
        self.repository.update(session, device, values)
        session.commit()
        return device

    def get_device(self, session: Session, device_id: UUID) -> Device:
        device = self.repository.get_by_id(session, device_id)
        if device is None:
            raise DeviceNotFoundError(device_id)
        return device

    def list_devices(
        self,
        session: Session,
        *,
        page: int,
        page_size: int,
        status: DeviceStatus | None,
        search: str | None,
        sort_by: str,
        sort_order: str,
    ) -> tuple[list[Device], int, int]:
        devices, total = self.repository.get_all(
            session,
            offset=(page - 1) * page_size,
            limit=page_size,
            status=status,
            search=search.strip() if search else None,
            sort_by=sort_by,
            sort_order=sort_order,
        )
        return devices, total, ceil(total / page_size) if total else 0

    def update_device(
        self, session: Session, device_id: UUID, payload: DeviceUpdate
    ) -> Device:
        device = self.get_device(session, device_id)
        values: dict[str, Any] = payload.model_dump(exclude_unset=True)
        if "ip_address" in values:
            values["ip_address"] = str(values["ip_address"])
            existing = self.repository.get_by_ip(session, values["ip_address"])
            if existing is not None and existing.id != device.id:
                raise DuplicateDeviceError(values["ip_address"])
        if "device_type" in values and isinstance(values["device_type"], DeviceType):
            values["device_type"] = values["device_type"].value

        try:
            self.repository.update(session, device, values)
            session.commit()
        except IntegrityError as error:
            session.rollback()
            if "ip_address" in values and self.repository.get_by_ip(
                session, values["ip_address"]
            ):
                raise DuplicateDeviceError(values["ip_address"]) from error
            raise
        return device

    def delete_device(self, session: Session, device_id: UUID) -> None:
        device = self.get_device(session, device_id)
        self.repository.delete(session, device)
        session.commit()

    def get_dashboard_counts(self, session: Session) -> dict[DeviceStatus, int]:
        return self.repository.count_by_status(session)


device_service = DeviceService()
