from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

from fastapi import Depends, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.permissions import RoleName, has_permission
from app.core.security import decode_access_token
from app.db.session import get_db
from app.models.project import Project, ProjectMember
from app.models.tenant import Company, Membership, User
from app.services.entitlements import ensure_laz_subscription, ensure_pro_subscription

_bearer = HTTPBearer(auto_error=False)
LAZ_PAID_MODULES = {
    "contacts",
    "quotes",
    "invoices",
    "payments",
    "projects",
    "profitability",
    "finance",
    "purchases",
    "planning",
    "documents",
    "collaboration",
}


@dataclass
class AuthContext:
    user: User
    company: Company
    membership: Membership
    is_pro_delegated: bool = False
    pro_scopes: list[str] | None = None


def _hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _build_auth_context(
    db: Session,
    user_id: str,
    company_id: str,
    is_pro_delegated: bool = False,
    pro_scopes: list[str] | None = None,
) -> AuthContext:
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise AppError("UNAUTHORIZED", "Utilisateur inactif ou introuvable.", status_code=status.HTTP_401_UNAUTHORIZED)

    membership = db.scalar(
        select(Membership).where(
            Membership.user_id == user_id,
            Membership.company_id == company_id,
            Membership.is_active.is_(True),
        )
    )
    if membership is None:
        raise AppError("FORBIDDEN", "Accès à cet espace entreprise refusé.", status_code=status.HTTP_403_FORBIDDEN)

    company = db.get(Company, company_id)
    if company is None:
        raise AppError("NOT_FOUND", "Entreprise introuvable.", status_code=status.HTTP_404_NOT_FOUND)

    return AuthContext(
        user=user,
        company=company,
        membership=membership,
        is_pro_delegated=is_pro_delegated,
        pro_scopes=pro_scopes or [],
    )


def _try_pro_delegated_token(credentials: str, db: Session) -> AuthContext | None:
    """Essaie d'authentifier avec un jeton délégué Pro (hash en DB)."""
    from app.models.pro_integration import ProDelegatedToken

    token_hash = _hash_token(credentials)
    delegated = db.scalar(
        select(ProDelegatedToken).where(
            ProDelegatedToken.token_hash == token_hash,
            ProDelegatedToken.revoked.is_(False),
        )
    )
    if delegated is None:
        return None

    now = datetime.now(timezone.utc)
    if delegated.expires_at.replace(tzinfo=timezone.utc) < now:
        return None

    import json
    try:
        scopes = json.loads(delegated.scopes) if delegated.scopes else []
    except (json.JSONDecodeError, TypeError):
        scopes = []

    return _build_auth_context(
        db,
        delegated.user_id,
        delegated.company_id,
        is_pro_delegated=True,
        pro_scopes=scopes,
    )


def resolve_bearer_context(raw_token: str, db: Session) -> AuthContext | None:
    """Résout le contexte d'authentification d'un jeton Bearer brut.

    Essaie le JWT utilisateur standard puis le jeton délégué Pro opaque
    (hash en base). Retourne None si le jeton ne peut pas être résolu :
    la route protégée renverra alors 401 (échec fermé conservé).

    Utilisé par le middleware d'idempotence (app.main) pour scoper la clé
    d'idempotence par utilisateur et entreprise, y compris pour les jetons
    délégués Pro qui ne sont pas des JWT.
    """
    # 1. Essayer comme JWT utilisateur standard
    try:
        payload = decode_access_token(raw_token)
        user_id = payload.get("sub")
        company_id = payload.get("cid")
        if user_id and company_id:
            return _build_auth_context(db, user_id, company_id)
    except Exception:
        pass

    # 2. Essayer comme jeton délégué Pro
    try:
        return _try_pro_delegated_token(raw_token, db)
    except Exception:
        return None


