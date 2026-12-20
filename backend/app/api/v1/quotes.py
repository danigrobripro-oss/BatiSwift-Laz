from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import AuthContext, ensure_tenant_fk, require_permission
from app.core.errors import AppError
from app.db.session import get_db
from app.models.commercial import Invoice, Quote, QuoteLine
from app.models.crm import Contact
from app.models.project import Project
from app.schemas.commercial import (
    InvoiceLineRead,
    InvoiceRead,
    PaymentRead,
    QuoteCreate,
    QuoteLineRead,
    QuoteRead,
    QuoteStatusUpdate,
    QuoteUpdate,
)
from app.schemas.common import MessageResponse
from app.schemas.project import ProjectBudgetRead, ProjectRead
from app.services.audit import log_audit
from app.services.commercial import (
    convert_quote_to_invoice,
    convert_quote_to_project,
    invoice_paid_amount,
    invoice_total,
    next_reference,
    quote_total,
)

router = APIRouter(prefix="/quotes", tags=["Devis"])


def _to_quote_read(q: Quote) -> QuoteRead:
    return QuoteRead(
        id=q.id,
        company_id=q.company_id,
        client_id=q.client_id,
        project_id=q.project_id,
        reference=q.reference,
        object=q.object,
        status=q.status,
        valid_until=q.valid_until,
        notes=q.notes,
        version=q.version,
        total=quote_total(q),
        lines=[QuoteLineRead.model_validate(l) for l in q.lines],
        created_at=q.created_at,
        updated_at=q.updated_at,
    )


@router.get("", response_model=list[QuoteRead])
def list_quotes(
    status_filter: str | None = Query(default=None, alias="status"),
    client_id: str | None = Query(default=None),
    ctx: AuthContext = Depends(require_permission("quotes", "view")),
    db: Session = Depends(get_db),
) -> list[QuoteRead]:
    stmt = (
        select(Quote)
        .options(selectinload(Quote.lines))
        .where(Quote.company_id == ctx.company.id)
        .order_by(Quote.updated_at.desc())
    )
    if status_filter:
        stmt = stmt.where(Quote.status == status_filter)
    if client_id:
        stmt = stmt.where(Quote.client_id == client_id)
    return [_to_quote_read(q) for q in db.scalars(stmt).all()]


@router.post("", response_model=QuoteRead, status_code=status.HTTP_201_CREATED)
def create_quote(
    payload: QuoteCreate,
    ctx: AuthContext = Depends(require_permission("quotes", "create")),
    db: Session = Depends(get_db),
) -> QuoteRead:
    ref = payload.reference.strip() if payload.reference else next_reference(db, Quote, ctx.company.id, "DEV")
    if db.scalar(select(Quote.id).where(Quote.company_id == ctx.company.id, Quote.reference == ref)):
        raise AppError("DUPLICATE_REFERENCE", f"La référence {ref} existe déjà.", status_code=409)
    ensure_tenant_fk(db, Contact, payload.client_id, ctx.company.id, "Client")
    ensure_tenant_fk(db, Project, payload.project_id, ctx.company.id, "Chantier")

    quote = Quote(
        company_id=ctx.company.id,
        client_id=payload.client_id,
        project_id=payload.project_id,
        reference=ref,
        object=payload.object,
        status=payload.status,
        valid_until=payload.valid_until,
        notes=payload.notes,
    )
    db.add(quote)
    db.flush()

    for idx, line in enumerate(payload.lines):
        db.add(QuoteLine(quote_id=quote.id, position=idx, **line.model_dump()))

    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "quote.create", f"Création du devis {ref}")
    db.commit()
    quote = db.scalar(select(Quote).options(selectinload(Quote.lines)).where(Quote.id == quote.id))
    return _to_quote_read(quote)  # type: ignore[arg-type]


