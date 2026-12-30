"""SSO OIDC vers l'identité centrale BâtiSwift (authorization code flow + PKCE S256).

Sécurité :
- la signature de l'ID token est validée contre les JWKS de l'issuer configuré,
  avec vérification stricte de iss, aud, exp, iat et nonce (refus systématique
  si un claim est invalide) ;
- la liaison de comptes ne se fait JAMAIS sur le seul e-mail :
  * un User avec ecosystem_subject == sub OIDC -> connexion directe ;
  * un e-mail correspondant à un User EXISTANT sans ecosystem_subject ->
    « pending link » nécessitant une CONFIRMATION EXPLICITE via
    POST /auth/sso/link/confirm avec une session Laz authentifiée ;
  * sinon -> création d'un User Laz rattaché au sub OIDC, sans mot de passe
    local utilisable (mot de passe aléatoire inconnu de quiconque).
- aucun mot de passe n'est synchronisé et aucun secret JWT n'est partagé.
- après une connexion SSO aboutie, un compte sans AUCUNE membership se voit
  créer automatiquement l'espace « Mon entreprise » (Membership owner) avant de
  démarrer la session Laz classique (redirection sso=success).

Les transactions OIDC (state/nonce/verifier PKCE) et les pending links sont
persistés en base (table sso_temp_entries, clés hashées SHA-256) afin de
rester cohérents entre plusieurs workers et après redémarrage, sans Redis.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
import jwt
from fastapi import APIRouter, Depends
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, get_auth_context
from app.api.v1.auth import _membership_summaries, _set_refresh_cookie
from app.core.config import Settings, get_settings
from app.core.errors import AppError
from app.core.permissions import RoleName
from app.core.security import create_access_token, create_refresh_token_pair, hash_password
from app.db.session import get_db
from app.models.tenant import Company, Membership, RefreshSession, SsoTempEntry, User
from app.schemas.auth import TokenResponse, UserSummary
from app.schemas.common import MessageResponse

router = APIRouter(prefix="/auth/sso", tags=["SSO BâtiSwift"])

_TX_TTL_SECONDS = 600.0        # state/nonce/verifier PKCE : 10 min
_PENDING_LINK_TTL_SECONDS = 1800.0  # pending link : 30 min
_METADATA_TTL_SECONDS = 600.0  # cache découverte OIDC / JWKS


class _TtlCache:
    """Cache serveur en mémoire thread-safe à TTL (usage unique possible)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: dict[str, tuple[float, dict]] = {}

    def put(self, key: str, value: dict, ttl: float) -> None:
        with self._lock:
            self._entries[key] = (time.monotonic() + ttl, value)

    def get(self, key: str, *, pop: bool = False) -> dict | None:
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            expires_at, value = entry
            if expires_at < time.monotonic():
                del self._entries[key]
                return None
            if pop:
                del self._entries[key]
            return value

    def delete(self, key: str) -> None:
        with self._lock:
            self._entries.pop(key, None)


def _temp_key_hash(kind: str, raw_key: str) -> str:
    return hashlib.sha256(f"{kind}:{raw_key}".encode("utf-8")).hexdigest()


def _purge_expired_temp_entries(db: Session, now: datetime) -> None:
    db.execute(delete(SsoTempEntry).where(SsoTempEntry.expires_at < now))


def _store_temp_entry(db: Session, kind: str, raw_key: str, payload: dict, ttl_seconds: float) -> None:
    now = datetime.now(timezone.utc)
    _purge_expired_temp_entries(db, now)
    key_hash = _temp_key_hash(kind, raw_key)
    db.execute(delete(SsoTempEntry).where(SsoTempEntry.key_hash == key_hash))
    db.add(SsoTempEntry(
        key_hash=key_hash,
        kind=kind,
        payload_json=json.dumps(payload),
        expires_at=now + timedelta(seconds=ttl_seconds),
    ))
    db.commit()


