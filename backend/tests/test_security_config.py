"""Tests de sécurité : secrets Pro, cookie refresh Secure en production,
configuration publique allow_local_preview et révocation du refresh token au logout.

Exécuter : cd backend && python -m pytest tests/test_security_config.py -v
"""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.core.config import Settings, validate_production_config


def _prod_settings(**overrides) -> Settings:
    base = dict(
        app_env="production",
        jwt_secret_key="k" * 32,
        cookie_secure=True,
        pro_client_secret="pro-secret-de-test",
    )
    base.update(overrides)
    return Settings(**base)


def _register_payload(email: str = "security@example.com") -> dict:
    return {
        "full_name": "Responsable Sécurité",
        "email": email,
        "password": "StrongPassword!2026",
        "company_name": "Entreprise Sécurité SARL",
        "trade": "BTP",
        "language": "fr",
        "currency": "EUR",
    }


# ---------------------------------------------------------------------------
# Tâche 2a : refus de l'échange Pro sans secret configuré (plus de fallback en dur)
# ---------------------------------------------------------------------------

def test_pro_token_exchange_refused_503_without_client_secret(client, monkeypatch):
    from app.api.v1 import pro_integration

    monkeypatch.setattr(pro_integration, "get_settings", lambda: Settings(pro_client_secret=""))
    resp = client.post(
        "/api/v1/integrations/pro/token",
        json={
            "grant_type": "authorization_code",
            "code": "code-important",
            "client_id": "batiswift-pro",
            # L'ancien secret en dur doit spécifiquement être refusé.
            "client_secret": "dev-pro-secret-change-in-prod",
        },
    )
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "PRO_NOT_CONFIGURED"


