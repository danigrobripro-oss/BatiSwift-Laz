from __future__ import annotations

from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import AuthContext, filter_visible_project_ids, has_context_permission, require_permission
from app.db.session import get_db
from app.models.commercial import Invoice, Quote
from app.models.crm import Contact
from app.models.finance import Expense
from app.models.planning import Task, TimeEntry
from app.models.project import Project
from app.services.commercial import invoice_paid_amount, invoice_total, quote_total
from app.services.profitability import round_money

router = APIRouter(prefix="/dashboard", tags=["Tableau de bord"])


def _can_view(ctx: AuthContext, module: str) -> bool:
    return has_context_permission(ctx, module, "view")


@router.get("/summary")
def dashboard_summary(
    ctx: AuthContext = Depends(require_permission("dashboard", "view")),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    visible_ids = filter_visible_project_ids(db, ctx)
    can_view_projects = _can_view(ctx, "projects")
    can_view_planning = _can_view(ctx, "planning")

    projects = []
    if can_view_projects:
        projects = db.scalars(select(Project).where(Project.company_id == ctx.company.id)).all()
        if visible_ids is not None:
            projects = [p for p in projects if p.id in visible_ids]
    active_projects = [p for p in projects if p.status not in {"Terminé", "Clôturé", "Annulé"}]

    contacts_count = (
        len(db.scalars(select(Contact.id).where(Contact.company_id == ctx.company.id)).all())
        if _can_view(ctx, "contacts")
        else 0
    )

    quotes_open_count: int | None = None
    quotes_open_value: str | None = None
    if _can_view(ctx, "quotes"):
        quotes = db.scalars(
            select(Quote).options(selectinload(Quote.lines)).where(Quote.company_id == ctx.company.id)
        ).all()
        open_quotes = [q for q in quotes if q.status in {"Brouillon", "À envoyer", "Envoyé"}]
        quotes_open_count = len(open_quotes)
        quotes_open_value = str(round_money(sum((quote_total(q) for q in open_quotes), Decimal("0.00"))))

    invoiced_str: str | None = None
    collected_str: str | None = None
    outstanding_str: str | None = None
    overdue_str: str | None = None
    if _can_view(ctx, "invoices"):
        invoices = db.scalars(
            select(Invoice)
            .options(selectinload(Invoice.lines), selectinload(Invoice.payments))
            .where(Invoice.company_id == ctx.company.id)
        ).all()
        invoiced_total = Decimal("0.00")
        collected_total = Decimal("0.00")
        overdue_total = Decimal("0.00")
        today = date.today()
        for inv in invoices:
            if inv.status == "Annulée":
                continue
            tot = invoice_total(inv)
            paid = invoice_paid_amount(inv)
            invoiced_total += tot
            collected_total += paid
            if inv.due_date and inv.due_date < today and paid < tot:
                overdue_total += tot - paid
        invoiced_str = str(round_money(invoiced_total))
        collected_str = str(round_money(collected_total))
        outstanding_str = str(round_money(invoiced_total - collected_total))
        overdue_str = str(round_money(overdue_total))

    expenses_str: str | None = None
    if _can_view(ctx, "finance"):
        expenses = db.scalars(select(Expense).where(Expense.company_id == ctx.company.id)).all()
        if visible_ids is not None:
            expenses = [e for e in expenses if e.project_id is None or e.project_id in visible_ids]
        expenses_str = str(round_money(sum((e.amount for e in expenses), Decimal("0.00"))))

    time_entries = []
    if can_view_planning or _can_view(ctx, "profitability") or _can_view(ctx, "finance"):
        time_entries = db.scalars(select(TimeEntry).where(TimeEntry.company_id == ctx.company.id)).all()
        if visible_ids is not None:
            time_entries = [t for t in time_entries if t.project_id in visible_ids]
    total_hours = round_money(sum((t.hours for t in time_entries), Decimal("0.00"))) if can_view_planning else Decimal("0.00")
    labor_cost_str: str | None = (
        str(round_money(sum((t.hours * t.hourly_rate for t in time_entries), Decimal("0.00"))))
        if _can_view(ctx, "profitability") or _can_view(ctx, "finance")
        else None
    )

    tasks = []
    if can_view_planning:
        tasks = db.scalars(select(Task).where(Task.company_id == ctx.company.id)).all()
        if visible_ids is not None:
            tasks = [t for t in tasks if t.project_id is None or t.project_id in visible_ids]
    open_tasks = [t for t in tasks if t.status != "Terminée"]

    return {
        "projects_total": len(projects),
        "projects_active": len(active_projects),
        "contacts_total": contacts_count,
        "quotes_open_count": quotes_open_count,
        "quotes_open_value": quotes_open_value,
        "invoiced_total": invoiced_str,
        "collected_total": collected_str,
        "outstanding_total": outstanding_str,
        "overdue_total": overdue_str,
        "expenses_total": expenses_str,
        "hours_total": str(total_hours),
        "labor_cost_total": labor_cost_str,
        "open_tasks_count": len(open_tasks),
    }