def _get_temp_entry(db: Session, kind: str, raw_key: str, *, pop: bool = False) -> dict | None:
    if not raw_key:
        return None
    now = datetime.now(timezone.utc)
    key_hash = _temp_key_hash(kind, raw_key)
    entry = db.scalar(
        select(SsoTempEntry).where(
            SsoTempEntry.key_hash == key_hash,
            SsoTempEntry.kind == kind,
        )
    )
    if entry is None:
        return None
    expires_at = entry.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at < now:
        db.execute(delete(SsoTempEntry).where(SsoTempEntry.key_hash == key_hash))
        db.commit()
        return None
    payload = json.loads(entry.payload_json)
    if pop:
        # Consommation atomique à usage unique (anti-rejeu multi-workers).
        result = db.execute(
            delete(SsoTempEntry).where(
                SsoTempEntry.key_hash == key_hash,
                SsoTempEntry.kind == kind,
            )
        )
        db.commit()
        if result.rowcount != 1:
            return None
    return payload


def _delete_temp_entry(db: Session, kind: str, raw_key: str) -> None:
    if not raw_key:
        return
    db.execute(
        delete(SsoTempEntry).where(
            SsoTempEntry.key_hash == _temp_key_hash(kind, raw_key),
            SsoTempEntry.kind == kind,
        )
    )
    db.commit()


class OidcClientError(Exception):
    """Erreur de communication ou de validation avec le fournisseur OIDC."""


def _pkce_s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


class OidcClient:
    """Client OIDC serveur-à-serveur : découverte, JWKS, échange de code, validation."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._metadata: dict | None = None
        self._metadata_at = 0.0
        self._jwks: dict | None = None
        self._jwks_at = 0.0

    def metadata(self) -> dict:
        if self._metadata is None or time.monotonic() - self._metadata_at > _METADATA_TTL_SECONDS:
            url = self._settings.oidc_issuer.rstrip("/") + "/.well-known/openid-configuration"
            try:
                response = httpx.get(url, timeout=10.0)
                response.raise_for_status()
            except (httpx.HTTPError, ValueError) as exc:
                raise OidcClientError("Découverte OIDC impossible auprès de l'issuer configuré.") from exc
            self._metadata = response.json()
            self._metadata_at = time.monotonic()
        return self._metadata

    def jwks(self) -> dict:
        if self._jwks is None or time.monotonic() - self._jwks_at > _METADATA_TTL_SECONDS:
            jwks_uri = self.metadata().get("jwks_uri")
            if not jwks_uri:
                raise OidcClientError("Le fournisseur OIDC ne publie pas de jwks_uri.")
            try:
                response = httpx.get(jwks_uri, timeout=10.0)
                response.raise_for_status()
            except (httpx.HTTPError, ValueError) as exc:
                raise OidcClientError("JWKS inaccessible auprès de l'issuer configuré.") from exc
            self._jwks = response.json()
            self._jwks_at = time.monotonic()
        return self._jwks

    def exchange_code(self, code: str, code_verifier: str) -> dict:
        metadata = self.metadata()
        token_endpoint = metadata.get("token_endpoint")
        if not token_endpoint:
            raise OidcClientError("Le fournisseur OIDC ne publie pas de token_endpoint.")
        data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self._settings.oidc_redirect_uri,
            "client_id": self._settings.oidc_client_id,
            "client_secret": self._settings.oidc_client_secret,
            "code_verifier": code_verifier,
        }
        try:
            response = httpx.post(token_endpoint, data=data, timeout=10.0)
        except httpx.HTTPError as exc:
            raise OidcClientError("Échange de code impossible (réseau).") from exc
        if response.status_code != 200:
            raise OidcClientError("Échange de code refusé par le fournisseur OIDC.")
        try:
            payload = response.json()
        except ValueError as exc:
            raise OidcClientError("Réponse du token endpoint illisible.") from exc
        if not isinstance(payload.get("id_token"), str):
            raise OidcClientError("Réponse du fournisseur sans id_token.")
        return payload

    def validate_id_token(self, id_token: str, expected_nonce: str) -> dict:
        """Validation STRICTE de l'ID token : signature JWKS + iss/aud/exp/iat/nonce."""
        try:
            header = jwt.get_unverified_header(id_token)
        except jwt.PyJWTError as exc:
            raise OidcClientError("ID token illisible.") from exc

        key_data = next(
            (k for k in self.jwks().get("keys", []) if k.get("kid") == header.get("kid")),
            None,
        )
        if key_data is None:
            raise OidcClientError("Clé de signature inconnue (kid absent des JWKS de l'issuer).")

        issuer = self._settings.oidc_issuer.rstrip("/")
        try:
            claims = jwt.decode(
                id_token,
                jwt.algorithms.RSAAlgorithm.from_jwk(key_data),
                algorithms=["RS256"],
                audience=self._settings.oidc_client_id,
                issuer=(issuer, f"{issuer}/"),
                options={"require": ["exp", "iat", "aud", "iss", "sub", "nonce"]},
            )
        except jwt.PyJWTError as exc:
            # Signature invalide, iss/aud incorrects, exp/iat manquants ou expirés.
            raise OidcClientError("ID token invalide (signature, iss, aud, exp ou iat).") from exc

        nonce = claims.get("nonce")
        if not isinstance(nonce, str) or not hmac.compare_digest(nonce, expected_nonce):
            raise OidcClientError("Nonce invalide.")
        return claims


