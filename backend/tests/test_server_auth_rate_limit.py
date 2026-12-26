"""Tests du rate limit server-to-server Pro adossé à la base (SQLite).

Couvre :
- le blocage au-delà de la limite (429 RATE_LIMITED) ;
- l'expiration de la fenêtre (le compteur redémarre à 1) ;
- la cohérence du compteur entre sessions/workers distincts ;
- l'atomicité de l'incrémentation sous concurrence (threads) ;
- la purge des lignes expirées ;
- l'intégration HTTP de la route /integrations/pro/token.

Exécuter avec pytest depuis backend/ : pytest tests/test_server_auth_rate_limit.py
"""
from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.errors import AppError
from app.db.base import Base
from app.models.pro_integration import ProServerAuthRateLimit
from app.services.rate_limit import (
    cleanup_expired_rate_limits,
    enforce_server_auth_rate_limit,
)

REMOTE = "203.0.113.10"
CLIENT_ID = "batiswift-pro"


def _row(db: Session, remote: str = REMOTE, client_id: str = CLIENT_ID):
    return db.scalar(
        select(ProServerAuthRateLimit).where(
            ProServerAuthRateLimit.remote == remote,
            ProServerAuthRateLimit.client_id == client_id,
        )
    )


def _file_engine(tmp_path):
    """Moteur SQLite fichier : chaque session a sa propre connexion,
    comme deux workers distincts reliés à la même base."""
    url = f"sqlite:///{tmp_path / 'rate_limit_test.db'}"
    engine = create_engine(url, connect_args={"check_same_thread": False, "timeout": 30})
    Base.metadata.create_all(bind=engine)
    return engine


def test_rate_limit_blocks_beyond_limit(db_session):
    limit = 5
    for expected in range(1, limit + 1):
        counter = enforce_server_auth_rate_limit(
            db_session, REMOTE, CLIENT_ID, limit=limit, now=datetime.now(timezone.utc)
        )
        assert counter == expected
    with pytest.raises(AppError) as excinfo:
        enforce_server_auth_rate_limit(
            db_session, REMOTE, CLIENT_ID, limit=limit, now=datetime.now(timezone.utc)
        )
    assert excinfo.value.status_code == 429
    assert excinfo.value.detail["code"] == "RATE_LIMITED"


def test_distinct_clients_have_distinct_counters(db_session):
    enforce_server_auth_rate_limit(db_session, REMOTE, "client-a", limit=10)
    enforce_server_auth_rate_limit(db_session, REMOTE, "client-a", limit=10)
    counter_b = enforce_server_auth_rate_limit(db_session, REMOTE, "client-b", limit=10)
    assert counter_b == 1
    assert _row(db_session, client_id="client-a").counter == 2


def test_window_expiration_restarts_counter(db_session):
    limit = 3
    window = 60
    t0 = datetime(2025, 1, 20, 12, 0, 0, tzinfo=timezone.utc)
    for _ in range(limit):
        enforce_server_auth_rate_limit(db_session, REMOTE, CLIENT_ID, limit=limit, window_seconds=window, now=t0)
    # La limite est atteinte dans la fenêtre :
    with pytest.raises(AppError):
        enforce_server_auth_rate_limit(db_session, REMOTE, CLIENT_ID, limit=limit, window_seconds=window, now=t0)
    # Après expiration de la fenêtre, le compteur redémarre à 1 :
    later = t0 + timedelta(seconds=window + 1)
    counter = enforce_server_auth_rate_limit(db_session, REMOTE, CLIENT_ID, limit=limit, window_seconds=window, now=later)
    assert counter == 1
    row = _row(db_session)
    assert row.counter == 1
    # SQLite retourne des datetimes naïfs ; on normalise en UTC pour comparer.
    window_start = row.window_start.replace(tzinfo=timezone.utc) if row.window_start.tzinfo is None else row.window_start
    expires_at = row.expires_at.replace(tzinfo=timezone.utc) if row.expires_at.tzinfo is None else row.expires_at
    assert window_start == later
    assert expires_at == later + timedelta(seconds=window)


