import sqlite3
from collections.abc import Generator
from pathlib import Path

from sqlalchemy import Engine, create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings


class Base(DeclarativeBase):
    pass


def create_database_engine(database_path: Path | str) -> Engine:
    if str(database_path) == ":memory:":
        database_engine = create_engine(
            "sqlite+pysqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
    else:
        path = Path(database_path).expanduser().resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        database_engine = create_engine(
            f"sqlite+pysqlite:///{path.as_posix()}",
            connect_args={"check_same_thread": False},
            pool_pre_ping=True,
        )

    @event.listens_for(database_engine, "connect")
    def enable_sqlite_foreign_keys(
        connection: sqlite3.Connection, _record: object
    ) -> None:
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    return database_engine


engine = create_database_engine(settings.resolved_database_path())
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    with SessionLocal() as session:
        yield session


def initialize_database(bind: Engine = engine) -> None:
    from app.models import device  # noqa: F401

    Base.metadata.create_all(bind=bind)
    device_columns = {
        column["name"] for column in inspect(bind).get_columns("devices")
    }
    if "consecutive_failures" not in device_columns:
        with bind.begin() as connection:
            connection.execute(
                text(
                    "ALTER TABLE devices ADD COLUMN consecutive_failures "
                    "INTEGER NOT NULL DEFAULT 0"
                )
            )
