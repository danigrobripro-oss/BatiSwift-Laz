from types import SimpleNamespace

from sqlalchemy import select

from app.api.v1 import admin_integration
from app.models.collaboration import AuditLog
from app.models.tenant import Company, Membership, User
from app.services import entitlements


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
        "get_company_entitlements",
        lambda db, company_id, strict=False: {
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


def _admin_headers(confirm=True):
    headers = {"X-Admin-Key": "test-admin-key"}
    if confirm:
        headers["X-Admin-Confirm"] = "confirm"
    return headers


def _add_company(db_session, name="Autre Entreprise"):
    company = Company(name=name)
    db_session.add(company)
    db_session.flush()
    return company


def _add_membership(
    db_session,
    company_id,
    *,
    role="member",
    is_active=True,
    email="member@example.com",
):
    user = User(email=email, full_name="Membre Test", password_hash="unused")
    db_session.add(user)
    db_session.flush()
    membership = Membership(
        company_id=company_id, user_id=user.id, role=role, is_active=is_active
    )
    db_session.add(membership)
    db_session.commit()
    return membership


def _patch_url(company_id, membership_id):
    return f"/api/v1/admin/ecosystem/companies/{company_id}/access/{membership_id}"


def test_control_plane_patch_requires_a_valid_server_key(client, db_session, monkeypatch):
    auth = _register(client)
    _settings(monkeypatch)
    company_id = auth["active_membership"]["company_id"]
    membership = _add_membership(db_session, company_id)
    url = _patch_url(company_id, membership.id)

    assert client.patch(url, json={"role": "manager"}).status_code == 401
    assert (
        client.patch(url, json={"role": "manager"}, headers={"X-Admin-Key": "wrong"}).status_code
        == 401
    )
    response = client.patch(url, json={"role": "manager"}, headers=_admin_headers())
    assert response.status_code == 200, response.text
    assert response.json()["role"] == "manager"


def test_control_plane_patch_fails_closed_when_key_is_not_configured(client, monkeypatch):
    _settings(monkeypatch, key="")
    response = client.patch(
        _patch_url("cmp_1", "mbr_1"),
        json={"role": "manager"},
        headers=_admin_headers(),
    )
    assert response.status_code == 503


def test_control_plane_patch_validates_company_membership_and_isolation(
    client, db_session, monkeypatch
):
    auth = _register(client)
    _settings(monkeypatch)
    company_id = auth["active_membership"]["company_id"]
    membership = _add_membership(db_session, company_id)
    other_company = _add_company(db_session)
    other_membership = _add_membership(
        db_session, other_company.id, email="other@example.com"
    )

    # Entreprise inconnue.
    response = client.patch(
        _patch_url("cmp_inconnu", membership.id), json={"role": "manager"}, headers=_admin_headers()
    )
    assert response.status_code == 404
    # Appartenance inconnue.
    response = client.patch(
        _patch_url(company_id, "mbr_inconnu"), json={"role": "manager"}, headers=_admin_headers()
    )
    assert response.status_code == 404
    # Isolation : appartenance d'une autre entreprise -> 404 (pas de fuite d'existence).
    response = client.patch(
        _patch_url(company_id, other_membership.id),
        json={"role": "manager"},
        headers=_admin_headers(),
    )
    assert response.status_code == 404
    # Le rôle owner n'est pas gérable via le control-plane.
    for role in ("owner", "superadmin", ""):
        response = client.patch(
            _patch_url(company_id, membership.id), json={"role": role}, headers=_admin_headers()
        )
        assert response.status_code == 400, role
        assert response.json()["error"]["code"] == "ROLE_NOT_ALLOWED"
    # Corps vide.
    response = client.patch(_patch_url(company_id, membership.id), json={}, headers=_admin_headers())
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "EMPTY_PATCH"


def test_control_plane_patch_requires_confirmation_for_sensitive_changes(
    client, db_session, monkeypatch
):
    auth = _register(client)
    _settings(monkeypatch)
    company_id = auth["active_membership"]["company_id"]
    membership = _add_membership(db_session, company_id)
    url = _patch_url(company_id, membership.id)

    # Mutation effective sans confirmation -> refus.
    response = client.patch(url, json={"role": "manager"}, headers=_admin_headers(confirm=False))
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "CONFIRMATION_REQUIRED"
    assert membership.role == "member"

    # No-op : même statut, aucune confirmation requise.
    response = client.patch(url, json={"is_active": True}, headers=_admin_headers(confirm=False))
    assert response.status_code == 200, response.text
    assert response.json()["is_active"] is True

    # Mutation confirmée.
    response = client.patch(url, json={"role": "manager"}, headers=_admin_headers())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["role"] == "manager"
    assert body["membership_id"] == membership.id
    # Aucune donnée métier privée dans la réponse.
    assert "email" not in body
    assert "full_name" not in body


def test_control_plane_patch_deactivation_and_last_owner_guard(client, db_session, monkeypatch):
    auth = _register(client)
    _settings(monkeypatch)
    company_id = auth["active_membership"]["company_id"]
    owner_membership = auth["active_membership"]
    member = _add_membership(db_session, company_id)

    # Désactivation d'un membre confirmée.
    response = client.patch(
        _patch_url(company_id, member.id), json={"is_active": False}, headers=_admin_headers()
    )
    assert response.status_code == 200, response.text
    assert response.json()["is_active"] is False

    # Le dernier propriétaire actif ne peut pas être désactivé...
    response = client.patch(
        _patch_url(company_id, owner_membership["id"]),
        json={"is_active": False},
        headers=_admin_headers(),
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "LAST_OWNER_REQUIRED"
    # ...ni rétrogradé.
    response = client.patch(
        _patch_url(company_id, owner_membership["id"]),
        json={"role": "admin"},
        headers=_admin_headers(),
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "LAST_OWNER_REQUIRED"


def test_control_plane_activation_respects_central_team_limit(
    client, db_session, monkeypatch
):
    auth = _register(client)
    _settings(monkeypatch)
    company_id = auth["active_membership"]["company_id"]
    inactive = _add_membership(
        db_session, company_id, is_active=False, email="over-limit@example.com"
    )
    monkeypatch.setattr(
        entitlements,
        "get_company_entitlements",
        lambda db, requested_company_id, strict=False: {
            "plan": "laz_equipe",
            "laz_active": True,
            "max_users": 1,
        },
    )

    response = client.patch(
        _patch_url(company_id, inactive.id),
        json={"is_active": True},
        headers=_admin_headers(),
    )
    assert response.status_code == 403, response.text
    assert response.json()["error"]["code"] == "MEMBER_LIMIT_REACHED"
    db_session.refresh(inactive)
    assert inactive.is_active is False


def test_control_plane_patch_writes_audit_log(client, db_session, monkeypatch):
    auth = _register(client)
    _settings(monkeypatch)
    company_id = auth["active_membership"]["company_id"]
    membership = _add_membership(db_session, company_id)

    response = client.patch(
        _patch_url(company_id, membership.id), json={"role": "manager"}, headers=_admin_headers()
    )
    assert response.status_code == 200, response.text

    entries = db_session.scalars(
        select(AuditLog).where(AuditLog.action == "admin.membership.update")
    ).all()
    assert len(entries) == 1
    details = entries[0].details
    assert details["membership_id"] == membership.id
    assert details["role_before"] == "member"
    assert details["role_after"] == "manager"
    assert details["is_active_before"] is True
    assert details["is_active_after"] is True

    # Un no-op ne produit pas d'entrée d'audit supplémentaire.
    response = client.patch(
        _patch_url(company_id, membership.id), json={"role": "manager"}, headers=_admin_headers()
    )
    assert response.status_code == 200
    entries = db_session.scalars(
        select(AuditLog).where(AuditLog.action == "admin.membership.update")
    ).all()
    assert len(entries) == 1
