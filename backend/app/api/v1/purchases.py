from __future__ import annotations

from datetime import date
from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, ensure_tenant_fk, require_permission
from app.core.errors import AppError
from app.db.session import get_db
from app.models.crm import Contact
from app.models.finance import Expense, Purchase
from app.models.project import Project
from app.schemas.common import MessageResponse
from app.schemas.finance import ExpenseRead, PurchaseCreate, PurchaseRead, PurchaseUpdate
from app.services.audit import log_audit
from app.services.purchases import find_linked_expense, record_purchase_as_expense

router = APIRouter(prefix="/purchases", tags=["Achats & Approvisionnements"])


def _to_purchase_read(db: Session, purchase: Purchase) -> PurchaseRead:
    linked = find_linked_expense(db, purchase.company_id, purchase.id)
    return PurchaseRead(
        id=purchase.id,
        company_id=purchase.company_id,
        supplier_id=purchase.supplier_id,
        project_id=purchase.project_id,
        reference=purchase.reference,
        description=purchase.description,
        qty=purchase.qty,
        unit=purchase.unit,
        amount=purchase.amount,
        status=purchase.status,
        purchase_date=purchase.purchase_date,
        recorded_expense_id=linked.id if linked else None,
        created_at=purchase.created_at,
        updated_at=purchase.updated_at,
    )


@router.get("", response_model=list[PurchaseRead])
def list_purchases(
    project_id: str | None = Query(default=None),
    ctx: AuthContext = Depends(require_permission("purchases", "view")),
    db: Session = Depends(get_db),
) -> list[PurchaseRead]:
    stmt = select(Purchase).where(Purchase.company_id == ctx.company.id).order_by(Purchase.created_at.desc())
    if project_id:
        stmt = stmt.where(Purchase.project_id == project_id)
    return [_to_purchase_read(db, p) for p in db.scalars(stmt).all()]


@router.post("", response_model=PurchaseRead, status_code=status.HTTP_201_CREATED)
def create_purchase(
    payload: PurchaseCreate,
    ctx: AuthContext = Depends(require_permission("purchases", "create")),
    db: Session = Depends(get_db),
) -> PurchaseRead:
    if payload.reference:
        ref = payload.reference.strip()
    else:
        count = db.scalar(select(func.count()).select_from(Purchase).where(Purchase.company_id == ctx.company.id)) or 0
        ref = f"ACH-{date.today().year}-{count + 1:03d}"

    if db.scalar(select(Purchase.id).where(Purchase.company_id == ctx.company.id, Purchase.reference == ref)):
        raise AppError("DUPLICATE_REFERENCE", f"La référence {ref} existe déjà.", status_code=409)
    ensure_tenant_fk(db, Contact, payload.supplier_id, ctx.company.id, "Fournisseur")
    ensure_tenant_fk(db, Project, payload.project_id, ctx.company.id, "Chantier")

    purchase = Purchase(
        company_id=ctx.company.id,
        reference=ref,
        **payload.model_dump(exclude={"reference"}),
    )
    db.add(purchase)
    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "purchase.create", f"Création achat {ref}")
    db.commit()
    db.refresh(purchase)
    return _to_purchase_read(db, purchase)


@router.patch("/{purchase_id}", response_model=PurchaseRead)
def update_purchase(
    purchase_id: str,
    payload: PurchaseUpdate,
    ctx: AuthContext = Depends(require_permission("purchases", "edit")),
    db: Session = Depends(get_db),
) -> PurchaseRead:
    purchase = db.scalar(select(Purchase).where(Purchase.id == purchase_id, Purchase.company_id == ctx.company.id))
    if not purchase:
        raise AppError("PURCHASE_NOT_FOUND", "Achat introuvable.", status_code=404)
    if payload.supplier_id is not None:
        ensure_tenant_fk(db, Contact, payload.supplier_id, ctx.company.id, "Fournisseur")
    if payload.project_id is not None:
        ensure_tenant_fk(db, Project, payload.project_id, ctx.company.id, "Chantier")
    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(purchase, k, v)
    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "purchase.update", f"Mise à jour achat {purchase.reference}")
    db.commit()
    db.refresh(purchase)
    return _to_purchase_read(db, purchase)


@router.post("/{purchase_id}/record-expense", response_model=ExpenseRead)
def purchase_to_expense(
    purchase_id: str,
    ctx: AuthContext = Depends(require_permission("finance", "create")),
    db: Session = Depends(get_db),
) -> ExpenseRead:
    purchase = db.scalar(select(Purchase).where(Purchase.id == purchase_id, Purchase.company_id == ctx.company.id))
    if not purchase:
        raise AppError("PURCHASE_NOT_FOUND", "Achat introuvable.", status_code=404)
    try:
        expense, created = record_purchase_as_expense(db, purchase)
        if created:
            log_audit(
                db,
                ctx.company.id,
                ctx.user.id,
                ctx.user.full_name,
                "purchase.record_expense",
                f"Achat {purchase.reference} comptabilisé en dépense (sans double comptage)",
            )
            db.commit()
            db.refresh(expense)
    except IntegrityError:
        db.rollback()
        existing = find_linked_expense(db, ctx.company.id, purchase.id)
        if not existing:
            raise
        expense = existing
    return ExpenseRead.model_validate(expense)


@router.delete("/{purchase_id}", response_model=MessageResponse)
def delete_purchase(
    purchase_id: str,
    ctx: AuthContext = Depends(require_permission("purchases", "delete")),
    db: Session = Depends(get_db),
) -> MessageResponse:
    purchase = db.scalar(select(Purchase).where(Purchase.id == purchase_id, Purchase.company_id == ctx.company.id))
    if not purchase:
        raise AppError("PURCHASE_NOT_FOUND", "Achat introuvable.", status_code=404)
    ref = purchase.reference
    db.delete(purchase)
    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "purchase.delete", f"Suppression achat {ref}")
    db.commit()
    return MessageResponse(message="Achat supprimé.")
