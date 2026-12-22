from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.database import Base, create_database_engine
from app.main import create_app


@pytest.fixture
def test_engine(tmp_path: Path) -> Generator[Engine, None, None]:
    engine = create_database_engine(tmp_path / "test-netscope.db")
    Base.metadata.create_all(bind=engine)
    yield engine
    engine.dispose()


@pytest.fixture
def session_factory(test_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=test_engine, autoflush=False, expire_on_commit=False)


@pytest.fixture
def client(
    test_engine: Engine, session_factory: sessionmaker[Session]
) -> Generator[TestClient, None, None]:
    application = create_app(test_engine, session_factory)
    with TestClient(application) as test_client:
        yield test_client
