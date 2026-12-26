"""Tests SSO OIDC BâtiSwift contre un FOURNISSEUR OIDC LOCAL SIMULÉ.

Le simulateur est un vrai petit serveur HTTP local (thread) qui :
- publie la découverte OIDC et ses JWKS ;
- signe de VRAIS ID tokens RS256 avec une paire RSA générée en test ;
- vérifie le PKCE (code_verifier / code_challenge S256) au token endpoint.

Aucun fournisseur réel n'est contacté : seuls ce simulateur local et le
TestClient FastAPI interviennent. Exécuter :
    cd backend && python -m pytest tests/test_sso_oidc.py -v
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlencode, urlparse

import httpx
import jwt
import pytest
from sqlalchemy import select

from app.core.config import Settings, validate_production_config
from app.core.permissions import RoleName
from app.core.security import hash_password, verify_password
from app.models.tenant import Company, Membership, User


# ---------------------------------------------------------------------------
# Fournisseur OIDC local simulé
# ---------------------------------------------------------------------------


class FakeOidcProvider:
    """Serveur OIDC local : découverte, JWKS, /authorize (code+PKCE), /token (RS256)."""

    def __init__(self) -> None:
        from cryptography.hazmat.primitives.asymmetric import rsa

        self.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.foreign_private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.kid = "test-rsa-key"
        self.client_id = "laz-test-client"
        self.client_secret = "test-secret"
        # Claims émis au prochain /token (configurables par test) :
        self.next_sub = "sub-defaut"
        self.next_email = "user@example.com"
        self.next_name = "Utilisateur Test"
        self.claim_overrides: dict = {}
        self.omitted_claims: set[str] = set()
        self.use_foreign_signing_key = False  # signe avec une clé absente des JWKS
        self.reject_code_verifier = False  # force un refus du token endpoint
        self.codes: dict[str, dict] = {}
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def issuer(self) -> str:
        assert self._server is not None
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def start(self) -> None:
        provider = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:  # silence
                pass

            def _json(self, obj, status: int = 200) -> None:
                body = json.dumps(obj).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                parsed = urlparse(self.path)
                if parsed.path == "/.well-known/openid-configuration":
                    self._json({
                        "issuer": provider.issuer,
                        "authorization_endpoint": provider.issuer + "/authorize",
                        "token_endpoint": provider.issuer + "/token",
                        "jwks_uri": provider.issuer + "/jwks",
                    })
                elif parsed.path == "/jwks":
                    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(provider.private_key.public_key()))
                    jwk.update({"kid": provider.kid, "alg": "RS256", "use": "sig"})
                    self._json({"keys": [jwk]})
                elif parsed.path == "/authorize":
                    params = dict(parse_qsl(parsed.query))
                    code = secrets.token_urlsafe(16)
                    provider.codes[code] = {
                        "nonce": params.get("nonce", ""),
                        "code_challenge": params.get("code_challenge", ""),
                        "redirect_uri": params.get("redirect_uri", ""),
                    }
                    location = params["redirect_uri"] + "?" + urlencode(
                        {"code": code, "state": params.get("state", "")}
                    )
                    self.send_response(302)
                    self.send_header("Location", location)
                    self.end_headers()
                else:
                    self._json({"error": "not_found"}, 404)

            def do_POST(self) -> None:
                if urlparse(self.path).path != "/token":
                    self._json({"error": "not_found"}, 404)
                    return
                length = int(self.headers.get("Content-Length", 0))
                form = dict(parse_qsl(self.rfile.read(length).decode("utf-8")))
                code = provider.codes.pop(form.get("code", ""), None)
                if code is None or provider.reject_code_verifier:
                    self._json({"error": "invalid_grant"}, 400)
                    return
                challenge = base64.urlsafe_b64encode(
                    hashlib.sha256(form.get("code_verifier", "").encode("ascii")).digest()
                ).rstrip(b"=").decode("ascii")
                if (
                    form.get("grant_type") != "authorization_code"
                    or form.get("client_id") != provider.client_id
                    or form.get("client_secret") != provider.client_secret
                    or form.get("redirect_uri") != code["redirect_uri"]
                    or challenge != code["code_challenge"]
                ):
                    self._json({"error": "invalid_grant"}, 400)
                    return
                now = int(time.time())
                claims = {
                    "iss": provider.issuer,
                    "aud": provider.client_id,
                    "sub": provider.next_sub,
                    "email": provider.next_email,
                    "email_verified": True,
                    "name": provider.next_name,
                    "nonce": code["nonce"],
                    "iat": now,
                    "exp": now + 300,
                }
                claims.update(provider.claim_overrides)
                for claim in provider.omitted_claims:
                    claims.pop(claim, None)
                key = provider.foreign_private_key if provider.use_foreign_signing_key else provider.private_key
                id_token = jwt.encode(claims, key, algorithm="RS256", headers={"kid": provider.kid})
                self._json({"access_token": "sim-access", "token_type": "Bearer", "id_token": id_token})

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.provider = self  # type: ignore[attr-defined]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)


@pytest.fixture()
def oidc_provider():
    provider = FakeOidcProvider()
    provider.start()
    try:
        yield provider
    finally:
        provider.stop()


@pytest.fixture()
def sso_settings(oidc_provider, monkeypatch):
    """Configure le routeur SSO pour pointer vers le simulateur local."""
    from app.api.v1 import sso as sso_module

    settings = Settings(
        sso_enabled=True,
        oidc_issuer=oidc_provider.issuer,
        oidc_client_id=oidc_provider.client_id,
        oidc_client_secret=oidc_provider.client_secret,
        oidc_redirect_uri="http://testserver/api/v1/auth/sso/callback",
        app_base_url="http://localhost:3000",
    )
    monkeypatch.setattr(sso_module, "get_settings", lambda: settings)
    return settings


# ---------------------------------------------------------------------------
# Helpers de pilotage du flow
# ---------------------------------------------------------------------------


def _start_sso_login(client) -> dict:
    resp = client.get("/api/v1/auth/sso/login", follow_redirects=False)
    assert resp.status_code == 302, resp.text
    location = resp.headers["location"]
    return dict(parse_qsl(urlparse(location).query))


def _authorize_at_provider(provider: FakeOidcProvider, params: dict) -> dict:
    """Simule la redirection du navigateur vers le fournisseur OIDC."""
    resp = httpx.get(provider.issuer + "/authorize?" + urlencode(params), follow_redirects=False)
    assert resp.status_code == 302, resp.text
    return dict(parse_qsl(urlparse(resp.headers["location"]).query))


def _sso_callback(client, callback_params: dict):
    return client.get("/api/v1/auth/sso/callback", params=callback_params, follow_redirects=False)


def _run_sso_flow(client, provider: FakeOidcProvider) -> str:
    """Flow complet login -> authorize -> callback. Retourne la Location finale."""
    params = _start_sso_login(client)
    callback_params = _authorize_at_provider(provider, params)
    resp = _sso_callback(client, callback_params)
    assert resp.status_code == 302, resp.text
    return resp.headers["location"]


def _create_user(db_session, email: str, password: str = "StrongPassword!2026", ecosystem_subject: str | None = None, with_workspace: bool = True) -> User:
    user = User(
        email=email,
        full_name="Utilisateur Test",
        password_hash=hash_password(password),
        is_active=True,
        ecosystem_subject=ecosystem_subject,
    )
    db_session.add(user)
    db_session.flush()
    if not with_workspace:
        db_session.commit()
        return user
    company = Company(
        name=f"Entreprise {email}", trade="BTP", email=email,
        language="fr", currency="EUR", doc_template={}, role_permissions={},
    )
    db_session.add(company)
    db_session.flush()
    db_session.add(Membership(
        company_id=company.id, user_id=user.id,
        role=RoleName.OWNER.value, hourly_rate=45, is_active=True,
    ))
    db_session.commit()
    return user


def _link_token_from_location(location: str) -> str:
    params = dict(parse_qsl(urlparse(location).query))
    assert params.get("sso") == "link_required", location
    return params["link"]


# ---------------------------------------------------------------------------
# /auth/sso-status : enabled seulement si configuré
# ---------------------------------------------------------------------------


def test_sso_status_disabled_by_default(client):
    resp = client.get("/api/v1/auth/sso-status")
    assert resp.status_code == 200
    assert resp.json()["enabled"] is False
    assert resp.json()["provider"] is None


def test_sso_status_enabled_only_when_fully_configured(client, monkeypatch):
    from app.api.v1 import auth as auth_module

    incomplete = Settings(sso_enabled=True, oidc_issuer="http://issuer.example.com")
    monkeypatch.setattr(auth_module, "get_settings", lambda: incomplete)
    resp = client.get("/api/v1/auth/sso-status")
    assert resp.json()["enabled"] is False

    disabled = Settings(
        sso_enabled=False,
        oidc_issuer="http://issuer.example.com",
        oidc_client_id="cid",
        oidc_client_secret="sec",
        oidc_redirect_uri="http://app.example.com/cb",
    )
    monkeypatch.setattr(auth_module, "get_settings", lambda: disabled)
    assert client.get("/api/v1/auth/sso-status").json()["enabled"] is False

    configured = Settings(
        sso_enabled=True,
        oidc_issuer="http://issuer.example.com",
        oidc_client_id="cid",
        oidc_client_secret="sec",
        oidc_redirect_uri="http://app.example.com/cb",
    )
    monkeypatch.setattr(auth_module, "get_settings", lambda: configured)
    body = client.get("/api/v1/auth/sso-status").json()
    assert body["enabled"] is True
    assert body["provider"] == "batiswift-oidc"


def test_sso_login_not_configured_503(client):
    resp = client.get("/api/v1/auth/sso/login", follow_redirects=False)
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "SSO_NOT_CONFIGURED"


# ---------------------------------------------------------------------------
# /auth/sso/login : redirection vers l'émetteur avec PKCE S256
# ---------------------------------------------------------------------------


def test_sso_login_redirects_to_provider_with_pkce(client, oidc_provider, sso_settings):
    params = _start_sso_login(client)
    assert params["response_type"] == "code"
    assert params["client_id"] == oidc_provider.client_id
    assert params["redirect_uri"] == "http://testserver/api/v1/auth/sso/callback"
    assert params["code_challenge_method"] == "S256"
    assert params["code_challenge"]
    assert params["state"] and params["nonce"]


# ---------------------------------------------------------------------------
# Flow complet : login -> callback -> session Laz classique
# ---------------------------------------------------------------------------


def test_full_flow_existing_linked_user_gives_session(client, db_session, oidc_provider, sso_settings):
    _create_user(db_session, "linked@example.com", ecosystem_subject="sub-linked-1")
    oidc_provider.next_sub = "sub-linked-1"
    oidc_provider.next_email = "linked@example.com"

    location = _run_sso_flow(client, oidc_provider)
    assert location == "http://localhost:3000/?sso=success", location
    assert client.cookies.get("bsw_refresh"), "Le callback doit poser le cookie de refresh"

    # La session Laz classique est utilisable : refresh -> access token.
    refresh = client.post("/api/v1/auth/refresh")
    assert refresh.status_code == 200, refresh.text
    body = refresh.json()
    assert body["access_token"]
    assert body["user"]["email"] == "linked@example.com"

    # Pas de workspace dupliqué : l'utilisateur conserve SON entreprise.
    db_session.expire_all()
    user = db_session.scalar(select(User).where(User.email == "linked@example.com"))
    memberships = db_session.scalars(select(Membership).where(Membership.user_id == user.id)).all()
    assert len(memberships) == 1
    company = db_session.get(Company, memberships[0].company_id)
    assert company.name == "Entreprise linked@example.com"


def test_full_flow_creates_user_with_ecosystem_subject(client, db_session, oidc_provider, sso_settings):
    oidc_provider.next_sub = "sub-new-1"
    oidc_provider.next_email = "new@example.com"
    oidc_provider.next_name = "Nouvel Utilisateur"

    location = _run_sso_flow(client, oidc_provider)
    # Nouvel utilisateur SSO : espace « Mon entreprise » créé automatiquement,
    # session Laz classique démarrée, redirection success.
    assert location == "http://localhost:3000/?sso=success", location
    assert client.cookies.get("bsw_refresh"), "Le callback doit poser le cookie de refresh"

    db_session.expire_all()
    user = db_session.scalar(select(User).where(User.email == "new@example.com"))
    assert user is not None
    assert user.ecosystem_subject == "sub-new-1"
    assert user.full_name == "Nouvel Utilisateur"
    # Pas de mot de passe local utilisable.
    assert verify_password("StrongPassword!2026", user.password_hash) is False

    # Entreprise par défaut + Membership owner créées pour cet utilisateur.
    memberships = db_session.scalars(select(Membership).where(Membership.user_id == user.id)).all()
    assert len(memberships) == 1
    membership = memberships[0]
    assert membership.role == RoleName.OWNER.value
    assert membership.is_active is True
    company = db_session.get(Company, membership.company_id)
    assert company is not None
    assert company.name == "Mon entreprise"

    # La session est utilisable : refresh -> access token rattaché au workspace.
    refresh = client.post("/api/v1/auth/refresh")
    assert refresh.status_code == 200, refresh.text
    body = refresh.json()
    assert body["access_token"]
    assert body["user"]["email"] == "new@example.com"
    assert body["active_membership"]["company_id"] == company.id
    assert body["active_membership"]["role"] == RoleName.OWNER.value


def test_full_flow_linked_user_without_workspace_gets_default_company(client, db_session, oidc_provider, sso_settings):
    # Utilisateur déjà lié (ecosystem_subject connu) mais SANS aucun workspace.
    user = _create_user(
        db_session, "linked-noworkspace@example.com",
        ecosystem_subject="sub-linked-nw", with_workspace=False,
    )
    oidc_provider.next_sub = "sub-linked-nw"
    oidc_provider.next_email = "linked-noworkspace@example.com"

    location = _run_sso_flow(client, oidc_provider)
    assert location == "http://localhost:3000/?sso=success", location
    assert client.cookies.get("bsw_refresh"), "Le callback doit poser le cookie de refresh"

    db_session.expire_all()
    memberships = db_session.scalars(select(Membership).where(Membership.user_id == user.id)).all()
    assert len(memberships) == 1
    assert memberships[0].role == RoleName.OWNER.value
    assert memberships[0].is_active is True
    company = db_session.get(Company, memberships[0].company_id)
    assert company is not None
    assert company.name == "Mon entreprise"

    # Session Laz classique utilisable.
    refresh = client.post("/api/v1/auth/refresh")
    assert refresh.status_code == 200, refresh.text
    assert refresh.json()["access_token"]


@pytest.mark.parametrize("verified", [False, "true", 1, None])
def test_callback_rejects_unverified_email_before_creating_user(
    client, db_session, oidc_provider, sso_settings, verified
):
    oidc_provider.next_email = "unverified@example.com"
    oidc_provider.claim_overrides = {"email_verified": verified}

    location = _run_sso_flow(client, oidc_provider)
    params = dict(parse_qsl(urlparse(location).query))
    assert params.get("sso") == "error"
    assert params.get("reason") == "email_not_verified"

    db_session.expire_all()
    assert db_session.scalar(select(User).where(User.email == "unverified@example.com")) is None
    assert db_session.scalars(select(Company)).all() == []


def test_callback_rejects_missing_email_verified(client, db_session, oidc_provider, sso_settings):
    oidc_provider.next_email = "missing-verified@example.com"
    oidc_provider.omitted_claims = {"email_verified"}

    location = _run_sso_flow(client, oidc_provider)
    params = dict(parse_qsl(urlparse(location).query))
    assert params.get("sso") == "error"
    assert params.get("reason") == "email_not_verified"

    db_session.expire_all()
    assert db_session.scalar(select(User).where(User.email == "missing-verified@example.com")) is None


def test_existing_email_unverified_does_not_start_link(client, db_session, oidc_provider, sso_settings):
    user = _create_user(db_session, "unverified-link@example.com")
    oidc_provider.next_sub = "sub-unverified-link"
    oidc_provider.next_email = "unverified-link@example.com"
    oidc_provider.claim_overrides = {"email_verified": False}

    location = _run_sso_flow(client, oidc_provider)
    params = dict(parse_qsl(urlparse(location).query))
    assert params.get("sso") == "error"
    assert params.get("reason") == "email_not_verified"
    assert "link" not in params

    db_session.expire_all()
    assert db_session.get(User, user.id).ecosystem_subject is None


@pytest.mark.parametrize(
    "configured_suffix,claim_suffix",
    [("", "/"), ("/", "")],
    ids=["claim_slash", "configured_slash"],
)
def test_full_flow_accepts_optional_issuer_trailing_slash(
    client, oidc_provider, sso_settings, configured_suffix, claim_suffix
):
    sso_settings.oidc_issuer = oidc_provider.issuer + configured_suffix
    oidc_provider.next_email = "issuer-slash@example.com"
    oidc_provider.claim_overrides = {"iss": oidc_provider.issuer + claim_suffix}

    location = _run_sso_flow(client, oidc_provider)
    assert location == "http://localhost:3000/?sso=success", location


# ---------------------------------------------------------------------------
# _ensure_default_workspace : robustesse (verrou, pas de doublon, isolation)
# ---------------------------------------------------------------------------


def test_ensure_default_workspace_double_call_creates_single_company(db_session):
    """Double appel de _ensure_default_workspace → UNE SEULE entreprise.

    En production PostgreSQL, la création est en outre sérialisée par le verrou
    de la ligne User (SELECT … FOR UPDATE) : deux connexions simultanées se
    bloquent mutuellement et la seconde revérifie sous le verrou. SQLite ignore
    FOR UPDATE, d'où ce test séquentiel du ré-examen des memberships.
    """
    from app.api.v1.sso import _ensure_default_workspace

    user = _create_user(db_session, "double@example.com", with_workspace=False)
    _ensure_default_workspace(db_session, user)
    _ensure_default_workspace(db_session, user)  # second appel : aucune création
    db_session.commit()

    companies = db_session.scalars(select(Company)).all()
    assert len(companies) == 1
    assert companies[0].name == "Mon entreprise"
    memberships = db_session.scalars(select(Membership).where(Membership.user_id == user.id)).all()
    assert len(memberships) == 1
    # Rôle owner ACTIF correct sur la nouvelle membership.
    assert memberships[0].role == RoleName.OWNER.value
    assert memberships[0].is_active is True
    assert memberships[0].company_id == companies[0].id


def test_ensure_default_workspace_inactive_memberships_no_new_company(db_session):
    """Memberships existantes (même inactives) → PAS de nouvelle entreprise."""
    from app.api.v1.sso import _ensure_default_workspace

    user = _create_user(db_session, "inactive@example.com")  # avec workspace
    membership = db_session.scalar(select(Membership).where(Membership.user_id == user.id))
    membership.is_active = False
    db_session.commit()

    _ensure_default_workspace(db_session, user)
    db_session.commit()

    # L'entreprise existante est intacte, aucune nouvelle créée.
    companies = db_session.scalars(select(Company)).all()
    assert len(companies) == 1
    assert companies[0].name == "Entreprise inactive@example.com"
    memberships = db_session.scalars(select(Membership).where(Membership.user_id == user.id)).all()
    assert len(memberships) == 1
    assert memberships[0].is_active is False


def test_ensure_default_workspace_isolation_between_sso_users(db_session):
    """Isolation : chaque utilisateur SSO obtient SA entreprise, rien de partagé."""
    from app.api.v1.sso import _ensure_default_workspace

    user_a = _create_user(db_session, "sso-a@example.com", ecosystem_subject="sub-a", with_workspace=False)
    user_b = _create_user(db_session, "sso-b@example.com", ecosystem_subject="sub-b", with_workspace=False)
    _ensure_default_workspace(db_session, user_a)
    _ensure_default_workspace(db_session, user_b)
    db_session.commit()

    companies = db_session.scalars(select(Company)).all()
    assert len(companies) == 2
    m_a = db_session.scalar(select(Membership).where(Membership.user_id == user_a.id))
    m_b = db_session.scalar(select(Membership).where(Membership.user_id == user_b.id))
    assert m_a.company_id != m_b.company_id
    # Chaque entreprise n'a qu'UNE membership : celle de son utilisateur.
    members_a = db_session.scalars(select(Membership).where(Membership.company_id == m_a.company_id)).all()
    members_b = db_session.scalars(select(Membership).where(Membership.company_id == m_b.company_id)).all()
    assert [m.id for m in members_a] == [m_a.id]
    assert [m.id for m in members_b] == [m_b.id]


def test_sso_reconnection_keeps_existing_workspace(client, db_session, oidc_provider, sso_settings):
    """Reconnexion SSO : l'espace existant est intact, aucune nouvelle entreprise."""
    user = _create_user(db_session, "reconnect@example.com", ecosystem_subject="sub-reconnect")
    oidc_provider.next_sub = "sub-reconnect"
    oidc_provider.next_email = "reconnect@example.com"

    location = _run_sso_flow(client, oidc_provider)
    assert location == "http://localhost:3000/?sso=success", location

    db_session.expire_all()
    companies = db_session.scalars(select(Company)).all()
    assert len(companies) == 1
    assert companies[0].name == "Entreprise reconnect@example.com"
    memberships = db_session.scalars(select(Membership).where(Membership.user_id == user.id)).all()
    assert len(memberships) == 1
    assert memberships[0].role == RoleName.OWNER.value
    assert memberships[0].is_active is True


