"""Targeted tests for Laz fixes A (refresh rotation), D (storage safety), E (DB SSO temp store)."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import select

from app.api.v1.sso import _get_temp_entry, _store_temp_entry
from app.core.config import get_settings
from app.models.pro_integration import ProAuthorization, ProDelegatedToken
from app.models.tenant import Membership, SsoTempEntry
from app.services.storage import check_storage_writable, save_uploaded_file


def _register(client, email: str) -> dict:
    r = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Laz Fix Tester",
            "email": email,
            "password": "StrongPassword!2026",
            "company_name": "Fix SARL",
            "trade": "BTP",
            "language": "fr",
            "currency": "EUR",
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def _configure_pro_server(monkeypatch):
    monkeypatch.setenv("PRO_CLIENT_SECRET", "test-pro-secret")
    monkeypatch.setenv("PRO_ALLOWED_CLIENT_IDS", "batiswift-pro")
    get_settings.cache_clear()


def test_authorization_code_issues_refresh_and_rotates_strictly(client, db_session, monkeypatch):
    _configure_pro_server(monkeypatch)
    auth = _register(client, "rot1@example.com")
    headers = {"Authorization": f"Bearer {auth['access_token']}"}
    company_id = auth["active_membership"]["company_id"]

    ar = client.post(
        "/api/v1/integrations/pro/authorize",
        json={"pro_client_id": "batiswift-pro", "scopes": ["quotes:read", "contacts:read"]},
        headers=headers,
    )
    assert ar.status_code == 201, ar.text
    tr = client.post(
        "/api/v1/integrations/pro/token",
        json={
            "grant_type": "authorization_code",
            "code": ar.json()["authorization_code"],
            "client_id": "batiswift-pro",
            "client_secret": "test-pro-secret",
        },
    )
    assert tr.status_code == 200, tr.text
    tok1 = tr.json()
    assert tok1.get("refresh_token")
    assert tok1.get("refresh_expires_in", 0) > 0

    auth_row = db_session.execute(
        select(ProAuthorization).where(ProAuthorization.company_id == company_id)
    ).scalar_one()
    auth_row.scopes = json.dumps(["quotes:read"])
    db_session.commit()

    rr = client.post(
        "/api/v1/integrations/pro/token",
        json={
            "grant_type": "refresh_token",
            "refresh_token": tok1["refresh_token"],
            "client_id": "batiswift-pro",
            "client_secret": "test-pro-secret",
        },
    )
    assert rr.status_code == 200, rr.text
    tok2 = rr.json()
    assert tok2["access_token"] != tok1["access_token"]
    assert tok2["refresh_token"] != tok1["refresh_token"]
    assert tok2["scopes"] == ["quotes:read"]

    replay = client.post(
        "/api/v1/integrations/pro/token",
        json={
            "grant_type": "refresh_token",
            "refresh_token": tok1["refresh_token"],
            "client_id": "batiswift-pro",
            "client_secret": "test-pro-secret",
        },
    )
    assert replay.status_code == 401

    old_use = client.get(
        "/api/v1/quotes",
        headers={"Authorization": f"Bearer {tok1['access_token']}"},
    )
    assert old_use.status_code == 401
    get_settings.cache_clear()


def test_refresh_rejected_when_auth_or_membership_revoked(client, db_session, monkeypatch):
    _configure_pro_server(monkeypatch)
    auth = _register(client, "rot2@example.com")
    headers = {"Authorization": f"Bearer {auth['access_token']}"}
    company_id = auth["active_membership"]["company_id"]

    ar = client.post(
        "/api/v1/integrations/pro/authorize",
        json={"pro_client_id": "batiswift-pro", "scopes": ["quotes:read"]},
        headers=headers,
    )
    assert ar.status_code == 201, ar.text
    tr = client.post(
        "/api/v1/integrations/pro/token",
        json={
            "grant_type": "authorization_code",
            "code": ar.json()["authorization_code"],
            "client_id": "batiswift-pro",
            "client_secret": "test-pro-secret",
        },
    )
    assert tr.status_code == 200, tr.text
    refresh = tr.json()["refresh_token"]

    membership = db_session.execute(
        select(Membership).where(Membership.company_id == company_id)
    ).scalar_one()
    membership.is_active = False
    db_session.commit()

    rr = client.post(
        "/api/v1/integrations/pro/token",
        json={
            "grant_type": "refresh_token",
            "refresh_token": refresh,
            "client_id": "batiswift-pro",
            "client_secret": "test-pro-secret",
        },
    )
    assert rr.status_code == 403
    get_settings.cache_clear()


def test_refresh_rejected_when_expired(client, db_session, monkeypatch):
    _configure_pro_server(monkeypatch)
    auth = _register(client, "rot3@example.com")
    headers = {"Authorization": f"Bearer {auth['access_token']}"}

    ar = client.post(
        "/api/v1/integrations/pro/authorize",
        json={"pro_client_id": "batiswift-pro", "scopes": ["quotes:read"]},
        headers=headers,
    )
    tr = client.post(
        "/api/v1/integrations/pro/token",
        json={
            "grant_type": "authorization_code",
            "code": ar.json()["authorization_code"],
            "client_id": "batiswift-pro",
            "client_secret": "test-pro-secret",
        },
    )
    refresh = tr.json()["refresh_token"]
    rhash = hashlib.sha256(refresh.encode("utf-8")).hexdigest()
    row = db_session.execute(
        select(ProDelegatedToken).where(ProDelegatedToken.refresh_token_hash == rhash)
    ).scalar_one()
    row.refresh_expires_at = datetime.now(timezone.utc) - timedelta(seconds=10)
    db_session.commit()

    rr = client.post(
        "/api/v1/integrations/pro/token",
        json={
            "grant_type": "refresh_token",
            "refresh_token": refresh,
            "client_id": "batiswift-pro",
            "client_secret": "test-pro-secret",
        },
    )
    assert rr.status_code == 401
    get_settings.cache_clear()


def test_save_uploaded_file_atomic_and_health_storage(client, tmp_path, monkeypatch):
    monkeypatch.setenv("DOCUMENT_STORAGE_PATH", str(tmp_path))
    get_settings.cache_clear()
    try:
        rel, safe_name = save_uploaded_file("cmp_1", "plan.pdf", b"%PDF-1.4\nhello")
        full = Path(tmp_path) / rel
        assert full.exists()
        assert full.read_bytes() == b"%PDF-1.4\nhello"
        assert safe_name == "plan.pdf"
        assert check_storage_writable() is True

        resp = client.get("/health/storage")
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok", "writable": True}

        with patch("app.services.storage.check_storage_writable", return_value=False):
            fail_resp = client.get("/health/storage")
        assert fail_resp.status_code == 503
        assert fail_resp.json() == {"status": "error", "writable": False}
    finally:
        get_settings.cache_clear()


def test_sso_temp_entries_hashed_single_use_and_expiring(db_session):
    raw_state = "super-secret-state-token"
    _store_temp_entry(db_session, "tx", raw_state, {"nonce": "n1", "verifier": "v1"}, ttl_seconds=60.0)

    entries = db_session.execute(select(SsoTempEntry)).scalars().all()
    assert len(entries) == 1
    assert entries[0].key_hash != raw_state
    assert entries[0].key_hash == hashlib.sha256(f"tx:{raw_state}".encode("utf-8")).hexdigest()

    first = _get_temp_entry(db_session, "tx", raw_state, pop=True)
    assert first == {"nonce": "n1", "verifier": "v1"}
    assert _get_temp_entry(db_session, "tx", raw_state, pop=True) is None

    _store_temp_entry(db_session, "link", "old-pending", {"sub": "s1"}, ttl_seconds=-5.0)
    assert _get_temp_entry(db_session, "link", "old-pending", pop=True) is None
