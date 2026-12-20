from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import AuthContext, ensure_tenant_fk, require_permission
from app.core.errors import AppError
from app.db.session import get_db
from app.models.commercial import Invoice, InvoiceLine, Quote
from app.models.crm import Contact
from app.models.project import Project
from app.schemas.commercial import (
    InvoiceCreate,
    InvoiceLineRead,
    InvoiceRead,
    InvoiceUpdate,
    PaymentRead,
)
from app.schemas.common import MessageResponse
from app.services.audit import log_audit
from app.services.commercial import invoice_paid_amount, invoice_total, next_reference

router = APIRouter(prefix="/invoices", tags=["Factures"])


def _to_invoice_read(inv: Invoice) -> InvoiceRead:
    tot = invoice_total(inv)
    paid = invoice_paid_amount(inv)
    return InvoiceRead(
        id=inv.id,
        company_id=inv.company_id,
        client_id=inv.client_id,
        project_id=inv.project_id,
        quote_id=inv.quote_id,
        reference=inv.reference,
        invoice_type=inv.invoice_type,
        object=inv.object,
        status=inv.status,
        issued_at=inv.issued_at,
        due_date=inv.due_date,
        version=inv.version,
        total=tot,
        paid_amount=paid,
        remaining_amount=max(tot - paid, 0),
        lines=[InvoiceLineRead.model_validate(l) for l in inv.lines],
        payments=[PaymentRead.model_validate(p) for p in inv.payments],
        created_at=inv.created_at,
        updated_at=inv.updated_at,
    )


@router.get("", response_model=list[InvoiceRead])
def list_invoices(
    status_filter: str | None = Query(default=None, alias="status"),
    project_id: str | None = Query(default=None),
    ctx: AuthContext = Depends(require_permission("invoices", "view")),
    db: Session = Depends(get_db),
) -> list[InvoiceRead]:
    stmt = (
        select(Invoice)
        .options(selectinload(Invoice.lines), selectinload(Invoice.payments))
        .where(Invoice.company_id == ctx.company.id)
        .order_by(Invoice.updated_at.desc())
    )
    if status_filter:
        stmt = stmt.where(Invoice.status == status_filter)
    if project_id:
        stmt = stmt.where(Invoice.project_id == project_id)
    return [_to_invoice_read(i) for i in db.scalars(stmt).all()]


@router.post("", response_model=InvoiceRead, status_code=status.HTTP_201_CREATED)
def create_invoice(
    payload: InvoiceCreate,
    ctx: AuthContext = Depends(require_permission("invoices", "create")),
    db: Session = Depends(get_db),
) -> InvoiceRead:
    ref = payload.reference.strip() if payload.reference else next_reference(db, Invoice, ctx.company.id, "FAC")
    if db.scalar(select(Invoice.id).where(Invoice.company_id == ctx.company.id, Invoice.reference == ref)):
        raise AppError("DUPLICATE_REFERENCE", f"La référence {ref} existe déjà.", status_code=409)
    ensure_tenant_fk(db, Contact, payload.client_id, ctx.company.id, "Client")
    ensure_tenant_fk(db, Project, payload.project_id, ctx.company.id, "Chantier")
    ensure_tenant_fk(db, Quote, payload.quote_id, ctx.company.id, "Devis")

    inv = Invoice(
        company_id=ctx.company.id,
        client_id=payload.client_id,
        project_id=payload.project_id,
        quote_id=payload.quote_id,
        reference=ref,
        invoice_type=payload.invoice_type,
        object=payload.object,
        status=payload.status,
        issued_at=payload.issued_at,
        due_date=payload.due_date,
    )
    db.add(inv)
    db.flush()
    for idx, line in enumerate(payload.lines):
        db.add(InvoiceLine(invoice_id=inv.id, position=idx, **line.model_dump()))

    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "invoice.create", f"Création de la facture {ref}")
    db.commit()
    inv = db.scalar(
        select(Invoice)
        .options(selectinload(Invoice.lines), selectinload(Invoice.payments))
        .where(Invoice.id == inv.id)
    )
    return _to_invoice_read(inv)  # type: ignore[arg-type]


@router.get("/{invoice_id}", response_model=InvoiceRead)
def get_invoice(
    invoice_id: str,
    ctx: AuthContext = Depends(require_permission("invoices", "view")),
    db: Session = Depends(get_db),
) -> InvoiceRead:
    inv = db.scalar(
        select(Invoice)
        .options(selectinload(Invoice.lines), selectinload(Invoice.payments))
        .where(Invoice.id == invoice_id, Invoice.company_id == ctx.company.id)
    )
    if not inv:
        raise AppError("INVOICE_NOT_FOUND", "Facture introuvable.", status_code=404)
    return _to_invoice_read(inv)


@router.patch("/{invoice_id}", response_model=InvoiceRead)
def update_invoice(
    invoice_id: str,
    payload: InvoiceUpdate,
    ctx: AuthContext = Depends(require_permission("invoices", "edit")),
    db: Session = Depends(get_db),
) -> InvoiceRead:
    inv = db.scalar(
        select(Invoice)
        .options(selectinload(Invoice.lines), selectinload(Invoice.payments))
        .where(Invoice.id == invoice_id, Invoice.company_id == ctx.company.id)
    )
    if not inv:
        raise AppError("INVOICE_NOT_FOUND", "Facture introuvable.", status_code=404)
    if payload.version is not None and payload.version != inv.version:
        raise AppError("VERSION_CONFLICT", "Cette facture a été modifiée entre-temps.", status_code=409)
    if payload.client_id is not None:
        ensure_tenant_fk(db, Contact, payload.client_id, ctx.company.id, "Client")
    if payload.project_id is not None:
        ensure_tenant_fk(db, Project, payload.project_id, ctx.company.id, "Chantier")

    for k, v in payload.model_dump(exclude_unset=True, exclude={"lines", "version"}).items():
        setattr(inv, k, v)
    if payload.lines is not None:
        inv.lines.clear()
        db.flush()
        for idx, line in enumerate(payload.lines):
            inv.lines.append(InvoiceLine(invoice_id=inv.id, position=idx, **line.model_dump()))
    inv.version += 1
    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "invoice.update", f"Mise à jour facture {inv.reference}")
    db.commit()
    inv = db.scalar(
        select(Invoice)
        .options(selectinload(Invoice.lines), selectinload(Invoice.payments))
        .where(Invoice.id == inv.id)
    )
    return _to_invoice_read(inv)  # type: ignore[arg-type]


@router.delete("/{invoice_id}", response_model=MessageResponse)
def delete_invoice(
    invoice_id: str,
    ctx: AuthContext = Depends(require_permission("invoices", "delete")),
    db: Session = Depends(get_db),
) -> MessageResponse:
    inv = db.scalar(select(Invoice).where(Invoice.id == invoice_id, Invoice.company_id == ctx.company.id))
    if not inv:
        raise AppError("INVOICE_NOT_FOUND", "Facture introuvable.", status_code=404)
    ref = inv.reference
    db.delete(inv)
    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "invoice.delete", f"Suppression facture {ref}")
    db.commit()
    return MessageResponse(message="Facture supprimée.")
