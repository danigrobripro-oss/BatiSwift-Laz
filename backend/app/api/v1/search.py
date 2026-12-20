from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, filter_visible_project_ids, get_auth_context
from app.core.permissions import has_permission
from app.db.session import get_db
from app.models.collaboration import Document
from app.models.commercial import Invoice, Quote
from app.models.crm import Contact
from app.models.planning import Task
from app.models.project import Project

router = APIRouter(prefix="/search", tags=["Recherche globale"])


def _can(ctx: AuthContext, module: str) -> bool:
    custom = ctx.company.role_permissions.get(ctx.membership.role) if isinstance(ctx.company.role_permissions, dict) else None
    return has_permission(ctx.membership.role, module, "view", custom)


@router.get("")
def global_search(
    q: str = Query(min_length=1, max_length=120),
    ctx: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> dict[str, list[dict[str, str]]]:
    pattern = f"%{q.strip()}%"
    results: dict[str, list[dict[str, str]]] = {
        "contacts": [],
        "projects": [],
        "quotes": [],
        "invoices": [],
        "tasks": [],
        "documents": [],
    }
    visible_ids = filter_visible_project_ids(db, ctx)

    if _can(ctx, "contacts"):
        for c in db.scalars(
            select(Contact)
            .where(
                Contact.company_id == ctx.company.id,
                or_(Contact.name.ilike(pattern), Contact.company_name.ilike(pattern), Contact.email.ilike(pattern)),
            )
            .limit(8)
        ).all():
            results["contacts"].append({"id": c.id, "label": c.name, "meta": c.contact_type, "page": "contacts"})

    if _can(ctx, "projects"):
        rows = db.scalars(
            select(Project)
            .where(
                Project.company_id == ctx.company.id,
                or_(Project.name.ilike(pattern), Project.address.ilike(pattern)),
            )
            .limit(12)
        ).all()
        for p in rows:
            if visible_ids is None or p.id in visible_ids:
                results["projects"].append({"id": p.id, "label": p.name, "meta": p.status, "page": "projects"})

    if _can(ctx, "quotes"):
        for qt in db.scalars(
            select(Quote)
            .where(
                Quote.company_id == ctx.company.id,
                or_(Quote.reference.ilike(pattern), Quote.object.ilike(pattern)),
            )
            .limit(8)
        ).all():
            results["quotes"].append({"id": qt.id, "label": f"{qt.reference} — {qt.object}", "meta": qt.status, "page": "commercial"})

    if _can(ctx, "invoices"):
        for inv in db.scalars(
            select(Invoice)
            .where(
                Invoice.company_id == ctx.company.id,
                or_(Invoice.reference.ilike(pattern), Invoice.object.ilike(pattern)),
            )
            .limit(8)
        ).all():
            results["invoices"].append({"id": inv.id, "label": f"{inv.reference} — {inv.object}", "meta": inv.status, "page": "commercial"})

    if _can(ctx, "planning"):
        for t in db.scalars(
            select(Task).where(Task.company_id == ctx.company.id, Task.title.ilike(pattern)).limit(8)
        ).all():
            if visible_ids is None or t.project_id is None or t.project_id in visible_ids:
                results["tasks"].append({"id": t.id, "label": t.title, "meta": t.status, "page": "planning"})

    if _can(ctx, "documents"):
        for d in db.scalars(
            select(Document).where(Document.company_id == ctx.company.id, Document.name.ilike(pattern)).limit(8)
        ).all():
            results["documents"].append({"id": d.id, "label": d.name, "meta": d.doc_type, "page": "documents"})

    return results
