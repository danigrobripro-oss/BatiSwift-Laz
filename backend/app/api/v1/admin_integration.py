"""Control-plane Laz pour BâtiAdmin.

Cette API expose des métadonnées de gouvernance : identifiants, nom et
activité des entreprises, identifiants utilisateurs, rôles, statuts, plan et
santé. Elle n’expose pas les données métier privées (clients, devis, factures,
chantiers ou documents). Les listes sont bornées et l’API est authentifiée par
une clé serveur distincte des jetons Pro et du registre central.

En plus de la lecture, une mutation administrative bornée est disponible :
PATCH /companies/{company_id}/access/{membership_id} permet de modifier le
rôle (admin, manager ou member uniquement — le rôle owner n’est pas gérable
via le control-plane) ou le statut d’une appartenance, avec confirmation
sensible, garde-fou du dernier propriétaire actif et journal d’audit. Aucune
mutation d’entitlements n’est exposée : le registre central reste la source
de vérité des droits (voir docs/CONTROL_PLANE_ADMIN.md).
"""
from __future__ import annotations

import secrets
from collections import defaultdict

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.permissions import RoleName
from app.db.session import get_db
from app.models.pro_integration import ProAuthorization, ProDelegatedToken
from app.models.tenant import Company, Membership
from app.services.audit import log_audit
from app.services.entitlements import ensure_member_capacity, get_company_entitlements

router = APIRouter(prefix="/admin/ecosystem", tags=["Administration écosystème"])

_PUBLIC_RIGHTS_KEYS = {
    "pro_active",
    "laz_active",
    "plan",
    "max_users",
    "current_period_end",
    "cancel_at_period_end",
}


def require_admin_key(x_admin_key: str = Header(default="")) -> None:
    expected = get_settings().laz_admin_api_key.strip()
    if not expected:
        raise AppError(
            "ADMIN_NOT_CONFIGURED",
            "Le control-plane Laz n'est pas configuré.",
            status_code=503,
        )
    if not secrets.compare_digest(x_admin_key.strip(), expected):
        raise AppError("INVALID_ADMIN_KEY", "Clé administrateur invalide.", status_code=401)


_MANAGED_ROLES = {
    RoleName.ADMIN.value,
    RoleName.MANAGER.value,
    RoleName.MEMBER.value,
}

_CONFIRM_TOKEN = "confirm"


class MembershipAccessPatch(BaseModel):
    """Corps de la mutation bornée d'une appartenance (au moins un champ)."""

    role: str | None = None
    is_active: bool | None = None


def _access_record(membership: Membership) -> dict:
    return {
        "company_id": membership.company_id,
        "membership_id": membership.id,
        "user_id": membership.user_id,
        "role": membership.role,
        "is_active": membership.is_active,
        "created_at": membership.created_at.isoformat() if membership.created_at else None,
    }


@router.get("/companies", dependencies=[Depends(require_admin_key)])
def list_companies(db: Session = Depends(get_db)) -> list[dict]:
    companies = db.scalars(select(Company).order_by(Company.created_at).limit(200)).all()
    return [
        {
            "id": company.id,
            "name": company.name,
            "trade": company.trade,
            "subscription_plan": company.subscription_plan,
            "created_at": company.created_at.isoformat() if company.created_at else None,
        }
        for company in companies
    ]


@router.get("/companies/{company_id}/access", dependencies=[Depends(require_admin_key)])
def list_company_access(company_id: str, db: Session = Depends(get_db)) -> list[dict]:
    memberships = db.scalars(
        select(Membership)
        .where(Membership.company_id == company_id)
        .order_by(Membership.created_at)
        .limit(1000)
    ).all()
    return [_access_record(membership) for membership in memberships]


@router.get("/companies/{company_id}/entitlements", dependencies=[Depends(require_admin_key)])
def company_entitlements(company_id: str, db: Session = Depends(get_db)) -> dict:
    company = db.get(Company, company_id)
    if company is None:
        raise AppError("COMPANY_NOT_FOUND", "Entreprise introuvable.", status_code=404)
    rights = get_company_entitlements(db, company_id, strict=False)
    public_rights = (
        {key: rights[key] for key in _PUBLIC_RIGHTS_KEYS if key in rights}
        if isinstance(rights, dict)
        else None
    )
    return {
        "company_id": company_id,
        "subscription_plan": company.subscription_plan,
        "rights": public_rights,
        "registry_status": "available" if public_rights is not None else "unknown_or_unavailable",
    }


@router.get("/health", dependencies=[Depends(require_admin_key)])
def ecosystem_health(db: Session = Depends(get_db)) -> dict:
    db.execute(text("SELECT 1"))
    return {"status": "ok", "database": "ok"}


