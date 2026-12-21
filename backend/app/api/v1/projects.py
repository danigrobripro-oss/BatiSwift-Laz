from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import (
    AuthContext,
    ensure_company_member,
    ensure_project_access,
    ensure_tenant_fk,
    filter_visible_project_ids,
    require_permission,
)
from app.core.errors import AppError
from app.db.session import get_db
from app.models.collaboration import DocumentLink
from app.models.commercial import Invoice, Quote
from app.models.crm import Contact
from app.models.finance import Expense, Purchase
from app.models.planning import Task, TimeEntry
from app.models.project import Project, ProjectBudget, ProjectMember, ProjectStatusHistory
from app.models.tenant import Membership
from app.schemas.common import MessageResponse
from app.schemas.project import (
    ProjectBudgetInput,
    ProjectBudgetRead,
    ProjectCreate,
    ProjectMemberInput,
    ProjectRead,
    ProjectStatusHistoryRead,
    ProjectUpdate,
)
from app.services.audit import log_audit
from app.services.commercial import invoice_paid_amount, invoice_total
from app.services.profitability import (
    BudgetData,
    ExpenseData,
    InvoiceData,
    PurchaseData,
    TimeEntryData,
    compute_project_profitability,
)

router = APIRouter(prefix="/projects", tags=["Chantiers & Rentabilité"])


def _to_project_read(project: Project) -> ProjectRead:
    return ProjectRead(
        id=project.id,
        company_id=project.company_id,
        client_id=project.client_id,
        manager_id=project.manager_id,
        source_quote_id=project.source_quote_id,
        name=project.name,
        project_type=project.project_type,
        address=project.address,
        start_date=project.start_date,
        end_date=project.end_date,
        status=project.status,
        progress=project.progress,
        restrict_access=project.restrict_access,
        description=project.description,
        version=project.version,
        budget=ProjectBudgetRead.model_validate(project.budget) if project.budget else None,
        member_ids=[m.user_id for m in project.members],
        created_at=project.created_at,
        updated_at=project.updated_at,
    )


@router.get("", response_model=list[ProjectRead])
def list_projects(
    status_filter: str | None = Query(default=None, alias="status"),
    ctx: AuthContext = Depends(require_permission("projects", "view")),
    db: Session = Depends(get_db),
) -> list[ProjectRead]:
    visible_ids = filter_visible_project_ids(db, ctx)
    stmt = (
        select(Project)
        .options(selectinload(Project.budget), selectinload(Project.members))
        .where(Project.company_id == ctx.company.id)
        .order_by(Project.updated_at.desc())
    )
    if status_filter:
        stmt = stmt.where(Project.status == status_filter)
    rows = db.scalars(stmt).all()
    if visible_ids is not None:
        rows = [p for p in rows if p.id in visible_ids]
    return [_to_project_read(p) for p in rows]


@router.post("", response_model=ProjectRead, status_code=status.HTTP_201_CREATED)
def create_project(
    payload: ProjectCreate,
    ctx: AuthContext = Depends(require_permission("projects", "create")),
    db: Session = Depends(get_db),
) -> ProjectRead:
    ensure_tenant_fk(db, Contact, payload.client_id, ctx.company.id, "Client")
    ensure_company_member(db, payload.manager_id, ctx.company.id, "Responsable")
    ensure_tenant_fk(db, Quote, payload.source_quote_id, ctx.company.id, "Devis d'origine")
    member_ids = set(payload.member_ids)
    for user_id in member_ids:
        ensure_company_member(db, user_id, ctx.company.id, "Collaborateur affecté")
    budget_data = payload.budget
    project = Project(
        company_id=ctx.company.id,
        **payload.model_dump(exclude={"budget", "member_ids"}),
    )
    db.add(project)
    db.flush()

    for user_id in member_ids:
        db.add(ProjectMember(company_id=ctx.company.id, project_id=project.id, user_id=user_id))

    db.add(
        ProjectBudget(
            company_id=ctx.company.id,
            project_id=project.id,
            **(budget_data.model_dump() if budget_data else {}),
        )
    )
    db.add(
        ProjectStatusHistory(
            company_id=ctx.company.id,
            project_id=project.id,
            status=project.status,
            changed_by=ctx.user.full_name,
        )
    )
    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "project.create", f"Création du chantier {project.name}")
    db.commit()
    project = db.scalar(
        select(Project).options(selectinload(Project.budget), selectinload(Project.members)).where(Project.id == project.id)
    )
    return _to_project_read(project)  # type: ignore[arg-type]


