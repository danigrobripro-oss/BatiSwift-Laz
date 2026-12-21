"""Fixtures Pytest pour l'API FastAPI BâtiSwift Laz.

À exécuter dans un environnement équipé de Python 3.11+, des dépendances de
`backend/requirements.txt` et idéalement d'une base PostgreSQL de test
(`TEST_DATABASE_URL`). Par défaut, utilise SQLite en mémoire si `TEST_DATABASE_URL`
n'est pas défini.
"""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

os.environ["DATABASE_URL"] = "sqlite+pysqlite:///:memory:"
os.environ["APP_ENV"] = "test"

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.db.base import Base  # noqa: E402
from app.db.session import get_db  # noqa: E402
from app.main import app  # noqa: E402
from app import models  # noqa: F401, E402


@pytest.fixture()
def db_session(monkeypatch):
    test_url = os.environ.get("TEST_DATABASE_URL", "sqlite+pysqlite:///:memory:")
    kwargs = {}
    if test_url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
        kwargs["poolclass"] = StaticPool

    engine = create_engine(test_url, **kwargs)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    # Le middleware d'idempotence utilise SessionLocal ; le faire pointer vers la
    # même base isolée que les routes évite de toucher à la base globale de test.
    from app import main as main_module  # noqa: E402

    monkeypatch.setattr(main_module, "SessionLocal", TestingSession)
    Base.metadata.create_all(bind=engine)
    session = TestingSession()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


@pytest.fixture()
def client(db_session):
    def _override_get_db():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()
