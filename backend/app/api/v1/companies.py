from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, get_auth_context, require_permission
from app.core.errors import AppError
from app.core.permissions import DEFAULT_ROLE_PERMISSIONS, PERMISSION_MODULES, RoleName
from app.core.security import hash_token
from app.db.session import get_db
from app.models.tenant import Invitation, Membership, User
from app.schemas.company import (
    CompanyRead,
    CompanyUpdate,
    InvitationCreate,
    InvitationRead,
    MemberRead,
    MemberUpdate,
    RolePermissionsUpdate,
)
from app.services.audit import log_audit
from app.services.entitlements import ensure_member_capacity

router = APIRouter(prefix="/companies", tags=["Entreprise & Équipe"])


def _find_pending_invitation(db: Session, company_id: str, email: str) -> Invitation | None:
    """Invitation « pending » non expirée pour cet e-mail dans l'entreprise, le cas échéant.

    Utilisée à l'activation d'un membre : si une invitation pending existe pour
    le MÊME e-mail, la place est déjà réservée et l'activation la convertit
    (statut « accepted ») au lieu de consommer une place nouvelle — pas de
    double comptage invitation + membre actif.
    """
    if not email:
        return None
    now = datetime.now(timezone.utc)
    candidates = db.scalars(
        select(Invitation).where(
            Invitation.company_id == company_id,
            Invitation.status == "pending",
            func.lower(Invitation.email) == email.strip().lower(),
        )
    ).all()
    for invitation in candidates:
        if invitation.expires_at.replace(tzinfo=timezone.utc) > now:
            return invitation
    return None


@router.get("/current", response_model=CompanyRead)
def get_current_company(ctx: AuthContext = Depends(get_auth_context)) -> CompanyRead:
    return CompanyRead.model_validate(ctx.company)


@router.patch("/current", response_model=CompanyRead)
def update_current_company(
    payload: CompanyUpdate,
    ctx: AuthContext = Depends(require_permission("settings", "edit")),
    db: Session = Depends(get_db),
) -> CompanyRead:
    updates = payload.model_dump(exclude_unset=True)
    for key, value in updates.items():
        setattr(ctx.company, key, value)
    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "company.update", "Mise à jour des paramètres entreprise")
    db.commit()
    db.refresh(ctx.company)
    return CompanyRead.model_validate(ctx.company)


@router.get("/members", response_model=list[MemberRead])
def list_members(
    ctx: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> list[MemberRead]:
    rows = db.execute(
        select(Membership, User)
        .join(User, User.id == Membership.user_id)
        .where(Membership.company_id == ctx.company.id)
        .order_by(User.full_name.asc())
    ).all()
    return [
        MemberRead(
            id=m.id,
            user_id=u.id,
            email=u.email,
            full_name=u.full_name,
            role=m.role,
            hourly_rate=m.hourly_rate,
            is_active=m.is_active,
        )
        for m, u in rows
    ]


@router.patch("/members/{member_id}", response_model=MemberRead)
def update_member(
    member_id: str,
    payload: MemberUpdate,
    ctx: AuthContext = Depends(require_permission("settings", "admin")),
    db: Session = Depends(get_db),
) -> MemberRead:
    membership = db.scalar(
        select(Membership).where(Membership.id == member_id, Membership.company_id == ctx.company.id)
    )
    if not membership:
        raise AppError("MEMBER_NOT_FOUND", "Collaborateur introuvable.", status_code=404)
    if membership.role == RoleName.OWNER.value and payload.role and payload.role != RoleName.OWNER.value:
        raise AppError("CANNOT_DEMOTE_OWNER", "Le propriétaire ne peut pas être rétrogradé ici.", status_code=400)

    if payload.role is not None:
        membership.role = payload.role
    if payload.hourly_rate is not None:
        membership.hourly_rate = payload.hourly_rate
    user = db.get(User, membership.user_id)

    if payload.is_active is not None:
        if payload.is_active and not membership.is_active:
            # Activation effective d'un membre : consomme une place de l'offre.
            # Si une invitation « pending » non expirée existe pour le MÊME
            # e-mail, la place est DÉJÀ réservée : l'activation la convertit
            # (statut « accepted ») dans la MÊME transaction, sans consommer
            # de place nouvelle ni double comptage (invitation + membre actif).
            pending_invitation = _find_pending_invitation(db, ctx.company.id, user.email if user else "")
            ensure_member_capacity(
                db,
                ctx.company.id,
                additional_seats=0 if pending_invitation is not None else 1,
            )
            if pending_invitation is not None:
                pending_invitation.status = "accepted"
        membership.is_active = payload.is_active

    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "member.update", f"Modification collaborateur {user.full_name if user else member_id}")
    db.commit()
    db.refresh(membership)
    return MemberRead(
        id=membership.id,
        user_id=membership.user_id,
        email=user.email if user else "",
        full_name=user.full_name if user else "",
        role=membership.role,
        hourly_rate=membership.hourly_rate,
        is_active=membership.is_active,
    )


