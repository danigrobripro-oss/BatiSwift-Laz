"""Tests ciblés des permissions des jetons Pro délégués.

Les fixtures ``client`` et ``db_session`` de conftest.py isolent chaque test
dans une base SQLite en mémoire. Les jetons sont créés directement en base :
seul leur hash est persisté, les valeurs brutes restent des données de test.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.errors import AppError
from app.models.collaboration import Document
from app.models.commercial import Invoice, Quote
from app.models.crm import Contact
from app.models.finance import Expense, Purchase
from app.models.planning import Task, TimeEntry
from app.models.pro_integration import ProDelegatedToken
from app.models.project import Project
from app.models.tenant import Membership


def _register_company(client, email: str) -> dict:
    response = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Owner Security Test",
            "email": email,
            "password": "StrongPassword!2026",
            "company_name": "Security Test SARL",
            "trade": "BTP",
            "language": "fr",
            "currency": "EUR",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _owner_headers(auth: dict) -> dict:
    return {"Authorization": f"Bearer {auth['access_token']}"}


def _delegated_headers(raw_token: str) -> dict:
    return {"Authorization": f"Bearer {raw_token}"}


def _create_delegated_token(
    db, auth: dict, scopes: list[str], raw_token: str, pro_client_id: str = "batiswift-pro"
) -> str:
    token = ProDelegatedToken(
        company_id=auth["active_membership"]["company_id"],
        user_id=auth["user"]["id"],
        pro_client_id=pro_client_id,
        token_hash=hashlib.sha256(raw_token.encode("utf-8")).hexdigest(),
        scopes=json.dumps(scopes),
        revoked=False,
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
    )
    db.add(token)
    db.commit()
    return raw_token


def _create_company_data(db, auth: dict) -> dict[str, str]:
    company_id = auth["active_membership"]["company_id"]
    user_id = auth["user"]["id"]
    contact = Contact(company_id=company_id, name="Contact Pro Secret", contact_type="client")
    project = Project(company_id=company_id, name="Chantier Pro Secret", status="En cours")
    db.add_all([contact, project])
    db.flush()
    quote = Quote(
        company_id=company_id,
        client_id=contact.id,
        reference="PRO-Q-001",
        object="Devis Pro Secret",
        status="Brouillon",
        lines=[],
    )
    invoice = Invoice(
        company_id=company_id,
        quote_id=quote.id,
        client_id=contact.id,
        reference="PRO-F-001",
        object="Facture Pro Secret",
        status="Envoyée",
        lines=[],
        payments=[],
    )
    expense = Expense(
        company_id=company_id,
        project_id=project.id,
        label="Dépense Pro Secret",
        amount=Decimal("125.00"),
        expense_date=datetime.now(timezone.utc).date(),
        category="materials",
    )
    purchase = Purchase(
        company_id=company_id,
        project_id=project.id,
        reference="PRO-P-001",
        description="Achat Pro Secret",
        amount=Decimal("125.00"),
        status="Commandé",
    )
    task = Task(company_id=company_id, project_id=project.id, title="Tâche Pro Secret")
    time_entry = TimeEntry(
        company_id=company_id,
        project_id=project.id,
        user_id=user_id,
        work_date=datetime.now(timezone.utc).date(),
        hours=Decimal("8.00"),
        hourly_rate=Decimal("50.00"),
    )
    document = Document(company_id=company_id, name="Document Pro Secret", doc_type="PDF")
    db.add_all([quote, invoice, expense, purchase, task, time_entry, document])
    db.commit()
    return {
        "contact_id": contact.id,
        "project_id": project.id,
        "quote_id": quote.id,
        "invoice_id": invoice.id,
    }


def test_dashboard_search_and_sync_pull_respect_delegated_scopes(client, db_session):
    auth = _register_company(client, "pro-filtering@example.com")
    _create_company_data(db_session, auth)
    token = _create_delegated_token(
        db_session,
        auth,
        ["dashboard:read", "contacts:read"],
        "test-delegated-filtering",
    )
    headers = _delegated_headers(token)

    dashboard = client.get("/api/v1/dashboard/summary", headers=headers)
    assert dashboard.status_code == 200, dashboard.text
    summary = dashboard.json()
    assert summary["contacts_total"] == 1
    assert summary["projects_total"] == 0
    assert summary["quotes_open_count"] is None
    assert summary["invoiced_total"] is None
    assert summary["expenses_total"] is None
    assert summary["hours_total"] == "0.00"
    assert summary["open_tasks_count"] == 0

    search = client.get("/api/v1/search", headers=headers, params={"q": "Pro Secret"})
    assert search.status_code == 200, search.text
    results = search.json()
    assert len(results["contacts"]) == 1
    assert results["projects"] == []
    assert results["quotes"] == []
    assert results["invoices"] == []
    assert results["tasks"] == []
    assert results["documents"] == []

    pull = client.get("/api/v1/sync/pull", headers=headers)
    assert pull.status_code == 200, pull.text
    changes = pull.json()["changes"]
    assert len(changes["contacts"]) == 1
    assert changes["projects"] == []
    assert changes["tasks"] == []
    assert changes["purchases"] == []
    assert changes["expenses"] == []


def test_sync_push_checks_entity_scopes(client, db_session):
    auth = _register_company(client, "pro-sync-push@example.com")
    data = _create_company_data(db_session, auth)
    token = _create_delegated_token(
        db_session,
        auth,
        ["projects:write"],
        "test-delegated-sync-push",
    )
    headers = _delegated_headers(token)

    response = client.post(
        "/api/v1/sync/push",
        headers=headers,
        json={
            "operations": [
                {
                    "client_op_id": "pro-sync-allowed",
                    "entity_type": "project",
                    "entity_id": data["project_id"],
                    "action": "update",
                    "base_version": 1,
                    "payload": {"status": "Terminé"},
                },
                {
                    "client_op_id": "pro-sync-denied",
                    "entity_type": "contact",
                    "entity_id": data["contact_id"],
                    "action": "update",
                    "payload": {"name": "Ne doit pas être modifié"},
                },
            ]
        },
    )
    assert response.status_code == 200, response.text
    results = response.json()["results"]
    assert [result["status"] for result in results] == ["accepted", "rejected"]
    assert db_session.get(Contact, data["contact_id"]).name == "Contact Pro Secret"


def test_authorize_pro_rejects_already_delegated_token(client, db_session):
    auth = _register_company(client, "pro-double-delegation@example.com")
    token = _create_delegated_token(
        db_session,
        auth,
        ["dashboard:read"],
        "test-delegated-double-authorization",
    )

    response = client.post(
        "/api/v1/integrations/pro/authorize",
        headers=_delegated_headers(token),
        json={"pro_client_id": "batiswift-pro", "scopes": ["contacts:read"]},
    )
    assert response.status_code == 403, response.text
    assert response.json()["error"]["code"] == "FORBIDDEN"


def test_role_change_restricts_delegated_token_immediately(client, db_session):
    auth = _register_company(client, "pro-role-change@example.com")
    data = _create_company_data(db_session, auth)
    token = _create_delegated_token(
        db_session,
        auth,
        ["projects:write", "projects:read"],
        "test-delegated-role-change",
    )
    headers = _delegated_headers(token)
    company_id = auth["active_membership"]["company_id"]
    user_id = auth["user"]["id"]

    allowed = client.patch(
        f"/api/v1/projects/{data['project_id']}",
        headers=headers,
        json={"status": "En cours"},
    )
    assert allowed.status_code == 200, allowed.text

    membership = db_session.scalar(
        select(Membership).where(
            Membership.company_id == company_id,
            Membership.user_id == user_id,
        )
    )
    membership.role = "member"
    db_session.commit()

    forbidden = client.patch(
        f"/api/v1/projects/{data['project_id']}",
        headers=headers,
        json={"status": "Terminé"},
    )
    assert forbidden.status_code == 403, forbidden.text

    dashboard = client.get("/api/v1/dashboard/summary", headers=headers)
    assert dashboard.status_code == 403, dashboard.text


@pytest.mark.parametrize(
    "scope, expected_module, result_key",
    [
        ("projects:read", "projects", "projects"),
        ("quotes:read", "quotes", "quotes"),
        ("invoices:read", "invoices", "invoices"),
        ("tasks:read", "planning", "tasks"),
        ("documents:read", "documents", "documents"),
    ],
)
def test_read_scopes_expose_only_their_module(client, db_session, scope, expected_module, result_key):
    auth = _register_company(client, f"pro-scope-{expected_module}@example.com")
    _create_company_data(db_session, auth)
    token = _create_delegated_token(db_session, auth, [scope], f"test-scope-{expected_module}")

    response = client.get("/api/v1/search", headers=_delegated_headers(token), params={"q": "Pro Secret"})
    assert response.status_code == 200, response.text
    results = response.json()
    for module, items in results.items():
        if module == result_key:
            assert len(items) == 1, (module, items)
        else:
            assert items == [], (module, items)


@pytest.fixture()
def pro_server_settings(monkeypatch):
    """Configure Pro pour les appels server-to-server sans toucher à l'environnement."""
    from types import SimpleNamespace

    from app.api.v1 import pro_integration

    settings = SimpleNamespace(
        pro_client_id="batiswift-pro",
        pro_allowed_client_ids="",
        pro_client_secret="test-server-secret",
    )
    monkeypatch.setattr(pro_integration, "get_settings", lambda: settings)
    return settings


