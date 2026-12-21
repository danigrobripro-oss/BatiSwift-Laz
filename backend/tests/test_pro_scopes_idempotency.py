"""Tests des scopes Pro (finance:write, contacts:write, défaut minimal, 400) et de
l'idempotence Idempotency-Key avec jetons délégués Pro opaques.

Exécution : cd backend && python -m pytest tests/test_pro_scopes_idempotency.py -v
"""
from __future__ import annotations

import pytest


PRO_SECRET = "test-pro-secret-key"


@pytest.fixture()
def pro_client_secret(monkeypatch):
    """Configure le secret client Pro sur l'instance de settings en cache.

    Le endpoint /integrations/pro/token refuse l'échange (503) sans
    PRO_CLIENT_SECRET ; on injecte une valeur de test sans toucher à l'env global.
    """
    from app.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "pro_client_secret", PRO_SECRET)
    return PRO_SECRET


def _register_company(client, email: str, company_name: str) -> dict:
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Dirigeant Pro Test",
            "email": email,
            "password": "StrongPassword!2026",
            "company_name": company_name,
            "trade": "BTP",
            "language": "fr",
            "currency": "EUR",
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _owner_headers(auth: dict) -> dict:
    return {"Authorization": f"Bearer {auth['access_token']}"}


def _authorize(client, headers: dict, scopes: list) -> dict:
    resp = client.post(
        "/api/v1/integrations/pro/authorize",
        headers=headers,
        json={"pro_client_id": "batiswift-pro", "scopes": scopes},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _delegated_token(client, headers: dict, scopes: list, secret: str) -> str:
    code = _authorize(client, headers, scopes)["authorization_code"]
    resp = client.post(
        "/api/v1/integrations/pro/token",
        json={
            "grant_type": "authorization_code",
            "code": code,
            "client_id": "batiswift-pro",
            "client_secret": secret,
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


def test_finance_write_scope_allows_expense_creation(client, pro_client_secret):
    auth = _register_company(client, "pro-finance@gmail.com", "Pro Finance SARL")
    owner = _owner_headers(auth)
    delegated = _delegated_token(client, owner, ["finance:write"], pro_client_secret)

    resp = client.post(
        "/api/v1/expenses",
        headers={"Authorization": f"Bearer {delegated}"},
        json={"label": "Achat matériaux Pro", "amount": "200.00", "expense_date": "2026-12-20", "category": "materials"},
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["label"] == "Achat matériaux Pro"


def test_insufficient_scope_returns_403(client, pro_client_secret):
    auth = _register_company(client, "pro-readonly@gmail.com", "Pro Lecture SARL")
    owner = _owner_headers(auth)
    # finance:read seul ne permet pas la création de dépense (finance:create requis)
    delegated = _delegated_token(client, owner, ["finance:read"], pro_client_secret)

    resp = client.post(
        "/api/v1/expenses",
        headers={"Authorization": f"Bearer {delegated}"},
        json={"label": "Dépense interdite", "amount": "10.00", "expense_date": "2026-12-20"},
    )
    assert resp.status_code == 403, resp.text


def test_contacts_write_scope_allows_contact_creation(client, pro_client_secret):
    auth = _register_company(client, "pro-contacts@gmail.com", "Pro Contacts SARL")
    owner = _owner_headers(auth)
    delegated = _delegated_token(client, owner, ["contacts:write"], pro_client_secret)

    resp = client.post(
        "/api/v1/contacts",
        headers={"Authorization": f"Bearer {delegated}"},
        json={"name": "Fournisseur Marketplace", "contact_type": "supplier"},
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["name"] == "Fournisseur Marketplace"


def test_empty_scopes_grant_minimal_default(client, pro_client_secret):
    auth = _register_company(client, "pro-empty@gmail.com", "Pro Minimal SARL")
    owner = _owner_headers(auth)

    # Scopes explicitement vides
    data = _authorize(client, owner, [])
    assert data["scopes"] == ["dashboard:read"], data

    # Champ scopes absent entirely
    resp = client.post(
        "/api/v1/integrations/pro/authorize",
        headers=owner,
        json={"pro_client_id": "batiswift-pro"},
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["scopes"] == ["dashboard:read"]

    # Le jeton délégué issu du défaut minimal ne permet aucune écriture
    code = resp.json()["authorization_code"]
    token_resp = client.post(
        "/api/v1/integrations/pro/token",
        json={
            "grant_type": "authorization_code",
            "code": code,
            "client_id": "batiswift-pro",
            "client_secret": pro_client_secret,
        },
    )
    assert token_resp.status_code == 200, token_resp.text
    assert token_resp.json()["scopes"] == ["dashboard:read"]
    delegated = token_resp.json()["access_token"]
    forbidden = client.post(
        "/api/v1/expenses",
        headers={"Authorization": f"Bearer {delegated}"},
        json={"label": "Ne doit pas passer", "amount": "1.00", "expense_date": "2026-12-20"},
    )
    assert forbidden.status_code == 403, forbidden.text


def test_unknown_scope_rejected_400(client):
    auth = _register_company(client, "pro-unknown@gmail.com", "Pro Inconnu SARL")
    owner = _owner_headers(auth)

    resp = client.post(
        "/api/v1/integrations/pro/authorize",
        headers=owner,
        json={"pro_client_id": "batiswift-pro", "scopes": ["finance:write", "bogus:scope"]},
    )
    assert resp.status_code == 400, resp.text
    assert "bogus:scope" in resp.text


def test_idempotency_key_with_delegated_token_single_effect(client, pro_client_secret):
    auth = _register_company(client, "pro-idem@gmail.com", "Pro Idempotence SARL")
    owner = _owner_headers(auth)
    delegated = _delegated_token(client, owner, ["finance:write"], pro_client_secret)
    headers = {
        "Authorization": f"Bearer {delegated}",
        "Idempotency-Key": "pro-expense-idem:1",
    }
    payload = {"label": "Dépense Pro rejouée", "amount": "150.00", "expense_date": "2026-12-20"}

    first = client.post("/api/v1/expenses", headers=headers, json=payload)
    assert first.status_code == 201, first.text
    replay = client.post("/api/v1/expenses", headers=headers, json=payload)
    assert replay.status_code == 201, replay.text
    # Même réponse rejouée : un seul effet de bord (une seule dépense)
    assert replay.json()["id"] == first.json()["id"]

    changed = client.post("/api/v1/expenses", headers=headers, json={**payload, "amount": "999.00"})
    assert changed.status_code == 409, changed.text

    expenses = client.get("/api/v1/expenses", headers=owner).json()
    matching = [e for e in expenses if e["label"] == "Dépense Pro rejouée"]
    assert len(matching) == 1, f"Attendu 1 dépense, obtenu {len(matching)}"


def test_revoke_by_token_id_and_revoke_all_still_work(client, pro_client_secret):
    auth = _register_company(client, "pro-revoke@gmail.com", "Pro Révocation SARL")
    owner = _owner_headers(auth)

    delegated = _delegated_token(client, owner, ["finance:write"], pro_client_secret)
    status = client.get("/api/v1/integrations/pro/status", headers=owner)
    assert status.status_code == 200, status.text
    tokens = status.json()["delegated_tokens"]
    assert len(tokens) == 1
    token_id = tokens[0]["id"]
    # Aucun secret exposé dans le status
    assert "token_hash" not in tokens[0]

    revoke = client.post("/api/v1/integrations/pro/revoke", headers=owner, json={"token_id": token_id})
    assert revoke.status_code == 200, revoke.text

    # Le jeton révoqué ne fonctionne plus
    after = client.post(
        "/api/v1/expenses",
        headers={"Authorization": f"Bearer {delegated}"},
        json={"label": "Après révocation", "amount": "1.00", "expense_date": "2026-12-20"},
    )
    assert after.status_code == 401, after.text

    # revoke_all reste fonctionnel
    delegated2 = _delegated_token(client, owner, ["contacts:write"], pro_client_secret)
    revoke_all = client.post("/api/v1/integrations/pro/revoke", headers=owner, json={"revoke_all": True})
    assert revoke_all.status_code == 200, revoke_all.text
    after_all = client.post(
        "/api/v1/contacts",
        headers={"Authorization": f"Bearer {delegated2}"},
        json={"name": "Ne doit pas passer", "contact_type": "client"},
    )
    assert after_all.status_code == 401, after_all.text