@router.get("/{project_id}", response_model=ProjectRead)
def get_project(
    project_id: str,
    ctx: AuthContext = Depends(require_permission("projects", "view")),
    db: Session = Depends(get_db),
) -> ProjectRead:
    ensure_project_access(db, ctx, project_id)
    project = db.scalar(
        select(Project)
        .options(selectinload(Project.budget), selectinload(Project.members))
        .where(Project.id == project_id, Project.company_id == ctx.company.id)
    )
    return _to_project_read(project)  # type: ignore[arg-type]


@router.patch("/{project_id}", response_model=ProjectRead)
def update_project(
    project_id: str,
    payload: ProjectUpdate,
    ctx: AuthContext = Depends(require_permission("projects", "edit")),
    db: Session = Depends(get_db),
) -> ProjectRead:
    project = ensure_project_access(db, ctx, project_id)
    if payload.version is not None and payload.version != project.version:
        raise AppError("VERSION_CONFLICT", "Ce chantier a été modifié entre-temps.", status_code=409)
    if payload.client_id is not None:
        ensure_tenant_fk(db, Contact, payload.client_id, ctx.company.id, "Client")
    if payload.manager_id is not None:
        ensure_company_member(db, payload.manager_id, ctx.company.id, "Responsable")

    old_status = project.status
    for k, v in payload.model_dump(exclude_unset=True, exclude={"version"}).items():
        setattr(project, k, v)
    project.version += 1

    if project.status != old_status:
        db.add(
            ProjectStatusHistory(
                company_id=ctx.company.id,
                project_id=project.id,
                status=project.status,
                changed_by=ctx.user.full_name,
            )
        )
    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "project.update", f"Mise à jour chantier {project.name}")
    db.commit()
    project = db.scalar(
        select(Project)
        .options(selectinload(Project.budget), selectinload(Project.members))
        .where(Project.id == project_id)
    )
    return _to_project_read(project)  # type: ignore[arg-type]


@router.put("/{project_id}/budget", response_model=ProjectBudgetRead)
def upsert_project_budget(
    project_id: str,
    payload: ProjectBudgetInput,
    ctx: AuthContext = Depends(require_permission("projects", "edit")),
    db: Session = Depends(get_db),
) -> ProjectBudgetRead:
    project = ensure_project_access(db, ctx, project_id)
    budget = db.scalar(
        select(ProjectBudget).where(ProjectBudget.project_id == project.id, ProjectBudget.company_id == ctx.company.id)
    )
    if budget is None:
        budget = ProjectBudget(company_id=ctx.company.id, project_id=project.id, **payload.model_dump())
        db.add(budget)
    else:
        for k, v in payload.model_dump().items():
            setattr(budget, k, v)
    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "project.budget", f"Mise à jour budget chantier {project.name}")
    db.commit()
    db.refresh(budget)
    return ProjectBudgetRead.model_validate(budget)


