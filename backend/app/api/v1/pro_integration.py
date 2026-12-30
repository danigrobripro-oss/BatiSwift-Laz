from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, get_auth_context
from app.core.config import get_settings
from app.core.errors import AppError
from app.db.session import get_db
from app.models.pro_integration import (
    IdempotencyKey,
    ProAuthorization,
    ProAuthorizationCode,
    ProDelegatedToken,
)
from app.models.tenant import Membership, User
from app.services.audit import log_audit
from app.services.rate_limit import (
    SERVER_AUTH_RATE_LIMIT,
    SERVER_AUTH_RATE_WINDOW_SECONDS,
    enforce_server_auth_rate_limit,
)

router = APIRouter(prefix="/integrations/pro", tags=["Intégration BâtiSwift Pro"])

# Scopes lisibles disponibles pour Pro
AVAILABLE_READ_SCOPES = [
    "projects:read",
    "quotes:read",
    "invoices:read",
    "purchases:read",
    "profitability:read",
    "tasks:read",
    "documents:read",
    "contacts:read",
    "finance:read",
    "dashboard:read",
]

# Scopes d'écriture (nécessitent validation utilisateur owner/admin)
AVAILABLE_WRITE_SCOPES = [
    "projects:write",
    "quotes:write",
    "invoices:write",
    "purchases:write",
    "tasks:write",
    "documents:write",
    "contacts:write",
    "finance:write",
]

ALL_SCOPES = AVAILABLE_READ_SCOPES + AVAILABLE_WRITE_SCOPES

# Durée de vie des codes et tokens
AUTHORIZATION_CODE_TTL_MINUTES = 10
DELEGATED_TOKEN_TTL_HOURS = 1
DELEGATED_REFRESH_TTL_DAYS = 30
IDEMPOTENCY_TTL_HOURS = 24


def _hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _json_list(value: str | list[str]) -> list[str]:
    if isinstance(value, list):
        return value
    try:
        parsed = json.loads(value)
        return parsed if isinstance(parsed, list) else []
    except (json.JSONDecodeError, TypeError):
        return []


def _dump_json_list(items: list[str]) -> str:
    return json.dumps(items, ensure_ascii=False)


class AuthorizeRequest(BaseModel):
    pro_client_id: str = Field(min_length=1, max_length=128)
    scopes: list[str] = Field(default_factory=list)
    company_id: str | None = None


class TokenRequest(BaseModel):
    grant_type: str = Field(pattern="^(authorization_code|refresh_token)$")
    code: str | None = Field(default=None, min_length=1, max_length=256)
    refresh_token: str | None = Field(default=None, min_length=1, max_length=512)
    client_id: str = Field(min_length=1, max_length=128)
    client_secret: str = Field(min_length=1, max_length=256)


class RevokeRequest(BaseModel):
    token_hash: str | None = None
    token_id: str | None = None
    revoke_all: bool = False


class ServerRevokeRequest(BaseModel):
    client_id: str = Field(min_length=1, max_length=128)
    client_secret: str = Field(min_length=1, max_length=256)
    token_hash: str = Field(min_length=1, max_length=256)


def _allowed_pro_client_ids(settings) -> set[str]:
    configured = (
        getattr(settings, "pro_allowed_client_ids", "")
        or getattr(settings, "pro_client_id", "batiswift-pro")
        or "batiswift-pro"
    )
    values = configured.split(",") if isinstance(configured, str) else configured
    allowed = {str(value).strip() for value in values if str(value).strip()}
    return allowed or {"batiswift-pro"}


def _require_allowed_pro_client(settings, client_id: str) -> None:
    if client_id not in _allowed_pro_client_ids(settings):
        raise AppError("INVALID_CLIENT", "Identifiants client invalides.", status_code=401)


# Limitation des appels server-to-server, partagée entre workers : le compteur
# est une ligne en base PostgreSQL (table pro_server_auth_rate_limits),
# incrémentée atomiquement par UPSERT avec expiration de fenêtre. Voir
# app.services.rate_limit. Elle complète la validation du secret et évite une
# amplification de tentatives sur les routes sensibles.
def _enforce_server_auth_rate_limit(db: Session, request: Request, client_id: str) -> None:
    settings = get_settings()
    remote = request.client.host if request.client else "unknown"
    enforce_server_auth_rate_limit(
        db,
        remote,
        client_id,
        limit=getattr(settings, "pro_server_auth_rate_limit", SERVER_AUTH_RATE_LIMIT),
        window_seconds=getattr(
            settings, "pro_server_auth_rate_window_seconds", SERVER_AUTH_RATE_WINDOW_SECONDS
        ),
    )