def test_sso_all_memberships_inactive_no_workspace_no_new_company(client, db_session, oidc_provider, sso_settings):
    """Memberships toutes inactives : pas de nouvelle entreprise, fallback no_workspace."""
    user = _create_user(db_session, "all-inactive@example.com", ecosystem_subject="sub-inactive")
    membership = db_session.scalar(select(Membership).where(Membership.user_id == user.id))
    membership.is_active = False
    db_session.commit()
    oidc_provider.next_sub = "sub-inactive"
    oidc_provider.next_email = "all-inactive@example.com"

    location = _run_sso_flow(client, oidc_provider)
    assert location == "http://localhost:3000/?sso=no_workspace", location

    db_session.expire_all()
    assert len(db_session.scalars(select(Company)).all()) == 1
    memberships = db_session.scalars(select(Membership).where(Membership.user_id == user.id)).all()
    assert len(memberships) == 1
    assert memberships[0].is_active is False


# ---------------------------------------------------------------------------
# Jamais de liaison automatique sur le seul e-mail
# ---------------------------------------------------------------------------


def test_existing_email_requires_explicit_confirmation(client, db_session, oidc_provider, sso_settings):
    user = _create_user(db_session, "victim@example.com")
    other = _create_user(db_session, "other@example.com")
    oidc_provider.next_sub = "sub-victim-1"
    oidc_provider.next_email = "victim@example.com"

    location = _run_sso_flow(client, oidc_provider)
    link_token = _link_token_from_location(location)

    # AUCUNE liaison automatique : le subject n'est pas renseigné en base.
    db_session.expire_all()
    assert db_session.get(User, user.id).ecosystem_subject is None

    # Sans session Laz authentifiée : refus.
    resp = client.post("/api/v1/auth/sso/link/confirm", json={"token": link_token})
    assert resp.status_code == 401

    # Session d'UN AUTRE compte Laz (e-mail différent) : refus.
    login_other = client.post(
        "/api/v1/auth/login", json={"email": "other@example.com", "password": "StrongPassword!2026"}
    )
    assert login_other.status_code == 200
    resp = client.post(
        "/api/v1/auth/sso/link/confirm",
        json={"token": link_token},
        headers={"Authorization": f"Bearer {login_other.json()['access_token']}"},
    )
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "LINK_EMAIL_MISMATCH"

    # Session du BON compte (même e-mail, prouvée par le mot de passe) : liaison.
    login_ok = client.post(
        "/api/v1/auth/login", json={"email": "victim@example.com", "password": "StrongPassword!2026"}
    )
    assert login_ok.status_code == 200
    resp = client.post(
        "/api/v1/auth/sso/link/confirm",
        json={"token": link_token},
        headers={"Authorization": f"Bearer {login_ok.json()['access_token']}"},
    )
    assert resp.status_code == 200, resp.text
    db_session.expire_all()
    assert db_session.get(User, user.id).ecosystem_subject == "sub-victim-1"
    assert db_session.get(User, other.id).ecosystem_subject is None

    # Le pending link est à usage unique.
    resp = client.post(
        "/api/v1/auth/sso/link/confirm",
        json={"token": link_token},
        headers={"Authorization": f"Bearer {login_ok.json()['access_token']}"},
    )
    assert resp.status_code in {400, 409}

    # Après liaison, le flow SSO aboutit directement à une session.
    location = _run_sso_flow(client, oidc_provider)
    assert location == "http://localhost:3000/?sso=success", location


