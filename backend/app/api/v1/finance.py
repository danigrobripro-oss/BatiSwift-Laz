from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import AuthContext, ensure_tenant_fk, require_permission
from app.core.errors import AppError
from app.db.session import get_db
from app.models.commercial import Invoice
from app.models.crm import Contact
from app.models.finance import Expense
from app.models.planning import TimeEntry
from app.models.project import Project
from app.schemas.common import MessageResponse
from app.schemas.finance import ExpenseCreate, ExpenseRead, ExpenseUpdate
from app.services.audit import log_audit
from app.services.commercial import invoice_paid_amount, invoice_total
from app.services.profitability import round_money

router = APIRouter(tags=["Finances & Dépenses"])


@router.get("/finance/summary")
def finance_summary(
    ctx: AuthContext = Depends(require_permission("finance", "view")),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    invoices = db.scalars(
        select(Invoice)
        .options(selectinload(Invoice.lines), selectinload(Invoice.payments))
        .where(Invoice.company_id == ctx.company.id)
    ).all()
    invoiced = sum((invoice_total(i) for i in invoices if i.status != "Annulée"), Decimal("0.00"))
    collected = sum((invoice_paid_amount(i) for i in invoices if i.status != "Annulée"), Decimal("0.00"))

    expenses = db.scalars(select(Expense).where(Expense.company_id == ctx.company.id)).all()
    by_category: dict[str, Decimal] = {}
    total_expenses = Decimal("0.00")
    for e in expenses:
        total_expenses += e.amount
        by_category[e.category] = by_category.get(e.category, Decimal("0.00")) + e.amount

    labor_from_hours = sum(
        (t.hours * t.hourly_rate for t in db.scalars(select(TimeEntry).where(TimeEntry.company_id == ctx.company.id)).all()),
        Decimal("0.00"),
    )

    total_costs = round_money(total_expenses + labor_from_hours)
    return {
        "invoiced_total": str(round_money(invoiced)),
        "collected_total": str(round_money(collected)),
        "outstanding_total": str(round_money(invoiced - collected)),
        "expenses_total": str(round_money(total_expenses)),
        "labor_cost_from_hours": str(round_money(labor_from_hours)),
        "total_costs": str(total_costs),
        "operating_balance": str(round_money(collected - total_costs)),
        "expenses_by_category": {k: str(round_money(v)) for k, v in by_category.items()},
        "note": "Indicateurs de gestion interne avant fiscalité et comptabilité réglementaire.",
    }


@router.get("/expenses", response_model=list[ExpenseRead])
def list_expenses(
    project_id: str | None = Query(default=None),
    category: str | None = Query(default=None),
    ctx: AuthContext = Depends(require_permission("finance", "view")),
    db: Session = Depends(get_db),
) -> list[ExpenseRead]:
    stmt = select(Expense).where(Expense.company_id == ctx.company.id).order_by(Expense.expense_date.desc())
    if project_id:
        stmt = stmt.where(Expense.project_id == project_id)
    if category:
        stmt = stmt.where(Expense.category == category)
    return [ExpenseRead.model_validate(e) for e in db.scalars(stmt).all()]


@router.post("/expenses", response_model=ExpenseRead, status_code=status.HTTP_201_CREATED)
def create_expense(
    payload: ExpenseCreate,
    ctx: AuthContext = Depends(require_permission("finance", "create")),
    db: Session = Depends(get_db),
) -> ExpenseRead:
    ensure_tenant_fk(db, Project, payload.project_id, ctx.company.id, "Chantier")
    ensure_tenant_fk(db, Contact, payload.supplier_id, ctx.company.id, "Fournisseur")
    expense = Expense(company_id=ctx.company.id, **payload.model_dump())
    db.add(expense)
    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "expense.create", f"Dépense {expense.label} ({expense.amount})")
    db.commit()
    db.refresh(expense)
    return ExpenseRead.model_validate(expense)


@router.patch("/expenses/{expense_id}", response_model=ExpenseRead)
def update_expense(
    expense_id: str,
    payload: ExpenseUpdate,
    ctx: AuthContext = Depends(require_permission("finance", "edit")),
    db: Session = Depends(get_db),
) -> ExpenseRead:
    expense = db.scalar(select(Expense).where(Expense.id == expense_id, Expense.company_id == ctx.company.id))
    if not expense:
        raise AppError("EXPENSE_NOT_FOUND", "Dépense introuvable.", status_code=404)
    if payload.project_id is not None:
        ensure_tenant_fk(db, Project, payload.project_id, ctx.company.id, "Chantier")
    if payload.supplier_id is not None:
        ensure_tenant_fk(db, Contact, payload.supplier_id, ctx.company.id, "Fournisseur")
    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(expense, k, v)
    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "expense.update", f"Mise à jour dépense {expense.label}")
    db.commit()
    db.refresh(expense)
    return ExpenseRead.model_validate(expense)


@router.delete("/expenses/{expense_id}", response_model=MessageResponse)
def delete_expense(
    expense_id: str,
    ctx: AuthContext = Depends(require_permission("finance", "delete")),
    db: Session = Depends(get_db),
) -> MessageResponse:
    expense = db.scalar(select(Expense).where(Expense.id == expense_id, Expense.company_id == ctx.company.id))
    if not expense:
        raise AppError("EXPENSE_NOT_FOUND", "Dépense introuvable.", status_code=404)
    label = expense.label
    db.delete(expense)
    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "expense.delete", f"Suppression dépense {label}")
    db.commit()
    return MessageResponse(message="Dépense supprimée.")