@router.get("/{quote_id}", response_model=QuoteRead)
def get_quote(
    quote_id: str,
    ctx: AuthContext = Depends(require_permission("quotes", "view")),
    db: Session = Depends(get_db),
) -> QuoteRead:
    quote = db.scalar(
        select(Quote).options(selectinload(Quote.lines)).where(Quote.id == quote_id, Quote.company_id == ctx.company.id)
    )
    if not quote:
        raise AppError("QUOTE_NOT_FOUND", "Devis introuvable.", status_code=404)
    return _to_quote_read(quote)


@router.patch("/{quote_id}", response_model=QuoteRead)
def update_quote(
    quote_id: str,
    payload: QuoteUpdate,
    ctx: AuthContext = Depends(require_permission("quotes", "edit")),
    db: Session = Depends(get_db),
) -> QuoteRead:
    quote = db.scalar(
        select(Quote).options(selectinload(Quote.lines)).where(Quote.id == quote_id, Quote.company_id == ctx.company.id)
    )
    if not quote:
        raise AppError("QUOTE_NOT_FOUND", "Devis introuvable.", status_code=404)
    if payload.version is not None and payload.version != quote.version:
        raise AppError("VERSION_CONFLICT", "Ce devis a été modifié entre-temps.", status_code=409)
    if payload.client_id is not None:
        ensure_tenant_fk(db, Contact, payload.client_id, ctx.company.id, "Client")
    if payload.project_id is not None:
        ensure_tenant_fk(db, Project, payload.project_id, ctx.company.id, "Chantier")

    for k, v in payload.model_dump(exclude_unset=True, exclude={"lines", "version"}).items():
        setattr(quote, k, v)

    if payload.lines is not None:
        quote.lines.clear()
        db.flush()
        for idx, line in enumerate(payload.lines):
            quote.lines.append(QuoteLine(quote_id=quote.id, position=idx, **line.model_dump()))

    quote.version += 1
    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "quote.update", f"Mise à jour du devis {quote.reference}")
    db.commit()
    quote = db.scalar(select(Quote).options(selectinload(Quote.lines)).where(Quote.id == quote.id))
    return _to_quote_read(quote)  # type: ignore[arg-type]


@router.patch("/{quote_id}/status", response_model=QuoteRead)
def update_quote_status(
    quote_id: str,
    payload: QuoteStatusUpdate,
    ctx: AuthContext = Depends(require_permission("quotes", "edit")),
    db: Session = Depends(get_db),
) -> QuoteRead:
    quote = db.scalar(
        select(Quote).options(selectinload(Quote.lines)).where(Quote.id == quote_id, Quote.company_id == ctx.company.id)
    )
    if not quote:
        raise AppError("QUOTE_NOT_FOUND", "Devis introuvable.", status_code=404)
    quote.status = payload.status
    quote.version += 1
    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "quote.status", f"Devis {quote.reference} → {quote.status}")
    db.commit()
    return _to_quote_read(quote)


@router.post("/{quote_id}/convert-to-project", response_model=ProjectRead, status_code=status.HTTP_201_CREATED)
def quote_to_project(
    quote_id: str,
    ctx: AuthContext = Depends(require_permission("projects", "create")),
    db: Session = Depends(get_db),
) -> ProjectRead:
    quote = db.scalar(
        select(Quote).options(selectinload(Quote.lines)).where(Quote.id == quote_id, Quote.company_id == ctx.company.id)
    )
    if not quote:
        raise AppError("QUOTE_NOT_FOUND", "Devis introuvable.", status_code=404)
    project = convert_quote_to_project(db, quote, ctx.user.full_name, manager_id=ctx.user.id)
    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "quote.convert_project", f"Devis {quote.reference} converti en chantier {project.name}")
    db.commit()
    project = db.scalar(
        select(Project)
        .options(selectinload(Project.budget), selectinload(Project.members))
        .where(Project.id == project.id)
    )
    return ProjectRead(
        id=project.id,  # type: ignore[union-attr]
        company_id=project.company_id,  # type: ignore[union-attr]
        client_id=project.client_id,  # type: ignore[union-attr]
        manager_id=project.manager_id,  # type: ignore[union-attr]
        source_quote_id=project.source_quote_id,  # type: ignore[union-attr]
        name=project.name,  # type: ignore[union-attr]
        project_type=project.project_type,  # type: ignore[union-attr]
        address=project.address,  # type: ignore[union-attr]
        start_date=project.start_date,  # type: ignore[union-attr]
        end_date=project.end_date,  # type: ignore[union-attr]
        status=project.status,  # type: ignore[union-attr]
        progress=project.progress,  # type: ignore[union-attr]
        restrict_access=project.restrict_access,  # type: ignore[union-attr]
        description=project.description,  # type: ignore[union-attr]
        version=project.version,  # type: ignore[union-attr]
        budget=ProjectBudgetRead.model_validate(project.budget) if project and project.budget else None,
        member_ids=[m.user_id for m in project.members] if project else [],
        created_at=project.created_at,  # type: ignore[union-attr]
        updated_at=project.updated_at,  # type: ignore[union-attr]
    )