def test_existing_email_already_linked_to_other_subject_conflict(client, db_session, oidc_provider, sso_settings):
    user = _create_user(db_session, "taken@example.com", ecosystem_subject="sub-autre")
    oidc_provider.next_sub = "sub-attaquant"
    oidc_provider.next_email = "taken@example.com"

    location = _run_sso_flow(client, oidc_provider)
    params = dict(parse_qsl(urlparse(location).query))
    assert params.get("sso") == "error"
    assert params.get("reason") == "account_conflict"
    db_session.expire_all()
    assert db_session.get(User, user.id).ecosystem_subject == "sub-autre"


# ---------------------------------------------------------------------------
# E-mail non vérifié : aucune liaison ni création sur un e-mail non certifié
# ---------------------------------------------------------------------------


def test_unverified_email_existing_account_is_not_linked(client, db_session, oidc_provider, sso_settings):
    user = _create_user(db_session, "unverified@example.com")
    oidc_provider.next_sub = "sub-unverified-1"
    oidc_provider.next_email = "unverified@example.com"
    oidc_provider.claim_overrides = {"email_verified": False}

    location = _run_sso_flow(client, oidc_provider)
    params = dict(parse_qsl(urlparse(location).query))
    assert params.get("sso") == "error"
    assert params.get("reason") == "email_not_verified"
    assert "link=" not in location  # aucun pending link émis
    db_session.expire_all()
    assert db_session.get(User, user.id).ecosystem_subject is None