def _require_sso(settings: Settings) -> None:
    if not settings.sso_active:
        raise AppError(
            "SSO_NOT_CONFIGURED",
            "Le SSO OIDC BâtiSwift n'est pas configuré sur ce serveur.",
            status_code=503,
        )


def _redirect_app(settings: Settings, **params: str) -> RedirectResponse:
    base = settings.app_base_url.rstrip("/")
    return RedirectResponse(f"{base}/?{urlencode(params)}", status_code=302)


def _redirect_error(settings: Settings, reason: str) -> RedirectResponse:
    # Les erreurs de connexion sont affichées sur la page de connexion dédiée,
    # avec un message explicite et un nouveau bouton « Se connecter avec BâtiSwift ».
    base = settings.app_base_url.rstrip("/")
    query = urlencode({"sso": "error", "reason": reason})
    return RedirectResponse(f"{base}/connexion.html?{query}", status_code=302)


def _ensure_default_workspace(db: Session, user: User) -> None:
    """Crée l'espace entreprise par défaut si l'utilisateur n'a AUCUNE membership.

    « Mon entreprise » + Membership owner pour cet utilisateur, pour qu'une
    connexion SSO aboutissant à un compte sans workspace démarre quand même une
    session Laz classique au lieu de s'arrêter sur no_workspace. L'utilisateur
    pourra renommer son entreprise via PATCH /companies/current. Ne touche pas
    aux workspace existants (même inactifs) : si l'utilisateur a déjà des
    memberships, aucune nouvelle entreprise n'est créée (fallback no_workspace
    conservé), et la nouvelle entreprise n'appartient qu'à CET utilisateur —
    aucun rattachement à une entreprise existante, même si l'e-mail correspond
    à un autre compte.

    Concurrence (deux connexions SSO simultanées du même compte) : la création
    est sérialisée par un VERROU DE LA LIGNE User (SELECT … FOR UPDATE,
    PostgreSQL) pris DANS LA MÊME transaction, avec re-vérification des
    memberships SOUS le verrou. La seconde transaction attend le verrou, puis
    revérifie : si la première a déjà créé l'espace (et commité), elle ne crée
    rien — aucun doublon possible. Une contrainte d'unicité en base serait
    inappropriée (un utilisateur peut légitimement avoir plusieurs memberships
    entre plusieurs entreprises) : le verrou de ligne suffit donc, sans
    migration. Sans effet sur SQLite (FOR UPDATE ignoré — tests séquentiels).
    """
    db.scalar(select(User).where(User.id == user.id).with_for_update())
    existing = db.scalar(select(Membership.id).where(Membership.user_id == user.id))
    if existing is not None:
        return
    company = Company(
        name="Mon entreprise",
        email=user.email,
        language="fr",
        currency="EUR",
        doc_template={"accent": "#7138D5", "footer": ""},
        role_permissions={},
    )
    db.add(company)
    db.flush()
    db.add(
        Membership(
            company_id=company.id,
            user_id=user.id,
            role=RoleName.OWNER.value,
            hourly_rate=45,
            is_active=True,
        )
    )
    # Sessions en autoflush=False : la membership doit être visible par la
    # requête de _start_laz_session qui suit immédiatement.
    db.flush()