@router.get("/integrations", dependencies=[Depends(require_admin_key)])
def integration_status(db: Session = Depends(get_db)) -> list[dict]:
    authorizations = db.scalars(select(ProAuthorization).limit(200)).all()
    tokens = db.scalars(select(ProDelegatedToken).limit(1000)).all()
    token_counts: dict[tuple[str, str], dict[str, int]] = defaultdict(
        lambda: {"active": 0, "revoked": 0}
    )
    for token in tokens:
        key = (token.company_id, token.pro_client_id)
        token_counts[key]["revoked" if token.revoked else "active"] += 1
    return [
        {
            "company_id": authorization.company_id,
            "pro_client_id": authorization.pro_client_id,
            "status": authorization.status,
            "active_tokens": token_counts[(authorization.company_id, authorization.pro_client_id)]["active"],
            "revoked_tokens": token_counts[(authorization.company_id, authorization.pro_client_id)]["revoked"],
        }
        for authorization in authorizations
    ]


@router.patch(
    "/companies/{company_id}/access/{membership_id}",
    dependencies=[Depends(require_admin_key)],
)
def update_company_access(
    company_id: str,
    membership_id: str,
    payload: MembershipAccessPatch,
    request: Request,
    db: Session = Depends(get_db),
) -> dict:
    """Mutation administrative bornée d'une appartenance (rôle / statut).

    - Le rôle ``owner`` n'est pas gérable via le control-plane.
    - Toute mutation effective requiert l'en-tête ``X-Admin-Confirm: confirm``.
    - Le dernier propriétaire actif d'une entreprise ne peut pas être
      rétrogradé ou désactivé (409).
    - Chaque mutation effective est journalisée dans le audit log.
    """
    company = db.get(Company, company_id)
    if company is None:
        raise AppError("COMPANY_NOT_FOUND", "Entreprise introuvable.", status_code=404)
    membership = db.get(Membership, membership_id)
    if membership is None or membership.company_id != company_id:
        raise AppError("MEMBERSHIP_NOT_FOUND", "Appartenance introuvable.", status_code=404)
    if payload.role is None and payload.is_active is None:
        raise AppError(
            "EMPTY_PATCH", "Au moins un champ 'role' ou 'is_active' est requis."
        )
    if payload.role is not None and payload.role not in _MANAGED_ROLES:
        raise AppError(
            "ROLE_NOT_ALLOWED",
            "Rôle non autorisé via le control-plane : seuls admin, manager et "
            "member sont gérables (owner exclu).",
        )
    role_after = payload.role if payload.role is not None else membership.role
    active_after = payload.is_active if payload.is_active is not None else membership.is_active
    if role_after == membership.role and active_after == membership.is_active:
        # No-op : l'état courant est renvoyé sans confirmation ni audit.
        return _access_record(membership)
    confirmation = request.headers.get("X-Admin-Confirm", "").strip().lower()
    if confirmation != _CONFIRM_TOKEN:
        raise AppError(
            "CONFIRMATION_REQUIRED",
            "En-tête 'X-Admin-Confirm: confirm' requis pour cette mutation sensible.",
        )
    if (
        membership.role == RoleName.OWNER.value
        and membership.is_active
        and (role_after != RoleName.OWNER.value or not active_after)
    ):
        other_owners = db.scalar(
            select(func.count(Membership.id)).where(
                Membership.company_id == company_id,
                Membership.role == RoleName.OWNER.value,
                Membership.is_active.is_(True),
                Membership.id != membership.id,
            )
        )
        if not other_owners:
            raise AppError(
                "LAST_OWNER_REQUIRED",
                "Impossible de rétrograder ou de désactiver le dernier "
                "propriétaire actif de l'entreprise.",
                status_code=409,
            )
    if active_after and not membership.is_active:
        ensure_member_capacity(db, company_id)
    role_before, active_before = membership.role, membership.is_active
    membership.role = role_after
    membership.is_active = active_after
    log_audit(
        db,
        company_id,
        actor_id=None,
        actor_name="control-plane admin",
        action="admin.membership.update",
        summary=(
            f"Control-plane : appartenance {membership.id} mise à jour "
            f"(rôle {role_before} -> {role_after}, actif {active_before} -> {active_after})."
        ),
        details={
            "membership_id": membership.id,
            "user_id": membership.user_id,
            "role_before": role_before,
            "role_after": role_after,
            "is_active_before": active_before,
            "is_active_after": active_after,
        },
    )
    db.commit()
    return _access_record(membership)
