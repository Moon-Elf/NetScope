from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.scan_session import ScanSession, ScanStatus


class ScanRepository:
    def create(self, session: Session, scan: ScanSession) -> ScanSession:
        session.add(scan)
        session.flush()
        session.refresh(scan)
        return scan

    def get_by_id(self, session: Session, scan_id: UUID) -> ScanSession | None:
        return session.get(ScanSession, scan_id)

    def get_active(self, session: Session) -> ScanSession | None:
        statement = (
            select(ScanSession)
            .where(ScanSession.active_key == "active")
            .order_by(ScanSession.created_at.desc())
            .limit(1)
        )
        return session.scalar(statement)

    def get_all(
        self, session: Session, *, offset: int, limit: int
    ) -> tuple[list[ScanSession], int]:
        statement = (
            select(ScanSession)
            .order_by(ScanSession.created_at.desc(), ScanSession.id.desc())
            .offset(offset)
            .limit(limit)
        )
        total = session.scalar(select(func.count()).select_from(ScanSession)) or 0
        return list(session.scalars(statement)), int(total)

    def get_unfinished(self, session: Session) -> list[ScanSession]:
        statement = select(ScanSession).where(
            ScanSession.status.in_((ScanStatus.PENDING, ScanStatus.RUNNING))
        )
        return list(session.scalars(statement))