def _start_laz_session(db: Session, response, user: User):
    """Établi une session Laz classique (access JWT + refresh cookie httpOnly).

    Retourne le TokenResponse équivalent, ou None si l'utilisateur n'a aucun
    espace entreprise ACTIF (memberships toutes inactives — le workspace par
    défaut est normalement créé en amont par _ensure_default_workspace).
    """
    memberships = _membership_summaries(db, user.id)
    if not memberships:
        return None
    active = memberships[0]

    raw_refresh, token_hash, exp = create_refresh_token_pair()
    db.add(
        RefreshSession(
            user_id=user.id,
            company_id=active.company_id,
            token_hash=token_hash,
            revoked=False,
            expires_at=exp,
        )
    )
    db.commit()

    access_token = create_access_token(user.id, active.company_id, active.role)
    _set_refresh_cookie(response, raw_refresh)
    return TokenResponse(
        access_token=access_token,
        user=UserSummary.model_validate(user),
        active_membership=active,
        memberships=memberships,
    )


@router.get("/login")
def sso_login(db: Session = Depends(get_db)) -> RedirectResponse:
    """Redirection vers l'émetteur OIDC (authorization code + PKCE S256)."""
    settings = get_settings()
    _require_sso(settings)
    client = OidcClient(settings)
    try:
        metadata = client.metadata()
    except OidcClientError as exc:
        raise AppError("OIDC_DISCOVERY_FAILED", str(exc), status_code=502) from exc
    endpoint = metadata.get("authorization_endpoint")
    if not endpoint:
        raise AppError(
            "OIDC_DISCOVERY_FAILED",
            "Le fournisseur OIDC ne publie pas d'authorization_endpoint.",
            status_code=502,
        )

    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    code_verifier = secrets.token_urlsafe(64)
    _store_temp_entry(
        db,
        "tx",
        state,
        {"nonce": nonce, "code_verifier": code_verifier},
        _TX_TTL_SECONDS,
    )
    params = {
        "response_type": "code",
        "client_id": settings.oidc_client_id,
        "redirect_uri": settings.oidc_redirect_uri,
        "scope": settings.oidc_scopes,
        "state": state,
        "nonce": nonce,
        "code_challenge": _pkce_s256(code_verifier),
        "code_challenge_method": "S256",
    }
    return RedirectResponse(f"{endpoint}?{urlencode(params)}", status_code=302)