def get_auth_context(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> AuthContext:
    if credentials is None or not credentials.credentials:
        raise AppError("UNAUTHORIZED", "Authentification requise.", status_code=status.HTTP_401_UNAUTHORIZED)

    ctx = resolve_bearer_context(credentials.credentials, db)
    if ctx is None:
        raise AppError("INVALID_TOKEN", "Session expirée ou jeton invalide.", status_code=status.HTTP_401_UNAUTHORIZED)
    if ctx.is_pro_delegated:
        ensure_pro_subscription(
            db, ctx.company.id, ctx.user, ctx.membership.role
        )
    return ctx


# Mapping scopes Pro -> permissions Laz
PRO_SCOPE_TO_PERMISSIONS: dict[str, set[str]] = {
    "projects:read": {"view"},
    "projects:write": {"create", "edit"},
    "quotes:read": {"view"},
    "quotes:write": {"create", "edit"},
    "invoices:read": {"view"},
    "invoices:write": {"create", "edit"},
    "purchases:read": {"view"},
    "purchases:write": {"create", "edit"},
    "profitability:read": {"view"},
    "tasks:read": {"view"},
    "tasks:write": {"create", "edit", "delete"},
    "documents:read": {"view"},
    "documents:write": {"create", "edit"},
    "contacts:read": {"view"},
    "contacts:write": {"create", "edit"},
    "finance:read": {"view"},
    # finance:write couvre la création ET la modification de dépense
    # (POST /expenses exige finance:create, PATCH /expenses/{id} finance:edit),
    # comme les autres scopes :write du mapping.
    "finance:write": {"create", "edit"},
    "dashboard:read": {"view"},
}

# Modules Laz correspondants aux scopes Pro
PRO_SCOPE_TO_MODULE: dict[str, str] = {
    "projects:read": "projects",
    "projects:write": "projects",
    "quotes:read": "quotes",
    "quotes:write": "quotes",
    "invoices:read": "invoices",
    "invoices:write": "invoices",
    "purchases:read": "purchases",
    "purchases:write": "purchases",
    "profitability:read": "profitability",
    "tasks:read": "planning",
    "tasks:write": "planning",
    "documents:read": "documents",
    "documents:write": "documents",
    "contacts:read": "contacts",
    "contacts:write": "contacts",
    "finance:read": "finance",
    "finance:write": "finance",
    "dashboard:read": "dashboard",
}


def _has_role_permission(ctx: AuthContext, module: str, action: str) -> bool:
    custom_matrix = None
    if isinstance(ctx.company.role_permissions, dict):
        custom_matrix = ctx.company.role_permissions.get(ctx.membership.role)
    return has_permission(ctx.membership.role, module, action, custom_matrix)


def _has_pro_scope_permission(ctx: AuthContext, module: str, action: str) -> bool:
    if not ctx.is_pro_delegated:
        return True
    allowed_actions: set[str] = set()
    for scope in ctx.pro_scopes or []:
        if PRO_SCOPE_TO_MODULE.get(scope) == module:
            allowed_actions.update(PRO_SCOPE_TO_PERMISSIONS.get(scope, set()))
    return action in allowed_actions or "admin" in allowed_actions


def has_context_permission(ctx: AuthContext, module: str, action: str = "view") -> bool:
    """Applique le rôle courant et, pour Pro, les scopes du jeton délégué.

    Un jeton délégué ne doit jamais contourner les permissions du rôle :
    une rétrogradation de l'utilisateur restreint donc immédiatement ses accès.
    """
    return _has_role_permission(ctx, module, action) and _has_pro_scope_permission(ctx, module, action)


def require_permission(module: str, action: str = "view") -> Callable[[AuthContext], AuthContext]:
    def _dep(
        ctx: AuthContext = Depends(get_auth_context),
        db: Session = Depends(get_db),
    ) -> AuthContext:
        if not _has_role_permission(ctx, module, action):
            raise AppError(
                "FORBIDDEN",
                f"Permission insuffisante ({module}:{action}).",
                status_code=status.HTTP_403_FORBIDDEN,
            )
        if action != "view" and module in LAZ_PAID_MODULES:
            ensure_laz_subscription(
                db, ctx.company.id, ctx.user, ctx.membership.role
            )
        if not _has_pro_scope_permission(ctx, module, action):
            raise AppError(
                "FORBIDDEN",
                f"Scope Pro insuffisant pour {module}:{action}.",
                status_code=status.HTTP_403_FORBIDDEN,
            )
        return ctx

    return _dep


def ensure_project_access(db: Session, ctx: AuthContext, project_id: str) -> Project:
    project = db.scalar(
        select(Project).where(
            Project.id == project_id,
            Project.company_id == ctx.company.id,
        )
    )
    if project is None:
        raise AppError("PROJECT_NOT_FOUND", "Chantier introuvable.", status_code=status.HTTP_404_NOT_FOUND)

    if (
        project.restrict_access
        and ctx.membership.role not in {RoleName.OWNER.value, RoleName.ADMIN.value}
        and project.manager_id != ctx.user.id
    ):
        is_member = db.scalar(
            select(ProjectMember.id).where(
                ProjectMember.company_id == ctx.company.id,
                ProjectMember.project_id == project.id,
                ProjectMember.user_id == ctx.user.id,
            )
        )
        if not is_member:
            raise AppError(
                "PROJECT_ACCESS_DENIED",
                "Accès restreint à ce chantier.",
                status_code=status.HTTP_403_FORBIDDEN,
            )
    return project


def filter_visible_project_ids(db: Session, ctx: AuthContext) -> set[str] | None:
    """Retourne None si tous les chantiers de l'entreprise sont visibles,
    ou le set d'IDs autorisés pour les utilisateurs restreints."""
    if ctx.membership.role in {RoleName.OWNER.value, RoleName.ADMIN.value}:
        return None
    all_projects = db.scalars(
        select(Project).where(Project.company_id == ctx.company.id)
    ).all()
    member_project_ids = set(
        db.scalars(
            select(ProjectMember.project_id).where(
                ProjectMember.company_id == ctx.company.id,
                ProjectMember.user_id == ctx.user.id,
            )
        ).all()
    )
    visible: set[str] = set()
    for prj in all_projects:
        if not prj.restrict_access or prj.manager_id == ctx.user.id or prj.id in member_project_ids:
            visible.add(prj.id)
    return visible


def ensure_tenant_fk(
    db: Session,
    model: type,
    record_id: str | None,
    company_id: str,
    label: str = "Ressource liée",
) -> None:
    """Empêche toute référence croisée vers une entité appartenant à une autre entreprise."""
    if not record_id:
        return
    exists = db.scalar(
        select(model.id).where(model.id == record_id, model.company_id == company_id)
    )
    if not exists:
        raise AppError("INVALID_REFERENCE", f"{label} introuvable dans cet espace entreprise.", status_code=400)


def ensure_company_member(
    db: Session,
    user_id: str | None,
    company_id: str,
    label: str = "Collaborateur",
) -> None:
    """Vérifie qu'un utilisateur référencé appartient bien à l'entreprise active."""
    if not user_id:
        return
    exists = db.scalar(
        select(Membership.id).where(
            Membership.company_id == company_id,
            Membership.user_id == user_id,
            Membership.is_active.is_(True),
        )
    )
    if not exists:
        raise AppError("INVALID_MEMBER", f"{label} non rattaché à cette entreprise.", status_code=400)
