from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, ensure_tenant_fk, require_permission
from app.core.errors import AppError
from app.db.session import get_db
from app.models.commercial import Invoice, Milestone
from app.models.crm import Contact
from app.models.project import Project
from app.schemas.commercial import MilestoneCreate, MilestoneRead, MilestoneUpdate
from app.schemas.common import MessageResponse

router = APIRouter(prefix="/milestones", tags=["Échéancier"])


@router.get("", response_model=list[MilestoneRead])
def list_milestones(
    project_id: str | None = Query(default=None),
    ctx: AuthContext = Depends(require_permission("invoices", "view")),
    db: Session = Depends(get_db),
) -> list[MilestoneRead]:
    stmt = select(Milestone).where(Milestone.company_id == ctx.company.id).order_by(Milestone.due_date.asc())
    if project_id:
        stmt = stmt.where(Milestone.project_id == project_id)
    return [MilestoneRead.model_validate(m) for m in db.scalars(stmt).all()]


@router.post("", response_model=MilestoneRead, status_code=status.HTTP_201_CREATED)
def create_milestone(
    payload: MilestoneCreate,
    ctx: AuthContext = Depends(require_permission("invoices", "create")),
    db: Session = Depends(get_db),
) -> MilestoneRead:
    ensure_tenant_fk(db, Contact, payload.client_id, ctx.company.id, "Client")
    ensure_tenant_fk(db, Project, payload.project_id, ctx.company.id, "Chantier")
    ensure_tenant_fk(db, Invoice, payload.invoice_id, ctx.company.id, "Facture")
    ms = Milestone(company_id=ctx.company.id, **payload.model_dump())
    db.add(ms)
    db.commit()
    db.refresh(ms)
    return MilestoneRead.model_validate(ms)


@router.patch("/{milestone_id}", response_model=MilestoneRead)
def update_milestone(
    milestone_id: str,
    payload: MilestoneUpdate,
    ctx: AuthContext = Depends(require_permission("invoices", "edit")),
    db: Session = Depends(get_db),
) -> MilestoneRead:
    ms = db.scalar(select(Milestone).where(Milestone.id == milestone_id, Milestone.company_id == ctx.company.id))
    if not ms:
        raise AppError("MILESTONE_NOT_FOUND", "Échéance introuvable.", status_code=404)
    if payload.invoice_id is not None:
        ensure_tenant_fk(db, Invoice, payload.invoice_id, ctx.company.id, "Facture")
    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(ms, k, v)
    db.commit()
    db.refresh(ms)
    return MilestoneRead.model_validate(ms)


@router.delete("/{milestone_id}", response_model=MessageResponse)
def delete_milestone(
    milestone_id: str,
    ctx: AuthContext = Depends(require_permission("invoices", "delete")),
    db: Session = Depends(get_db),
) -> MessageResponse:
    ms = db.scalar(select(Milestone).where(Milestone.id == milestone_id, Milestone.company_id == ctx.company.id))
    if not ms:
        raise AppError("MILESTONE_NOT_FOUND", "Échéance introuvable.", status_code=404)
    db.delete(ms)
    db.commit()
    return MessageResponse(message="Échéance supprimée.")