@router.get("/invitations", response_model=list[InvitationRead])
def list_invitations(
    ctx: AuthContext = Depends(require_permission("settings", "view")),
    db: Session = Depends(get_db),
) -> list[InvitationRead]:
    rows = db.scalars(
        select(Invitation)
        .where(Invitation.company_id == ctx.company.id)
        .order_by(Invitation.created_at.desc())
    ).all()
    return [InvitationRead.model_validate(i) for i in rows]


@router.post("/invitations", response_model=InvitationRead, status_code=status.HTTP_201_CREATED)
def create_invitation(
    payload: InvitationCreate,
    ctx: AuthContext = Depends(require_permission("settings", "admin")),
    db: Session = Depends(get_db),
) -> InvitationRead:
    # La création d'invitation réserve une place : contrôle de la limite de l'offre.
    ensure_member_capacity(db, ctx.company.id)
    raw_token = secrets.token_urlsafe(32)
    invitation = Invitation(
        company_id=ctx.company.id,
        email=payload.email.strip().lower(),
        full_name=payload.full_name.strip(),
        role=payload.role,
        hourly_rate=payload.hourly_rate,
        token_hash=hash_token(raw_token),
        status="pending",
        expires_at=datetime.now(timezone.utc) + timedelta(days=7),
    )
    db.add(invitation)
    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "member.invite", f"Invitation envoyée à {invitation.email} ({invitation.role})")
    db.commit()
    db.refresh(invitation)
    return InvitationRead.model_validate(invitation)


@router.get("/roles")
def get_roles_matrix(ctx: AuthContext = Depends(get_auth_context)) -> dict[str, object]:
    matrix: dict[str, dict[str, list[str]]] = {}
    custom_all = ctx.company.role_permissions if isinstance(ctx.company.role_permissions, dict) else {}
    for role in (r.value for r in RoleName):
        matrix[role] = {}
        custom_role = custom_all.get(role, {}) if role != RoleName.OWNER.value else {}
        for module in PERMISSION_MODULES:
            if isinstance(custom_role, dict) and module in custom_role:
                matrix[role][module] = sorted(set(custom_role[module]))
            else:
                matrix[role][module] = sorted(DEFAULT_ROLE_PERMISSIONS.get(role, {}).get(module, set()))
    return {"modules": list(PERMISSION_MODULES), "roles": matrix}


@router.put("/roles")
def update_role_permissions(
    payload: RolePermissionsUpdate,
    ctx: AuthContext = Depends(require_permission("settings", "admin")),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    allowed_actions = {"view", "create", "edit", "delete", "admin"}
    cleaned: dict[str, list[str]] = {}
    for mod, actions in payload.permissions.items():
        if mod in PERMISSION_MODULES:
            cleaned[mod] = sorted({a for a in actions if a in allowed_actions})

    current = dict(ctx.company.role_permissions) if isinstance(ctx.company.role_permissions, dict) else {}
    current[payload.role] = cleaned
    ctx.company.role_permissions = current
    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "rbac.update", f"Mise à jour des permissions du rôle {payload.role}")
    db.commit()
    return {"role": payload.role, "permissions": cleaned}
