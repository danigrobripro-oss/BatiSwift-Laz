from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Cookie, Depends, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, get_auth_context
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.permissions import DEFAULT_ROLE_PERMISSIONS, PERMISSION_MODULES, RoleName
from app.core.security import (
    create_access_token,
    create_refresh_token_pair,
    hash_password,
    hash_token,
    verify_password,
)
from app.db.session import get_db
from app.models.tenant import Company, Membership, RefreshSession, User
from app.schemas.auth import (
    LoginRequest,
    MeResponse,
    MembershipSummary,
    RegisterRequest,
    TokenResponse,
    UserSummary,
)
from app.schemas.common import MessageResponse
from app.services.audit import log_audit
from app.services.entitlements import get_subscription_access

router = APIRouter(prefix="/auth", tags=["Authentification"])

REFRESH_COOKIE_NAME = "bsw_refresh"


def _set_refresh_cookie(response: Response, raw_token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=raw_token,
        httponly=True,
        # Invariant de sécurité : un cookie de refresh jamais non Secure en production,
        # même si la validation de configuration au démarrage a été contournée.
        secure=settings.cookie_secure or settings.is_production,
        samesite="lax",
        max_age=settings.refresh_token_expire_days * 86400,
        path=f"{settings.api_v1_prefix}/auth",
    )


def _membership_summaries(db: Session, user_id: str) -> list[MembershipSummary]:
    rows = db.execute(
        select(Membership, Company.name)
        .join(Company, Company.id == Membership.company_id)
        .where(Membership.user_id == user_id, Membership.is_active.is_(True))
    ).all()
    return [
        MembershipSummary(
            id=m.id,
            company_id=m.company_id,
            company_name=cname,
            role=m.role,
            hourly_rate=float(m.hourly_rate),
            is_active=m.is_active,
        )
        for m, cname in rows
    ]


def _effective_permissions(company: Company, role: str) -> dict[str, list[str]]:
    if role == RoleName.OWNER.value:
        return {m: sorted(DEFAULT_ROLE_PERMISSIONS[RoleName.OWNER.value][m]) for m in PERMISSION_MODULES}
    custom = company.role_permissions.get(role) if isinstance(company.role_permissions, dict) else None
    result: dict[str, list[str]] = {}
    for module in PERMISSION_MODULES:
        if isinstance(custom, dict) and module in custom:
            result[module] = sorted(set(custom[module]))
        else:
            result[module] = sorted(DEFAULT_ROLE_PERMISSIONS.get(role, {}).get(module, set()))
    return result


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def register(payload: RegisterRequest, response: Response, db: Session = Depends(get_db)) -> TokenResponse:
    settings = get_settings()
    if settings.is_production:
        # Aucune création de compte indépendante en production : l'identité
        # centralisée BâtiSwift est la seule porte d'entrée.
        raise AppError(
            "REGISTRATION_DISABLED",
            "La création de compte indépendant est désactivée. Utilisez « Se connecter avec BâtiSwift ».",
            status_code=403,
        )
    email_norm = payload.email.strip().lower()
    if db.scalar(select(User.id).where(User.email == email_norm)):
        raise AppError("EMAIL_ALREADY_EXISTS", "Un compte existe déjà avec cet e-mail.", status_code=409)

    company = Company(
        name=payload.company_name.strip(),
        trade=payload.trade.strip(),
        email=email_norm,
        language=payload.language,
        currency=payload.currency,
        doc_template={"accent": "#7138D5", "footer": ""},
        role_permissions={},
    )
    db.add(company)
    db.flush()

    user = User(
        email=email_norm,
        full_name=payload.full_name.strip(),
        password_hash=hash_password(payload.password),
        is_active=True,
    )
    db.add(user)
    db.flush()

    membership = Membership(
        company_id=company.id,
        user_id=user.id,
        role=RoleName.OWNER.value,
        hourly_rate=45,
        is_active=True,
    )
    db.add(membership)

    raw_refresh, token_hash, exp = create_refresh_token_pair()
    db.add(
        RefreshSession(
            user_id=user.id,
            company_id=company.id,
            token_hash=token_hash,
            revoked=False,
            expires_at=exp,
        )
    )
    log_audit(db, company.id, user.id, user.full_name, "auth.register", "Création du compte entreprise")
    db.commit()

    access_token = create_access_token(user.id, company.id, membership.role)
    _set_refresh_cookie(response, raw_refresh)
    memberships = _membership_summaries(db, user.id)
    active = next(m for m in memberships if m.company_id == company.id)
    return TokenResponse(
        access_token=access_token,
        user=UserSummary.model_validate(user),
        active_membership=active,
        memberships=memberships,
    )


@router.post("/login", response_model=TokenResponse)
def login(payload: LoginRequest, response: Response, db: Session = Depends(get_db)) -> TokenResponse:
    email_norm = payload.email.strip().lower()
    user = db.scalar(select(User).where(User.email == email_norm))
    if user is None or not user.is_active or not verify_password(payload.password, user.password_hash):
        raise AppError("INVALID_CREDENTIALS", "Identifiants incorrects.", status_code=status.HTTP_401_UNAUTHORIZED)

    memberships = _membership_summaries(db, user.id)
    if not memberships:
        raise AppError("NO_WORKSPACE", "Aucun espace entreprise actif associé à ce compte.", status_code=403)

    active = memberships[0]
    if payload.company_id:
        match = next((m for m in memberships if m.company_id == payload.company_id), None)
        if not match:
            raise AppError("FORBIDDEN", "Accès non autorisé à cette entreprise.", status_code=403)
        active = match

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


