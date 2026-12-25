"""Control-plane Laz en lecture seule pour BâtiAdmin.

Cette API expose uniquement des métadonnées de gouvernance : identifiants,
nom et activité des entreprises, identifiants utilisateurs, rôles, statuts,
plan et santé. Elle n’expose pas les données métier privées (clients, devis,
factures, chantiers ou documents). Les listes sont bornées et l’API est
authentifiée par une clé serveur distincte des jetons Pro et du registre central.
"""
from __future__ import annotations

import secrets
from collections import defaultdict

from fastapi import APIRouter, Depends, Header
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError
from app.db.session import get_db
from app.models.pro_integration import ProAuthorization, ProDelegatedToken
from app.models.tenant import Company, Membership
from app.services.entitlements import get_company_rights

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
    return [
        {
            "company_id": membership.company_id,
            "user_id": membership.user_id,
            "role": membership.role,
            "is_active": membership.is_active,
            "created_at": membership.created_at.isoformat() if membership.created_at else None,
        }
        for membership in memberships
    ]


@router.get("/companies/{company_id}/entitlements", dependencies=[Depends(require_admin_key)])
def company_entitlements(company_id: str, db: Session = Depends(get_db)) -> dict:
    company = db.get(Company, company_id)
    if company is None:
        raise AppError("COMPANY_NOT_FOUND", "Entreprise introuvable.", status_code=404)
    rights = get_company_rights(company_id, strict=False)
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