def test_unverified_email_new_identity_creates_nothing(client, db_session, oidc_provider, sso_settings):
    oidc_provider.next_sub = "sub-unverified-2"
    oidc_provider.next_email = "new-unverified@example.com"
    oidc_provider.claim_overrides = {"email_verified": False}

    location = _run_sso_flow(client, oidc_provider)
    params = dict(parse_qsl(urlparse(location).query))
    assert params.get("sso") == "error"
    assert params.get("reason") == "email_not_verified"
    assert (
        db_session.scalar(select(User).where(User.email == "new-unverified@example.com"))
        is None
    )


def test_linked_subject_still_connects_without_verified_email(client, db_session, oidc_provider, sso_settings):
    # La connexion directe par sub (compte déjà lié) ne dépend pas de l'e-mail.
    _create_user(
        db_session, "linked-no-verified@example.com", ecosystem_subject="sub-linked-1"
    )
    oidc_provider.next_sub = "sub-linked-1"
    oidc_provider.next_email = "linked-no-verified@example.com"
    oidc_provider.claim_overrides = {"email_verified": False}

    location = _run_sso_flow(client, oidc_provider)
    assert location == "http://localhost:3000/?sso=success", location


# ---------------------------------------------------------------------------
# Refus systématiques : state, signature, iss, aud, exp, nonce, échange
# ---------------------------------------------------------------------------


