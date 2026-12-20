from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import AuthContext, require_permission
from app.core.errors import AppError
from app.db.session import get_db
from app.models.commercial import Invoice, Payment
from app.schemas.commercial import PaymentCreate, PaymentRead
from app.schemas.common import MessageResponse
from app.services.audit import log_audit
from app.services.commercial import apply_payment, recalc_invoice_status

router = APIRouter(prefix="/payments", tags=["Paiements"])


@router.get("", response_model=list[PaymentRead])
def list_payments(
    invoice_id: str | None = Query(default=None),
    ctx: AuthContext = Depends(require_permission("payments", "view")),
    db: Session = Depends(get_db),
) -> list[PaymentRead]:
    stmt = select(Payment).where(Payment.company_id == ctx.company.id).order_by(Payment.paid_date.desc())
    if invoice_id:
        stmt = stmt.where(Payment.invoice_id == invoice_id)
    return [PaymentRead.model_validate(p) for p in db.scalars(stmt).all()]


@router.post("", response_model=PaymentRead, status_code=status.HTTP_201_CREATED)
def create_payment(
    payload: PaymentCreate,
    ctx: AuthContext = Depends(require_permission("payments", "create")),
    db: Session = Depends(get_db),
) -> PaymentRead:
    invoice = db.scalar(
        select(Invoice)
        .options(selectinload(Invoice.lines), selectinload(Invoice.payments))
        .where(Invoice.id == payload.invoice_id, Invoice.company_id == ctx.company.id)
    )
    if not invoice:
        raise AppError("INVOICE_NOT_FOUND", "Facture associée introuvable.", status_code=404)

    payment = Payment(company_id=ctx.company.id, **payload.model_dump())
    apply_payment(db, invoice, payment)
    log_audit(
        db,
        ctx.company.id,
        ctx.user.id,
        ctx.user.full_name,
        "payment.create",
        f"Paiement de {payment.amount} enregistré sur {invoice.reference}",
    )
    db.commit()
    db.refresh(payment)
    return PaymentRead.model_validate(payment)


@router.delete("/{payment_id}", response_model=MessageResponse)
def delete_payment(
    payment_id: str,
    ctx: AuthContext = Depends(require_permission("payments", "delete")),
    db: Session = Depends(get_db),
) -> MessageResponse:
    payment = db.scalar(select(Payment).where(Payment.id == payment_id, Payment.company_id == ctx.company.id))
    if not payment:
        raise AppError("PAYMENT_NOT_FOUND", "Paiement introuvable.", status_code=404)
    invoice = db.scalar(
        select(Invoice)
        .options(selectinload(Invoice.lines), selectinload(Invoice.payments))
        .where(Invoice.id == payment.invoice_id)
    )
    db.delete(payment)
    db.flush()
    if invoice:
        db.expire(invoice, ["payments"])
        recalc_invoice_status(invoice)
    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "payment.delete", f"Suppression paiement {payment_id}")
    db.commit()
    return MessageResponse(message="Paiement supprimé.")