@router.get("/callback")
def sso_callback(
    code: str = "",
    state: str = "",
    db: Session = Depends(get_db),
) -> RedirectResponse:
    """Callback OIDC : échange du code, validation stricte de l'ID token, liaison."""
    settings = get_settings()
    _require_sso(settings)

    # state à usage unique : il prouve que le callback correspond à une requête
    # /login émise par CE serveur (protection CSRF du flow).
    tx = _get_temp_entry(db, "tx", state, pop=True)
    if tx is None or not code:
        return _redirect_error(settings, "invalid_state")

    client = OidcClient(settings)
    try:
        tokens = client.exchange_code(code, tx["code_verifier"])
    except OidcClientError:
        return _redirect_error(settings, "token_exchange_failed")
    try:
        claims = client.validate_id_token(tokens["id_token"], tx["nonce"])
    except OidcClientError:
        return _redirect_error(settings, "invalid_id_token")

    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub:
        return _redirect_error(settings, "invalid_id_token")
    email = str(claims.get("email") or "").strip().lower()

    # 1) Identité déjà liée : connexion directe.
    user = db.scalar(select(User).where(User.ecosystem_subject == sub))
    if user is not None:
        if not user.is_active:
            return _redirect_error(settings, "account_disabled")
        # Compte lié sans workspace : création de l'espace par défaut pour ne
        # pas laisser l'utilisateur sans session.
        _ensure_default_workspace(db, user)
        redirect = _redirect_app(settings, sso="success")
        session = _start_laz_session(db, redirect, user)
        if session is None:
            # Memberships existantes mais toutes inactives : pas de workspace actif.
            return _redirect_app(settings, sso="no_workspace")
        return redirect

    if email and claims.get("email_verified") is not True:
        return _redirect_error(settings, "email_not_verified")

    # 2) E-mail correspondant à un compte Laz EXISTANT : AUCUNE liaison
    # automatique. Pending link + confirmation explicite obligatoire.
    # L'e-mail n'est utilisé (liaison ou création) que s'il est VÉRIFIÉ par
    # le fournisseur, de façon cohérente avec le flux BâtiSwift central.
    # La connexion directe par sub (cas 1) ci-dessus n'en dépend pas.
    if email:
        existing = db.scalar(select(User).where(User.email == email))
        if existing is not None:
            if existing.ecosystem_subject:
                # Déjà lié à UNE AUTRE identité : jamais de ré-liaison automatique.
                return _redirect_error(settings, "account_conflict")
            link_token = secrets.token_urlsafe(32)
            _store_temp_entry(
                db,
                "link",
                link_token,
                {"sub": sub, "email": email},
                _PENDING_LINK_TTL_SECONDS,
            )
            return _redirect_app(settings, sso="link_required", link=link_token)

    # 3) Nouvelle identité : création d'un User rattaché au sub OIDC.
    if not email:
        # Sans e-mail certifié par le fournisseur, aucune création possible
        # (l'e-mail Laz est unique et obligatoire).
        return _redirect_error(settings, "email_missing")
    user = User(
        email=email,
        full_name=str(claims.get("name") or email).strip()[:200],
        # Mot de passe aléatoire inconnu de quiconque : pas de login local possible.
        password_hash=hash_password(secrets.token_urlsafe(48)),
        is_active=True,
        ecosystem_subject=sub,
    )
    db.add(user)
    db.flush()
    # Nouvel utilisateur SSO : espace entreprise par défaut puis session immédiate.
    _ensure_default_workspace(db, user)
    redirect = _redirect_app(settings, sso="success")
    session = _start_laz_session(db, redirect, user)
    if session is None:
        return _redirect_app(settings, sso="no_workspace")
    return redirect


class SsoLinkConfirmRequest(BaseModel):
    token: str = Field(min_length=8, max_length=256)


@router.post("/link/confirm", response_model=MessageResponse)
def sso_link_confirm(
    payload: SsoLinkConfirmRequest,
    ctx: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> MessageResponse:
    """Confirmation EXPLICITE de la liaison d'identité BâtiSwift.

    Exige une session Laz authentifiée (Bearer) ET que le compte connecté porte
    le MÊME e-mail que l'identité OIDC en attente : la liaison ne peut pas être
    déclenchée sur le seul e-mail, l'utilisateur doit prouver la possession de
    son compte Laz (mot de passe) pour la confirmer.
    """
    settings = get_settings()
    _require_sso(settings)

    pending = _get_temp_entry(db, "link", payload.token)
    if pending is None:
        raise AppError(
            "INVALID_LINK",
            "Lien de confirmation invalide ou expiré. Relancez la connexion BâtiSwift.",
            status_code=400,
        )

    user = ctx.user
    if user.email.strip().lower() != pending["email"]:
        raise AppError(
            "LINK_EMAIL_MISMATCH",
            "Le compte Laz connecté ne correspond pas à l'identité BâtiSwift en attente.",
            status_code=403,
        )
    if user.ecosystem_subject:
        _delete_temp_entry(db, "link", payload.token)
        raise AppError(
            "ALREADY_LINKED",
            "Ce compte Laz est déjà lié à une identité BâtiSwift.",
            status_code=409,
        )

    user.ecosystem_subject = pending["sub"]
    _delete_temp_entry(db, "link", payload.token)
    db.commit()
    return MessageResponse(message="Identité BâtiSwift liée à votre compte Laz.")