@router.post("/refresh", response_model=TokenResponse)
def refresh_session(
    response: Response,
    db: Session = Depends(get_db),
    bsw_refresh: str | None = Cookie(default=None),
) -> TokenResponse:
    if not bsw_refresh:
        raise AppError("MISSING_REFRESH", "Session absente.", status_code=status.HTTP_401_UNAUTHORIZED)

    old_hash = hash_token(bsw_refresh)
    sess = db.scalar(select(RefreshSession).where(RefreshSession.token_hash == old_hash))
    now = datetime.now(timezone.utc)
    if sess is None or sess.revoked or sess.expires_at.replace(tzinfo=timezone.utc) < now:
        raise AppError("INVALID_REFRESH", "Session expirée ou révoquée.", status_code=status.HTTP_401_UNAUTHORIZED)

    user = db.get(User, sess.user_id)
    if user is None or not user.is_active:
        raise AppError("UNAUTHORIZED", "Utilisateur inactif.", status_code=status.HTTP_401_UNAUTHORIZED)

    memberships = _membership_summaries(db, user.id)
    active = next((m for m in memberships if m.company_id == sess.company_id), None)
    if not active:
        raise AppError("FORBIDDEN", "Adhésion entreprise révoquée.", status_code=403)

    # Rotation stricte du jeton de rafraîchissement
    sess.revoked = True
    raw_refresh, new_hash, exp = create_refresh_token_pair()
    db.add(
        RefreshSession(
            user_id=user.id,
            company_id=active.company_id,
            token_hash=new_hash,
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


@router.post("/logout", response_model=MessageResponse)
def logout(
    response: Response,
    db: Session = Depends(get_db),
    bsw_refresh: str | None = Cookie(default=None),
) -> MessageResponse:
    if bsw_refresh:
        sess = db.scalar(select(RefreshSession).where(RefreshSession.token_hash == hash_token(bsw_refresh)))
        if sess:
            sess.revoked = True
            db.commit()
    settings = get_settings()
    response.delete_cookie(key=REFRESH_COOKIE_NAME, path=f"{settings.api_v1_prefix}/auth")
    return MessageResponse(message="Déconnexion effectuée.")


@router.get("/me", response_model=MeResponse)
def get_me(ctx: AuthContext = Depends(get_auth_context), db: Session = Depends(get_db)) -> MeResponse:
    memberships = _membership_summaries(db, ctx.user.id)
    active = next(m for m in memberships if m.company_id == ctx.company.id)
    return MeResponse(
        user=UserSummary.model_validate(ctx.user),
        active_membership=active,
        memberships=memberships,
        permissions=_effective_permissions(ctx.company, ctx.membership.role),
        subscription=get_subscription_access(
            db, ctx.company.id, ctx.user, ctx.membership.role
        ),
        created_at=ctx.user.created_at,
    )


@router.get("/config")
def public_config() -> dict[str, object]:
    """Configuration publique de l'application (aucune donnée sensible).

    Indique notamment si l'aperçu local « local-preview » (session owner par défaut
    sans authentification) est autorisé : false en production. Le frontend s'en sert
    pour afficher l'écran de connexion au lieu de démarrer une session locale.
    """
    settings = get_settings()
    return {
        "allow_local_preview": not settings.is_production,
        "allow_local_registration": not settings.is_production,
        "app_env": settings.app_env,
        # Configuration publique de l'intégration BâtiSwift Pro (identifiants
        # non secrets) pour le lien profond de connexion depuis les Paramètres Laz.
        "pro_client_id": settings.pro_client_id,
        "pro_app_url": settings.pro_app_url or None,
    }


@router.get("/sso-status")
def sso_status() -> dict[str, object]:
    """État réel du raccordement SSO OIDC BâtiSwift (configuration par env uniquement).

    enabled:true seulement si SSO_ENABLED=true ET la configuration OIDC est
    complète (issuer, client_id, client_secret, redirect_uri). Aucun fournisseur
    n'est simulé : sans configuration réelle, la réponse reste enabled:false.
    """
    settings = get_settings()
    if not settings.sso_active:
        return {
            "enabled": False,
            "provider": None,
            "message": (
                "Le SSO OIDC BâtiSwift n'est pas configuré (SSO_ENABLED et OIDC_ISSUER, "
                "OIDC_CLIENT_ID, OIDC_CLIENT_SECRET, OIDC_REDIRECT_URI requis). "
                "Utilisez l'authentification JWT locale (e-mail / mot de passe)."
            ),
        }
    return {
        "enabled": True,
        "provider": "batiswift-oidc",
        "issuer": settings.oidc_issuer,
        "message": "Connexion possible avec votre compte BâtiSwift central.",
    }