def test_pro_token_exchange_wrong_secret_still_401(client, monkeypatch):
    from app.api.v1 import pro_integration

    monkeypatch.setattr(
        pro_integration, "get_settings", lambda: Settings(pro_client_secret="secret-reel")
    )
    resp = client.post(
        "/api/v1/integrations/pro/token",
        json={
            "grant_type": "authorization_code",
            "code": "code-important",
            "client_id": "batiswift-pro",
            "client_secret": "mauvais-secret",
        },
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "INVALID_CLIENT"


# ---------------------------------------------------------------------------
# Tâche 2b : cookie de refresh jamais non Secure en production
# ---------------------------------------------------------------------------

def test_refresh_cookie_secure_forced_in_production(client, db_session, monkeypatch):
    from app.api.v1 import auth as auth_module
    from app.core.security import hash_password
    from app.models.tenant import Company, Membership, User

    # Même avec cookie_secure=False dans la configuration, la production impose Secure.
    monkeypatch.setattr(
        auth_module, "get_settings", lambda: _prod_settings(cookie_secure=False)
    )
    # L'inscription étant refusée en production, on crée le compte existant
    # directement en base puis on utilise le login des comptes existants.
    email = "prod-cookie@example.com"
    password = "StrongPassword!2026"
    company = Company(
        name="Entreprise Prod Cookie",
        trade="BTP",
        email=email,
        language="fr",
        currency="EUR",
        doc_template={"accent": "#7138D5", "footer": ""},
        role_permissions={},
    )
    db_session.add(company)
    db_session.flush()
    user = User(
        email=email,
        full_name="Responsable Prod Cookie",
        password_hash=hash_password(password),
        is_active=True,
    )
    db_session.add(user)
    db_session.flush()
    db_session.add(
        Membership(
            company_id=company.id,
            user_id=user.id,
            role="owner",
            hourly_rate=45,
            is_active=True,
        )
    )
    db_session.commit()

    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    set_cookie = resp.headers.get("set-cookie", "")
    assert "bsw_refresh" in set_cookie
    assert "Secure" in set_cookie


def test_refresh_cookie_not_secure_outside_production(client):
    resp = client.post("/api/v1/auth/register", json=_register_payload("dev@example.com"))
    assert resp.status_code == 201, resp.text
    set_cookie = resp.headers.get("set-cookie", "")
    assert "bsw_refresh" in set_cookie
    assert "Secure" not in set_cookie


def test_validate_production_config_detects_missing_secrets():
    problems = validate_production_config(
        _prod_settings(pro_client_secret="", cookie_secure=False)
    )
    assert any("PRO_CLIENT_SECRET" in p for p in problems)
    assert any("COOKIE_SECURE" in p for p in problems)


def test_validate_production_config_valid_in_production():
    assert validate_production_config(_prod_settings()) == []


def test_validate_production_config_ignored_outside_production():
    assert validate_production_config(Settings(app_env="development", pro_client_secret="")) == []


def test_production_startup_fails_when_secrets_missing(monkeypatch):
    from app import main as main_module

    monkeypatch.setattr(
        main_module, "get_settings", lambda: _prod_settings(pro_client_secret="")
    )
    with pytest.raises(RuntimeError, match="démarrage refusé"):
        main_module.create_app()


# ---------------------------------------------------------------------------
# Tâche 3a : configuration publique allow_local_preview
# ---------------------------------------------------------------------------

def test_public_config_allow_local_preview_in_dev(client):
    resp = client.get("/api/v1/auth/config")
    assert resp.status_code == 200
    # APP_ENV=test (conftest) : l'aperçu local reste autorisé hors production.
    assert resp.json()["allow_local_preview"] is True


def test_public_config_allow_local_preview_false_in_production(client, monkeypatch):
    from app.api.v1 import auth as auth_module

    monkeypatch.setattr(auth_module, "get_settings", lambda: _prod_settings())
    resp = client.get("/api/v1/auth/config")
    assert resp.status_code == 200
    assert resp.json()["allow_local_preview"] is False


# ---------------------------------------------------------------------------
# Connexion centralisée : pas de création de compte indépendante en production
# ---------------------------------------------------------------------------

def test_register_refused_in_production(client, monkeypatch):
    from app.api.v1 import auth as auth_module

    monkeypatch.setattr(auth_module, "get_settings", lambda: _prod_settings())
    resp = client.post("/api/v1/auth/register", json=_register_payload("prod@example.com"))
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "REGISTRATION_DISABLED"


def test_register_still_allowed_outside_production(client):
    # APP_ENV=test : le parcours de développement local reste fonctionnel.
    resp = client.post("/api/v1/auth/register", json=_register_payload("dev-local@example.com"))
    assert resp.status_code == 201


def test_public_config_allow_local_registration(client, monkeypatch):
    from app.api.v1 import auth as auth_module

    resp = client.get("/api/v1/auth/config")
    assert resp.status_code == 200
    assert resp.json()["allow_local_registration"] is True

    monkeypatch.setattr(auth_module, "get_settings", lambda: _prod_settings())
    resp = client.get("/api/v1/auth/config")
    assert resp.status_code == 200
    assert resp.json()["allow_local_registration"] is False


# ---------------------------------------------------------------------------
# Déconnexion : révocation du refresh token côté serveur
# ---------------------------------------------------------------------------

def test_logout_revokes_refresh_session(client, db_session):
    from app.models.tenant import RefreshSession

    resp = client.post("/api/v1/auth/register", json=_register_payload("logout@example.com"))
    assert resp.status_code == 201, resp.text
    raw_refresh = client.cookies.get("bsw_refresh")
    assert raw_refresh, "Le cookie de refresh doit être posé à l'inscription"

    sess = db_session.scalar(select(RefreshSession))
    assert sess is not None and sess.revoked is False

    logout = client.post("/api/v1/auth/logout")
    assert logout.status_code == 200

    db_session.expire_all()
    sess = db_session.scalar(select(RefreshSession))
    assert sess.revoked is True, "Le logout doit révoquer la session de refresh"

    # Le vieux jeton révoqué ne permet plus de rouvrir une session.
    client.cookies.set("bsw_refresh", raw_refresh)
    refresh = client.post("/api/v1/auth/refresh")
    assert refresh.status_code == 401
    assert refresh.json()["error"]["code"] == "INVALID_REFRESH"