def test_callback_rejects_unknown_state(client, oidc_provider, sso_settings):
    resp = client.get(
        "/api/v1/auth/sso/callback",
        params={"code": "whatever", "state": "state-inconnu"},
        follow_redirects=False,
    )
    assert resp.status_code == 302
    # Les erreurs de connexion sont affichées sur la page de connexion dédiée.
    assert urlparse(resp.headers["location"]).path == "/connexion.html"
    params = dict(parse_qsl(urlparse(resp.headers["location"]).query))
    assert params.get("sso") == "error"
    assert params.get("reason") == "invalid_state"


def test_callback_rejects_bad_signature(client, oidc_provider, sso_settings):
    oidc_provider.use_foreign_signing_key = True  # clé absente des JWKS publiés
    location = _run_sso_flow(client, oidc_provider)
    params = dict(parse_qsl(urlparse(location).query))
    assert params.get("sso") == "error"
    assert params.get("reason") == "invalid_id_token"


@pytest.mark.parametrize(
    "overrides",
    [
        {"iss": "https://evil.example.com"},  # mauvais émetteur
        {"aud": "another-client"},  # mauvaise audience
        {"exp": int(time.time()) - 10},  # token expiré
        {"nonce": "forged-nonce"},  # nonce ne correspondant pas à la requête
    ],
    ids=["wrong_iss", "wrong_aud", "expired", "bad_nonce"],
)
def test_callback_rejects_invalid_claims(client, oidc_provider, sso_settings, overrides):
    oidc_provider.claim_overrides = overrides
    location = _run_sso_flow(client, oidc_provider)
    params = dict(parse_qsl(urlparse(location).query))
    assert params.get("sso") == "error"
    assert params.get("reason") == "invalid_id_token"


