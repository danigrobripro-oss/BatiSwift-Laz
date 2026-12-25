from types import SimpleNamespace

from app.api.v1 import admin_integration


def _register(client):
    response = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Admin Control Test",
            "email": "admin-control@example.com",
            "password": "StrongPassword!2026",
            "company_name": "Control Plane SARL",
            "trade": "BTP",
            "language": "fr",
            "currency": "EUR",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _settings(monkeypatch, key="test-admin-key"):
    monkeypatch.setattr(
        admin_integration,
        "get_settings",
        lambda: SimpleNamespace(laz_admin_api_key=key),
    )


def test_control_plane_requires_a_valid_server_key(client, db_session, monkeypatch):
    _register(client)
    _settings(monkeypatch)
    assert client.get("/api/v1/admin/ecosystem/companies").status_code == 401
    assert client.get(
        "/api/v1/admin/ecosystem/companies", headers={"X-Admin-Key": "wrong"}
    ).status_code == 401
    response = client.get(
        "/api/v1/admin/ecosystem/companies", headers={"X-Admin-Key": "test-admin-key"}
    )
    assert response.status_code == 200, response.text
    assert response.json()[0]["name"] == "Control Plane SARL"
    assert "email" not in response.json()[0]


def test_control_plane_exposes_only_metadata(client, db_session, monkeypatch):
    auth = _register(client)
    _settings(monkeypatch)
    monkeypatch.setattr(
        admin_integration,
        "get_company_rights",
        lambda company_id, strict=False: {
            "pro_active": True,
            "plan": "pro_equipe",
            "max_users": 10,
            "stripe_customer_id": "must-not-be-exposed",
        },
    )
    headers = {"X-Admin-Key": "test-admin-key"}
    company_id = auth["active_membership"]["company_id"]

    access = client.get(f"/api/v1/admin/ecosystem/companies/{company_id}/access", headers=headers)
    assert access.status_code == 200, access.text
    assert access.json()[0]["role"] == "owner"
    assert "email" not in access.json()[0]
    assert "full_name" not in access.json()[0]

    entitlements = client.get(
        f"/api/v1/admin/ecosystem/companies/{company_id}/entitlements", headers=headers
    )
    assert entitlements.status_code == 200, entitlements.text
    assert entitlements.json()["rights"]["plan"] == "pro_equipe"
    assert "stripe_customer_id" not in entitlements.json()["rights"]

    health = client.get("/api/v1/admin/ecosystem/health", headers=headers)
    assert health.status_code == 200
    assert health.json() == {"status": "ok", "database": "ok"}
    integrations = client.get("/api/v1/admin/ecosystem/integrations", headers=headers)
    assert integrations.status_code == 200
    assert integrations.json() == []


def test_control_plane_fails_closed_when_key_is_not_configured(client, monkeypatch):
    _settings(monkeypatch, key="")
    response = client.get(
        "/api/v1/admin/ecosystem/health", headers={"X-Admin-Key": "anything"}
    )
    assert response.status_code == 503