def test_counter_shared_between_sessions(tmp_path):
    """Deux sessions sur des connexions distinctes (deux workers) partagent
    le même compteur : la limite s'applique au total combiné."""
    engine = _file_engine(tmp_path)
    TestingSession = sessionmaker(bind=engine, expire_on_commit=False)
    limit = 10
    now = datetime.now(timezone.utc)
    session_a = TestingSession()
    session_b = TestingSession()
    try:
        for _ in range(6):
            enforce_server_auth_rate_limit(session_a, REMOTE, CLIENT_ID, limit=limit, now=now)
        for expected in range(7, 11):
            counter = enforce_server_auth_rate_limit(session_b, REMOTE, CLIENT_ID, limit=limit, now=now)
            assert counter == expected
        # 11e tentative au total (6 par A + 5 par B) : bloquée.
        with pytest.raises(AppError) as excinfo:
            enforce_server_auth_rate_limit(session_b, REMOTE, CLIENT_ID, limit=limit, now=now)
        assert excinfo.value.status_code == 429
        # Une seule ligne pour le couple (remote, client_id) :
        check = TestingSession()
        rows = check.scalars(select(ProServerAuthRateLimit)).all()
        assert len(rows) == 1
        assert rows[0].counter == 11
        check.close()
    finally:
        session_a.close()
        session_b.close()
        engine.dispose()


def test_concurrent_increments_are_atomic(tmp_path):
    """Des threads concurrents (connexions SQLite distinctes) incrémentent
    le même compteur sans course : le total est exact, sans erreur."""
    engine = _file_engine(tmp_path)
    TestingSession = sessionmaker(bind=engine, expire_on_commit=False)
    threads_count = 8
    increments_per_thread = 25
    errors: list[BaseException] = []

    def worker() -> None:
        session = TestingSession()
        try:
            for _ in range(increments_per_thread):
                enforce_server_auth_rate_limit(
                    session, REMOTE, CLIENT_ID, limit=10_000,
                    now=datetime.now(timezone.utc),
                )
        except BaseException as exc:  # noqa: BLE001 - collecté pour assertion
            errors.append(exc)
        finally:
            session.close()

    threads = [threading.Thread(target=worker) for _ in range(threads_count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    check = TestingSession()
    total = check.scalar(select(func.count()).select_from(ProServerAuthRateLimit))
    counter = check.scalar(select(ProServerAuthRateLimit.counter))
    check.close()
    engine.dispose()
    assert total == 1
    assert counter == threads_count * increments_per_thread


def test_cleanup_expired_removes_only_expired_rows(db_session):
    now = datetime.now(timezone.utc)
    expired = ProServerAuthRateLimit(
        bucket_key="k_expired", remote="198.51.100.1", client_id=CLIENT_ID,
        window_start=now - timedelta(minutes=5), counter=7,
        expires_at=now - timedelta(seconds=1),
    )
    fresh = ProServerAuthRateLimit(
        bucket_key="k_fresh", remote="198.51.100.2", client_id=CLIENT_ID,
        window_start=now, counter=2, expires_at=now + timedelta(minutes=1),
    )
    db_session.add_all([expired, fresh])
    db_session.commit()

    removed = cleanup_expired_rate_limits(db_session, now)
    assert removed == 1
    remaining = db_session.scalars(select(ProServerAuthRateLimit.bucket_key)).all()
    assert remaining == ["k_fresh"]


def test_token_endpoint_enforces_rate_limit(client, monkeypatch):
    """La route HTTP /integrations/pro/token retourne 429 au-delà de la limite,
    même lorsque l'authentification échouerait ensuite (secret invalide)."""
    monkeypatch.setattr(get_settings(), "pro_server_auth_rate_limit", 3)
    payload = {
        "grant_type": "authorization_code",
        "code": "code-de-test",
        "client_id": "batiswift-pro",
        "client_secret": "secret-invalide",
    }
    for _ in range(3):
        response = client.post("/api/v1/integrations/pro/token", json=payload)
        assert response.status_code != 429, response.text
    response = client.post("/api/v1/integrations/pro/token", json=payload)
    assert response.status_code == 429
    # app.main enveloppe les AppError dans {"error": {...}}.
    assert response.json()["error"]["code"] == "RATE_LIMITED"


def test_rate_limit_database_failure_is_explicit_and_rolls_back():
    class BrokenSession:
        rolled_back = False

        def execute(self, *args, **kwargs):
            raise SQLAlchemyError("indisponible")

        def rollback(self):
            self.rolled_back = True

    session = BrokenSession()
    with pytest.raises(AppError) as excinfo:
        enforce_server_auth_rate_limit(session, REMOTE, CLIENT_ID)
    assert excinfo.value.status_code == 503
    assert excinfo.value.detail["code"] == "RATE_LIMIT_UNAVAILABLE"
    assert session.rolled_back is True