@router.get("/capabilities")
def pro_capabilities(ctx: AuthContext = Depends(get_auth_context), db: Session = Depends(get_db)) -> dict[str, object]:
    """Retourne les capacités d'intégration Pro pour l'entreprise courante."""
    auth = db.scalar(
        select(ProAuthorization).where(
            ProAuthorization.company_id == ctx.company.id,
            ProAuthorization.status == "active",
        )
    )
    return {
        "company_id": ctx.company.id,
        "autonomous_mode": True,
        "pro_connected": auth is not None,
        "pro_client_id": auth.pro_client_id if auth else None,
        "available_read_scopes": AVAILABLE_READ_SCOPES,
        "available_write_scopes": AVAILABLE_WRITE_SCOPES,
        "granted_scopes": _json_list(auth.scopes) if auth else [],
        "note": (
            "Laz reste 100 % autonome. Pro accède aux données via des jetons délégués "
            "avec scopes limités et expiration."
        ),
    }


@router.post("/authorize", status_code=201)
def authorize_pro(
    payload: AuthorizeRequest,
    ctx: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Autorise Pro à accéder aux données de l'entreprise au nom de l'utilisateur.

    Nécessite que l'utilisateur soit owner ou admin de l'entreprise.
    Un jeton déjà délégué ne peut pas créer une nouvelle délégation.
    """
    _require_allowed_pro_client(get_settings(), payload.pro_client_id)
    if ctx.is_pro_delegated:
        raise AppError(
            "FORBIDDEN",
            "Un jeton délégué Pro ne peut pas autoriser une nouvelle intégration.",
            status_code=403,
        )
    if ctx.membership.role not in ("owner", "admin"):
        raise AppError(
            "FORBIDDEN",
            "Seuls les owners et admins peuvent autoriser l'intégration Pro.",
            status_code=403,
        )

    # Valider les scopes demandés : tout scope inconnu est refusé (400),
    # jamais filtré silencieusement. Une demande vide accorde le défaut
    # minimal (dashboard:read uniquement) — principe de moindre privilège,
    # jamais tous les scopes read d'un coup.
    requested_scopes = list(dict.fromkeys(payload.scopes))
    unknown_scopes = [s for s in requested_scopes if s not in ALL_SCOPES]
    if unknown_scopes:
        raise AppError(
            "INVALID_SCOPE",
            f"Scope(s) inconnu(s) : {', '.join(unknown_scopes)}. "
            f"Scopes disponibles : {', '.join(ALL_SCOPES)}.",
            status_code=400,
        )
    if not requested_scopes:
        requested_scopes = ["dashboard:read"]

    # Générer un code d'autorisation à usage unique
    raw_code = secrets.token_urlsafe(32)
    code_hash = _hash_token(raw_code)
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=AUTHORIZATION_CODE_TTL_MINUTES)

    auth_code = ProAuthorizationCode(
        company_id=ctx.company.id,
        user_id=ctx.user.id,
        pro_client_id=payload.pro_client_id,
        code_hash=code_hash,
        scopes=_dump_json_list(requested_scopes),
        used=False,
        expires_at=expires_at,
    )
    db.add(auth_code)
    db.commit()

    log_audit(
        db, ctx.company.id, ctx.user.id, ctx.user.full_name,
        "pro.authorize", f"Autorisation Pro demandée par {payload.pro_client_id}",
    )
    db.commit()

    return {
        "authorization_code": raw_code,
        "expires_at": expires_at.isoformat(),
        "scopes": requested_scopes,
        "pro_client_id": payload.pro_client_id,
        "company_id": ctx.company.id,
    }


@router.post("/token")
def exchange_token(
    payload: TokenRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Échange un code d'autorisation contre un jeton délégué.

    Le client_secret doit correspondre à la configuration Pro.
    """
    settings = get_settings()
    _require_allowed_pro_client(settings, payload.client_id)
    _enforce_server_auth_rate_limit(db, request, payload.client_id)
    # Aucun secret codé en dur : si PRO_CLIENT_SECRET est absent/vide, l'échange est
    # refusé (503) au lieu d'accepter un secret de développement connu publiquement.
    expected_secret = getattr(settings, "pro_client_secret", None) or ""
    if not expected_secret:
        raise AppError(
            "PRO_NOT_CONFIGURED",
            "Intégration Pro non configurée côté serveur (PRO_CLIENT_SECRET absent).",
            status_code=503,
        )

    if not secrets.compare_digest(payload.client_secret, expected_secret):
        raise AppError("INVALID_CLIENT", "Client secret invalide.", status_code=401)

    now = datetime.now(timezone.utc)
    refresh_ttl_seconds = DELEGATED_REFRESH_TTL_DAYS * 86400

    if payload.grant_type == "refresh_token":
        if not payload.refresh_token:
            raise AppError("INVALID_REFRESH", "Refresh token requis.", status_code=400)
        refresh_hash = _hash_token(payload.refresh_token)
        old_token = db.scalar(
            select(ProDelegatedToken)
            .where(
                ProDelegatedToken.refresh_token_hash == refresh_hash,
                ProDelegatedToken.pro_client_id == payload.client_id,
                ProDelegatedToken.revoked.is_(False),
            )
            .with_for_update()
        )
        if old_token is None or old_token.refresh_expires_at is None:
            raise AppError("INVALID_REFRESH", "Refresh token invalide ou révoqué.", status_code=401)
        if old_token.refresh_expires_at.replace(tzinfo=timezone.utc) <= now:
            old_token.revoked = True
            old_token.refresh_token_hash = None
            old_token.refresh_expires_at = None
            db.commit()
            raise AppError("EXPIRED_REFRESH", "Refresh token expiré.", status_code=401)

        active_auth = db.scalar(
            select(ProAuthorization).where(
                ProAuthorization.company_id == old_token.company_id,
                ProAuthorization.pro_client_id == payload.client_id,
                ProAuthorization.status == "active",
            )
        )
        if active_auth is None:
            old_token.revoked = True
            old_token.refresh_token_hash = None
            old_token.refresh_expires_at = None
            db.commit()
            raise AppError("AUTH_REVOKED", "Autorisation Pro révoquée.", status_code=401)

        membership = db.scalar(
            select(Membership).where(
                Membership.user_id == old_token.user_id,
                Membership.company_id == old_token.company_id,
                Membership.is_active.is_(True),
            )
        )
        if membership is None:
            old_token.revoked = True
            old_token.refresh_token_hash = None
            old_token.refresh_expires_at = None
            db.commit()
            raise AppError("NO_MEMBERSHIP", "L'utilisateur n'a plus accès à cette entreprise.", status_code=403)

        user = db.scalar(
            select(User).where(User.id == old_token.user_id, User.is_active.is_(True))
        )
        if user is None:
            old_token.revoked = True
            old_token.refresh_token_hash = None
            old_token.refresh_expires_at = None
            db.commit()
            raise AppError("USER_DISABLED", "Compte utilisateur désactivé.", status_code=403)

        # Intersection stricte : jamais d'escalade de scopes lors d'un refresh.
        allowed_scopes = set(_json_list(active_auth.scopes))
        scopes = [s for s in _json_list(old_token.scopes) if s in allowed_scopes]
        if not scopes:
            old_token.revoked = True
            old_token.refresh_token_hash = None
            old_token.refresh_expires_at = None
            db.commit()
            raise AppError("NO_SCOPES", "Aucun scope valide restant.", status_code=403)

        # Rotation atomique : l'ancien couple access/refresh devient immédiatement inutilisable.
        old_token.revoked = True
        old_token.refresh_token_hash = None
        old_token.refresh_expires_at = None

        raw_token = secrets.token_urlsafe(48)
        raw_refresh = secrets.token_urlsafe(48)
        delegated = ProDelegatedToken(
            company_id=old_token.company_id,
            user_id=old_token.user_id,
            pro_client_id=payload.client_id,
            token_hash=_hash_token(raw_token),
            refresh_token_hash=_hash_token(raw_refresh),
            scopes=_dump_json_list(scopes),
            revoked=False,
            expires_at=now + timedelta(hours=DELEGATED_TOKEN_TTL_HOURS),
            refresh_expires_at=now + timedelta(seconds=refresh_ttl_seconds),
        )
        db.add(delegated)
        db.commit()

        return {
            "access_token": raw_token,
            "refresh_token": raw_refresh,
            "token_type": "Bearer",
            "expires_in": DELEGATED_TOKEN_TTL_HOURS * 3600,
            "refresh_expires_in": refresh_ttl_seconds,
            "scopes": scopes,
            "company_id": old_token.company_id,
            "user_id": old_token.user_id,
        }

    if not payload.code:
        raise AppError("INVALID_CODE", "Code d'autorisation requis.", status_code=400)

    code_hash = _hash_token(payload.code)
    auth_code = db.scalar(
        select(ProAuthorizationCode).where(
            ProAuthorizationCode.code_hash == code_hash,
            ProAuthorizationCode.pro_client_id == payload.client_id,
            ProAuthorizationCode.used.is_(False),
        )
    )
    if auth_code is None:
        raise AppError("INVALID_CODE", "Code d'autorisation invalide ou déjà utilisé.", status_code=400)

    if auth_code.expires_at.replace(tzinfo=timezone.utc) < now:
        raise AppError("EXPIRED_CODE", "Code d'autorisation expiré.", status_code=400)

    # Vérifier que l'utilisateur a toujours une membership active
    membership = db.scalar(
        select(Membership).where(
            Membership.user_id == auth_code.user_id,
            Membership.company_id == auth_code.company_id,
            Membership.is_active.is_(True),
        )
    )
    if membership is None:
        raise AppError("NO_MEMBERSHIP", "L'utilisateur n'a plus accès à cette entreprise.", status_code=403)

    # Marquer le code comme utilisé
    auth_code.used = True

    # Créer le jeton délégué + son refresh token rotatif (hashés SHA-256 uniquement)
    raw_token = secrets.token_urlsafe(48)
    raw_refresh = secrets.token_urlsafe(48)
    scopes = _json_list(auth_code.scopes)
    expires_at = now + timedelta(hours=DELEGATED_TOKEN_TTL_HOURS)
    refresh_expires_at = now + timedelta(seconds=refresh_ttl_seconds)

    delegated = ProDelegatedToken(
        company_id=auth_code.company_id,
        user_id=auth_code.user_id,
        pro_client_id=payload.client_id,
        token_hash=_hash_token(raw_token),
        refresh_token_hash=_hash_token(raw_refresh),
        scopes=_dump_json_list(scopes),
        revoked=False,
        expires_at=expires_at,
        refresh_expires_at=refresh_expires_at,
    )
    db.add(delegated)

    # Créer ou mettre à jour l'autorisation persistante
    existing_auth = db.scalar(
        select(ProAuthorization).where(
            ProAuthorization.company_id == auth_code.company_id,
            ProAuthorization.pro_client_id == payload.client_id,
        )
    )
    if existing_auth:
        existing_auth.scopes = _dump_json_list(scopes)
        existing_auth.status = "active"
        existing_auth.revoked_at = None
        existing_auth.user_id = auth_code.user_id
    else:
        db.add(ProAuthorization(
            company_id=auth_code.company_id,
            user_id=auth_code.user_id,
            pro_client_id=payload.client_id,
            scopes=_dump_json_list(scopes),
            status="active",
            created_by_user_id=auth_code.user_id,
        ))

    db.commit()

    return {
        "access_token": raw_token,
        "refresh_token": raw_refresh,
        "token_type": "Bearer",
        "expires_in": DELEGATED_TOKEN_TTL_HOURS * 3600,
        "refresh_expires_in": refresh_ttl_seconds,
        "scopes": scopes,
        "company_id": auth_code.company_id,
        "user_id": auth_code.user_id,
    }


@router.post("/server/revoke")
def revoke_pro_server(
    payload: ServerRevokeRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, int]:
    """Révoque un jeton délégué via les identifiants serveur Pro.

    Aucun JWT utilisateur ni jeton délégué n'est utilisé comme authentification.
    La company est celle du jeton, lui-même rattaché au client par
    ``pro_client_id`` ; aucun ``company_id`` n'est accepté de l'appelant.
    """
    settings = get_settings()
    expected_secret = getattr(settings, "pro_client_secret", None) or ""
    if not expected_secret:
        raise AppError(
            "PRO_NOT_CONFIGURED",
            "Intégration Pro non configurée côté serveur.",
            status_code=503,
        )
    _require_allowed_pro_client(settings, payload.client_id)
    _enforce_server_auth_rate_limit(db, request, payload.client_id)
    if not secrets.compare_digest(payload.client_secret, expected_secret):
        raise AppError("INVALID_CLIENT", "Identifiants client invalides.", status_code=401)

    token = db.scalar(
        select(ProDelegatedToken).where(
            ProDelegatedToken.token_hash == payload.token_hash,
            ProDelegatedToken.pro_client_id == payload.client_id,
        )
    )
    if token is None or token.revoked:
        return {"revoked": 0}
    token.revoked = True
    token.refresh_token_hash = None
    token.refresh_expires_at = None
    db.commit()
    return {"revoked": 1}


@router.post("/revoke")
def revoke_pro(
    payload: RevokeRequest,
    ctx: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Révoque une autorisation Pro pour l'entreprise."""
    if ctx.is_pro_delegated:
        raise AppError(
            "FORBIDDEN",
            "Un jeton délégué Pro ne peut pas révoquer une intégration.",
            status_code=403,
        )
    if ctx.membership.role not in ("owner", "admin"):
        raise AppError(
            "FORBIDDEN",
            "Seuls les owners et admins peuvent révoquer l'intégration Pro.",
            status_code=403,
        )

    if payload.revoke_all:
        auths = db.scalars(
            select(ProAuthorization).where(
                ProAuthorization.company_id == ctx.company.id,
                ProAuthorization.status == "active",
            )
        ).all()
        for auth in auths:
            auth.status = "revoked"
            auth.revoked_at = datetime.now(timezone.utc)
        tokens = db.scalars(
            select(ProDelegatedToken).where(
                ProDelegatedToken.company_id == ctx.company.id,
                ProDelegatedToken.revoked.is_(False),
            )
        ).all()
        for token in tokens:
            token.revoked = True
            token.refresh_token_hash = None
            token.refresh_expires_at = None
        db.commit()
        return {"revoked": len(auths), "revoke_all": True}

    if payload.token_id:
        # Révocation par identifiant de jeton (interface Laz) : le jeton brut
        # n'est jamais connu de Laz, seul son identifiant interne est exposé.
        token = db.scalar(
            select(ProDelegatedToken).where(
                ProDelegatedToken.id == payload.token_id,
                ProDelegatedToken.company_id == ctx.company.id,
            )
        )
        if token is None or token.revoked:
            raise AppError("NOT_FOUND", "Jeton introuvable.", status_code=404)
        token.revoked = True
        token.refresh_token_hash = None
        token.refresh_expires_at = None
        db.commit()
        return {"revoked": 1, "token_id": token.id}

    if payload.token_hash:
        token_hash = _hash_token(payload.token_hash)
        token = db.scalar(
            select(ProDelegatedToken).where(
                ProDelegatedToken.token_hash == token_hash,
                ProDelegatedToken.company_id == ctx.company.id,
            )
        )
        if token:
            token.revoked = True
            token.refresh_token_hash = None
            token.refresh_expires_at = None
            db.commit()
            return {"revoked": 1, "token_id": token.id}
        raise AppError("NOT_FOUND", "Jeton introuvable.", status_code=404)

    raise AppError("INVALID_REQUEST", "Specifiez token_hash ou revoke_all=true.", status_code=400)


@router.get("/status")
def pro_status(ctx: AuthContext = Depends(get_auth_context), db: Session = Depends(get_db)) -> dict[str, object]:
    """Retourne le statut des autorisations Pro actives pour l'entreprise."""
    auths = db.scalars(
        select(ProAuthorization).where(
            ProAuthorization.company_id == ctx.company.id,
        )
    ).all()
    tokens = db.scalars(
        select(ProDelegatedToken)
        .where(ProDelegatedToken.company_id == ctx.company.id)
        .order_by(ProDelegatedToken.created_at.desc())
    ).all()
    return {
        "company_id": ctx.company.id,
        "authorizations": [
            {
                "id": a.id,
                "pro_client_id": a.pro_client_id,
                "scopes": _json_list(a.scopes),
                "status": a.status,
                "created_at": a.created_at.isoformat() if a.created_at else None,
                "revoked_at": a.revoked_at.isoformat() if a.revoked_at else None,
            }
            for a in auths
        ],
        # Jetons délégués émis à Pro : identifiants internes uniquement.
        # Aucun hash ni jeton brut n'est jamais exposé (aucun secret).
        "delegated_tokens": [
            {
                "id": t.id,
                "pro_client_id": t.pro_client_id,
                "scopes": _json_list(t.scopes),
                "revoked": t.revoked,
                "created_at": t.created_at.isoformat() if t.created_at else None,
                "expires_at": t.expires_at.isoformat() if t.expires_at else None,
            }
            for t in tokens
        ],
    }


# ---------------------------------------------------------------------------
# Dépendance pour vérifier un jeton délégué Pro
# ---------------------------------------------------------------------------

def get_pro_delegated_context(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Vérifie un jeton délégué Pro et retourne le contexte.

    À utiliser sur les routes Laz qui doivent accepter les appels Pro.
    """
    if not authorization or not authorization.startswith("Bearer "):
        raise AppError("UNAUTHORIZED", "Jeton délégué requis.", status_code=401)

    raw_token = authorization[7:].strip()
    token_hash = _hash_token(raw_token)
    delegated = db.scalar(
        select(ProDelegatedToken).where(
            ProDelegatedToken.token_hash == token_hash,
            ProDelegatedToken.revoked.is_(False),
        )
    )
    if delegated is None:
        raise AppError("INVALID_TOKEN", "Jeton délégué invalide.", status_code=401)

    now = datetime.now(timezone.utc)
    if delegated.expires_at.replace(tzinfo=timezone.utc) < now:
        raise AppError("EXPIRED_TOKEN", "Jeton délégué expiré.", status_code=401)

    # Vérifier que la membership est toujours active
    membership = db.scalar(
        select(Membership).where(
            Membership.user_id == delegated.user_id,
            Membership.company_id == delegated.company_id,
            Membership.is_active.is_(True),
        )
    )
    if membership is None:
        raise AppError("NO_MEMBERSHIP", "L'utilisateur n'a plus accès à cette entreprise.", status_code=403)

    user = db.get(User, delegated.user_id)
    if user is None or not user.is_active:
        raise AppError("UNAUTHORIZED", "Utilisateur inactif.", status_code=401)

    return {
        "user": user,
        "company_id": delegated.company_id,
        "user_id": delegated.user_id,
        "role": membership.role,
        "scopes": _json_list(delegated.scopes),
        "is_pro_delegated": True,
    }


def require_pro_scope(scope: str):
    """Decorator pour exiger un scope spécifique sur un jeton délégué Pro."""
    def _dep(ctx: dict = Depends(get_pro_delegated_context)) -> dict:
        scopes = ctx.get("scopes", [])
        if scope not in scopes and "admin" not in scopes:
            raise AppError(
                "FORBIDDEN",
                f"Scope requis : {scope}.",
                status_code=403,
            )
        return ctx
    return _dep


# ---------------------------------------------------------------------------
# Idempotency
# ---------------------------------------------------------------------------

def check_idempotency(
    db: Session,
    key: str,
    endpoint: str,
    user_id: str,
    company_id: str,
    request_body: dict,
) -> IdempotencyKey | None:
    """Vérifie si une clé d'idempotence a déjà été utilisée.

    Retourne l'entrée existante si la requête est identique, None sinon.
    """
    request_hash = hashlib.sha256(
        json.dumps(request_body, sort_keys=True).encode("utf-8")
    ).hexdigest()

    existing = db.get(IdempotencyKey, key)
    if existing is None:
        return None

    now = datetime.now(timezone.utc)
    if existing.expires_at.replace(tzinfo=timezone.utc) < now:
        db.delete(existing)
        db.commit()
        return None

    if existing.endpoint != endpoint or existing.request_hash != request_hash:
        raise AppError(
            "IDEMPOTENCY_CONFLICT",
            "Clé d'idempotence utilisée avec une requête différente.",
            status_code=409,
        )

    return existing


def store_idempotency(
    db: Session,
    key: str,
    endpoint: str,
    user_id: str,
    company_id: str,
    request_body: dict,
    response_status: int,
    response_body: dict,
) -> None:
    """Stocke le résultat d'une opération pour idempotence."""
    request_hash = hashlib.sha256(
        json.dumps(request_body, sort_keys=True).encode("utf-8")
    ).hexdigest()
    expires_at = datetime.now(timezone.utc) + timedelta(hours=IDEMPOTENCY_TTL_HOURS)

    entry = IdempotencyKey(
        key=key,
        endpoint=endpoint,
        user_id=user_id,
        company_id=company_id,
        request_hash=request_hash,
        response_status=response_status,
        response_body=json.dumps(response_body, ensure_ascii=False),
        created_at=datetime.now(timezone.utc),
        expires_at=expires_at,
    )
    db.add(entry)
    db.commit()
