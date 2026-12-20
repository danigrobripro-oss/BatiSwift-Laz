from __future__ import annotations

from dataclasses import dataclass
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

_bearer = HTTPBearer(auto_error=False)


@dataclass
class AuthContext:
    user: User
    company: Company
    membership: Membership


def get_auth_context(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> AuthContext:
    if credentials is None or not credentials.credentials:
        raise AppError("UNAUTHORIZED", "Authentification requise.", status_code=status.HTTP_401_UNAUTHORIZED)
    try:
        payload = decode_access_token(credentials.credentials)
    except Exception:
        raise AppError("INVALID_TOKEN", "Session expirée ou jeton invalide.", status_code=status.HTTP_401_UNAUTHORIZED)

    user_id = payload.get("sub")
    company_id = payload.get("cid")
    if not user_id or not company_id:
        raise AppError("INVALID_TOKEN", "Contenu de jeton incomplet.", status_code=status.HTTP_401_UNAUTHORIZED)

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

    return AuthContext(user=user, company=company, membership=membership)


def require_permission(module: str, action: str = "view") -> Callable[[AuthContext], AuthContext]:
    def _dep(ctx: AuthContext = Depends(get_auth_context)) -> AuthContext:
        custom_matrix = None
        if isinstance(ctx.company.role_permissions, dict):
            custom_matrix = ctx.company.role_permissions.get(ctx.membership.role)
        if not has_permission(ctx.membership.role, module, action, custom_matrix):
            raise AppError(
                "FORBIDDEN",
                f"Permission insuffisante ({module}:{action}).",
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