@router.get("/{project_id}/profitability")
def get_project_profitability(
    project_id: str,
    ctx: AuthContext = Depends(require_permission("profitability", "view")),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    project = ensure_project_access(db, ctx, project_id)
    budget_row = db.scalar(
        select(ProjectBudget).where(ProjectBudget.project_id == project.id, ProjectBudget.company_id == ctx.company.id)
    )
    budget = BudgetData(
        planned_revenue=budget_row.planned_revenue if budget_row else 0,
        materials=budget_row.materials if budget_row else 0,
        labor=budget_row.labor if budget_row else 0,
        planned_hours=budget_row.planned_hours if budget_row else 0,
        subcontract=budget_row.subcontract if budget_row else 0,
        other=budget_row.other if budget_row else 0,
    )
    expenses = [
        ExpenseData(id=e.id, category=e.category, amount=e.amount, source_purchase_id=e.source_purchase_id)
        for e in db.scalars(
            select(Expense).where(Expense.company_id == ctx.company.id, Expense.project_id == project.id)
        ).all()
    ]
    purchases = [
        PurchaseData(id=p.id, amount=p.amount, status=p.status)
        for p in db.scalars(
            select(Purchase).where(Purchase.company_id == ctx.company.id, Purchase.project_id == project.id)
        ).all()
    ]
    time_entries = [
        TimeEntryData(hours=t.hours, hourly_rate=t.hourly_rate)
        for t in db.scalars(
            select(TimeEntry).where(TimeEntry.company_id == ctx.company.id, TimeEntry.project_id == project.id)
        ).all()
    ]
    invoices = [
        InvoiceData(total=invoice_total(i), paid=invoice_paid_amount(i), status=i.status)
        for i in db.scalars(
            select(Invoice)
            .options(selectinload(Invoice.lines), selectinload(Invoice.payments))
            .where(Invoice.company_id == ctx.company.id, Invoice.project_id == project.id)
        ).all()
    ]
    report = compute_project_profitability(budget, expenses, purchases, time_entries, invoices)
    return {"project_id": project.id, "project_name": project.name, **report.to_dict()}


@router.get("/{project_id}/overview")
def get_project_overview(
    project_id: str,
    ctx: AuthContext = Depends(require_permission("projects", "view")),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    ensure_project_access(db, ctx, project_id)
    project = db.scalar(
        select(Project)
        .options(selectinload(Project.budget), selectinload(Project.members))
        .where(Project.id == project_id, Project.company_id == ctx.company.id)
    )
    quotes_count = len(db.scalars(select(Quote.id).where(Quote.company_id == ctx.company.id, Quote.project_id == project_id)).all())
    invoices_count = len(db.scalars(select(Invoice.id).where(Invoice.company_id == ctx.company.id, Invoice.project_id == project_id)).all())
    purchases_count = len(db.scalars(select(Purchase.id).where(Purchase.company_id == ctx.company.id, Purchase.project_id == project_id)).all())
    expenses_count = len(db.scalars(select(Expense.id).where(Expense.company_id == ctx.company.id, Expense.project_id == project_id)).all())
    tasks_count = len(db.scalars(select(Task.id).where(Task.company_id == ctx.company.id, Task.project_id == project_id)).all())
    time_entries_count = len(db.scalars(select(TimeEntry.id).where(TimeEntry.company_id == ctx.company.id, TimeEntry.project_id == project_id)).all())
    docs_count = len(
        db.scalars(
            select(DocumentLink.id).where(
                DocumentLink.company_id == ctx.company.id,
                DocumentLink.entity_type == "project",
                DocumentLink.entity_id == project_id,
            )
        ).all()
    )
    return {
        "project": _to_project_read(project),  # type: ignore[arg-type]
        "counts": {
            "quotes": quotes_count,
            "invoices": invoices_count,
            "purchases": purchases_count,
            "expenses": expenses_count,
            "tasks": tasks_count,
            "time_entries": time_entries_count,
            "documents": docs_count,
        },
    }


@router.get("/{project_id}/history", response_model=list[ProjectStatusHistoryRead])
def get_project_history(
    project_id: str,
    ctx: AuthContext = Depends(require_permission("projects", "view")),
    db: Session = Depends(get_db),
) -> list[ProjectStatusHistoryRead]:
    ensure_project_access(db, ctx, project_id)
    rows = db.scalars(
        select(ProjectStatusHistory)
        .where(ProjectStatusHistory.company_id == ctx.company.id, ProjectStatusHistory.project_id == project_id)
        .order_by(ProjectStatusHistory.created_at.desc())
    ).all()
    return [ProjectStatusHistoryRead.model_validate(r) for r in rows]


@router.post("/{project_id}/members", response_model=MessageResponse, status_code=status.HTTP_201_CREATED)
def add_project_member(
    project_id: str,
    payload: ProjectMemberInput,
    ctx: AuthContext = Depends(require_permission("projects", "edit")),
    db: Session = Depends(get_db),
) -> MessageResponse:
    ensure_project_access(db, ctx, project_id)
    valid_member = db.scalar(
        select(Membership.id).where(Membership.company_id == ctx.company.id, Membership.user_id == payload.user_id)
    )
    if not valid_member:
        raise AppError("INVALID_USER", "Utilisateur non membre de cette entreprise.", status_code=400)
    existing = db.scalar(
        select(ProjectMember.id).where(ProjectMember.project_id == project_id, ProjectMember.user_id == payload.user_id)
    )
    if not existing:
        db.add(ProjectMember(company_id=ctx.company.id, project_id=project_id, user_id=payload.user_id))
        db.commit()
    return MessageResponse(message="Collaborateur affecté au chantier.")


@router.delete("/{project_id}/members/{user_id}", response_model=MessageResponse)
def remove_project_member(
    project_id: str,
    user_id: str,
    ctx: AuthContext = Depends(require_permission("projects", "edit")),
    db: Session = Depends(get_db),
) -> MessageResponse:
    ensure_project_access(db, ctx, project_id)
    pm = db.scalar(
        select(ProjectMember).where(
            ProjectMember.company_id == ctx.company.id,
            ProjectMember.project_id == project_id,
            ProjectMember.user_id == user_id,
        )
    )
    if pm:
        db.delete(pm)
        db.commit()
    return MessageResponse(message="Collaborateur retiré du chantier.")


@router.delete("/{project_id}", response_model=MessageResponse)
def delete_project(
    project_id: str,
    ctx: AuthContext = Depends(require_permission("projects", "delete")),
    db: Session = Depends(get_db),
) -> MessageResponse:
    project = ensure_project_access(db, ctx, project_id)
    name = project.name
    db.delete(project)
    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "project.delete", f"Suppression du chantier {name}")
    db.commit()
    return MessageResponse(message="Chantier supprimé.")