def _server_revoke(client, settings, token_hash: str, client_id: str = "batiswift-pro"):
    return client.post(
        "/api/v1/integrations/pro/server/revoke",
        json={
            "client_id": client_id,
            "client_secret": settings.pro_client_secret,
            "token_hash": token_hash,
        },
    )


def test_server_revoke_rejects_invalid_secret(client, db_session, pro_server_settings):
    auth = _register_company(client, "pro-server-invalid-secret@example.com")
    raw_token = _create_delegated_token(
        db_session,
        auth,
        ["contacts:read"],
        "test-server-invalid-secret",
    )
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

    response = client.post(
        "/api/v1/integrations/pro/server/revoke",
        json={
            "client_id": "batiswift-pro",
            "client_secret": "wrong-test-secret",
            "token_hash": token_hash,
        },
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_CLIENT"
    db_session.expire_all()
    token = db_session.scalar(
        select(ProDelegatedToken).where(ProDelegatedToken.token_hash == token_hash)
    )
    assert token.revoked is False


def test_server_revoke_unknown_hash_is_idempotent(client, pro_server_settings):
    response = _server_revoke(client, pro_server_settings, "0" * 64)
    assert response.status_code == 200
    assert response.json() == {"revoked": 0}


def test_server_revoke_revokes_token_and_is_idempotent(client, db_session, pro_server_settings):
    auth = _register_company(client, "pro-server-revoke@example.com")
    raw_token = _create_delegated_token(
        db_session,
        auth,
        ["contacts:read"],
        "test-server-revoke",
    )
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    headers = _delegated_headers(raw_token)

    before = client.get("/api/v1/contacts", headers=headers)
    assert before.status_code == 200

    first = _server_revoke(client, pro_server_settings, token_hash)
    assert first.status_code == 200
    assert first.json() == {"revoked": 1}

    second = _server_revoke(client, pro_server_settings, token_hash)
    assert second.status_code == 200
    assert second.json() == {"revoked": 0}

    after = client.get("/api/v1/contacts", headers=headers)
    assert after.status_code == 401


def test_server_revoke_enforces_client_allowlist(client, db_session, pro_server_settings):
    auth = _register_company(client, "pro-server-allowlist@example.com")
    raw_token = _create_delegated_token(
        db_session,
        auth,
        ["contacts:read"],
        "test-server-allowlist",
    )
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    pro_server_settings.pro_allowed_client_ids = "another-client"

    response = _server_revoke(client, pro_server_settings, token_hash)
    assert response.status_code == 401
    db_session.expire_all()
    token = db_session.scalar(
        select(ProDelegatedToken).where(ProDelegatedToken.token_hash == token_hash)
    )
    assert token.revoked is False


def test_server_revoke_does_not_revoke_another_clients_token(client, db_session, pro_server_settings):
    auth = _register_company(client, "pro-server-client-isolation@example.com")
    raw_token = _create_delegated_token(
        db_session,
        auth,
        ["contacts:read"],
        "test-server-client-isolation",
        pro_client_id="another-client",
    )
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    pro_server_settings.pro_allowed_client_ids = "batiswift-pro,another-client"

    response = _server_revoke(client, pro_server_settings, token_hash, client_id="batiswift-pro")
    assert response.status_code == 200
    assert response.json() == {"revoked": 0}
    db_session.expire_all()
    token = db_session.scalar(
        select(ProDelegatedToken).where(ProDelegatedToken.token_hash == token_hash)
    )
    assert token.revoked is False


def test_user_revoke_rejects_delegated_token(client, db_session):
    auth = _register_company(client, "pro-user-revoke-delegated@example.com")
    raw_token = _create_delegated_token(
        db_session,
        auth,
        ["dashboard:read"],
        "test-user-revoke-delegated",
    )

    response = client.post(
        "/api/v1/integrations/pro/revoke",
        headers=_delegated_headers(raw_token),
        json={"revoke_all": True},
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "FORBIDDEN"


def test_authorize_and_token_enforce_client_allowlist(client, pro_server_settings):
    auth = _register_company(client, "pro-allowlist-flow@example.com")
    pro_server_settings.pro_allowed_client_ids = "another-client"

    authorize = client.post(
        "/api/v1/integrations/pro/authorize",
        headers=_owner_headers(auth),
        json={"pro_client_id": "batiswift-pro", "scopes": ["dashboard:read"]},
    )
    assert authorize.status_code == 401
    assert authorize.json()["error"]["code"] == "INVALID_CLIENT"

    token = client.post(
        "/api/v1/integrations/pro/token",
        json={
            "grant_type": "authorization_code",
            "code": "unused-code",
            "client_id": "batiswift-pro",
            "client_secret": pro_server_settings.pro_client_secret,
        },
    )
    assert token.status_code == 401
    assert token.json()["error"]["code"] == "INVALID_CLIENT"


def test_server_auth_rate_limit_is_bounded(db_session, monkeypatch):
    from types import SimpleNamespace

    from app.api.v1 import pro_integration
    from app.core.config import get_settings

    # Le rate limit est adossé à la base (table pro_server_auth_rate_limits),
    # partagé entre workers : on borne la limite via les settings.
    monkeypatch.setattr(get_settings(), "pro_server_auth_rate_limit", 2)
    request = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))
    pro_integration._enforce_server_auth_rate_limit(db_session, request, "batiswift-pro")
    pro_integration._enforce_server_auth_rate_limit(db_session, request, "batiswift-pro")
    with pytest.raises(AppError) as exc:
        pro_integration._enforce_server_auth_rate_limit(db_session, request, "batiswift-pro")
    assert exc.value.status_code == 429
    assert exc.value.detail["code"] == "RATE_LIMITED"