def test_callback_rejects_failed_code_exchange(client, oidc_provider, sso_settings):
    oidc_provider.reject_code_verifier = True  # le token endpoint refuse le code
    location = _run_sso_flow(client, oidc_provider)
    params = dict(parse_qsl(urlparse(location).query))
    assert params.get("sso") == "error"
    assert params.get("reason") == "token_exchange_failed"


# ---------------------------------------------------------------------------
# Production : refus de démarrer si SSO activé mais config incomplète
# ---------------------------------------------------------------------------


def _prod_settings(**overrides) -> Settings:
    base = dict(
        app_env="production",
        jwt_secret_key="k" * 32,
        cookie_secure=True,
        pro_client_secret="pro-secret-de-test",
    )
    base.update(overrides)
    return Settings(**base)


def test_production_config_sso_enabled_but_incomplete():
    problems = validate_production_config(_prod_settings(sso_enabled=True))
    assert any("OIDC" in p for p in problems)


def test_production_config_sso_fully_configured():
    settings = _prod_settings(
        sso_enabled=True,
        oidc_issuer="https://issuer.example.com",
        oidc_client_id="cid",
        oidc_client_secret="sec",
        oidc_redirect_uri="https://app.example.com/api/v1/auth/sso/callback",
    )
    assert validate_production_config(settings) == []


def test_production_startup_fails_when_sso_enabled_but_incomplete(monkeypatch):
    from app import main as main_module

    monkeypatch.setattr(main_module, "get_settings", lambda: _prod_settings(sso_enabled=True))
    with pytest.raises(RuntimeError, match="démarrage refusé"):
        main_module.create_app()