@router.post("/{quote_id}/convert-to-invoice", response_model=InvoiceRead, status_code=status.HTTP_201_CREATED)
def quote_to_invoice(
    quote_id: str,
    invoice_type: str = Query(default="standard", pattern="^(standard|deposit|intermediate|final)$"),
    ctx: AuthContext = Depends(require_permission("invoices", "create")),
    db: Session = Depends(get_db),
) -> InvoiceRead:
    quote = db.scalar(
        select(Quote).options(selectinload(Quote.lines)).where(Quote.id == quote_id, Quote.company_id == ctx.company.id)
    )
    if not quote:
        raise AppError("QUOTE_NOT_FOUND", "Devis introuvable.", status_code=404)
    invoice = convert_quote_to_invoice(db, quote, invoice_type=invoice_type)
    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "quote.convert_invoice", f"Devis {quote.reference} converti en facture {invoice.reference}")
    db.commit()
    invoice = db.scalar(
        select(Invoice)
        .options(selectinload(Invoice.lines), selectinload(Invoice.payments))
        .where(Invoice.id == invoice.id)
    )
    tot = invoice_total(invoice)  # type: ignore[arg-type]
    paid = invoice_paid_amount(invoice)  # type: ignore[arg-type]
    return InvoiceRead(
        id=invoice.id,  # type: ignore[union-attr]
        company_id=invoice.company_id,  # type: ignore[union-attr]
        client_id=invoice.client_id,  # type: ignore[union-attr]
        project_id=invoice.project_id,  # type: ignore[union-attr]
        quote_id=invoice.quote_id,  # type: ignore[union-attr]
        reference=invoice.reference,  # type: ignore[union-attr]
        invoice_type=invoice.invoice_type,  # type: ignore[union-attr]
        object=invoice.object,  # type: ignore[union-attr]
        status=invoice.status,  # type: ignore[union-attr]
        issued_at=invoice.issued_at,  # type: ignore[union-attr]
        due_date=invoice.due_date,  # type: ignore[union-attr]
        version=invoice.version,  # type: ignore[union-attr]
        total=tot,
        paid_amount=paid,
        remaining_amount=max(tot - paid, 0),
        lines=[InvoiceLineRead.model_validate(l) for l in invoice.lines],  # type: ignore[union-attr]
        payments=[PaymentRead.model_validate(p) for p in invoice.payments],  # type: ignore[union-attr]
        created_at=invoice.created_at,  # type: ignore[union-attr]
        updated_at=invoice.updated_at,  # type: ignore[union-attr]
    )


@router.delete("/{quote_id}", response_model=MessageResponse)
def delete_quote(
    quote_id: str,
    ctx: AuthContext = Depends(require_permission("quotes", "delete")),
    db: Session = Depends(get_db),
) -> MessageResponse:
    quote = db.scalar(select(Quote).where(Quote.id == quote_id, Quote.company_id == ctx.company.id))
    if not quote:
        raise AppError("QUOTE_NOT_FOUND", "Devis introuvable.", status_code=404)
    ref = quote.reference
    db.delete(quote)
    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "quote.delete", f"Suppression du devis {ref}")
    db.commit()
    return MessageResponse(message="Devis supprimé.")
