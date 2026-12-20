from __future__ import annotations

from datetime import date
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.finance import Expense, Purchase


def find_linked_expense(db: Session, company_id: str, purchase_id: str) -> Expense | None:
    return db.scalar(
        select(Expense).where(
            Expense.company_id == company_id,
            Expense.source_purchase_id == purchase_id,
        )
    )


def record_purchase_as_expense(db: Session, purchase: Purchase) -> tuple[Expense, bool]:
    """Convertit un achat en dépense de manière strictement idempotente.
    Retourne `(expense, created)`. La contrainte UNIQUE sur `source_purchase_id`
    empêche toute double comptabilisation même en cas d'appels concurrents."""
    existing = find_linked_expense(db, purchase.company_id, purchase.id)
    if existing:
        return existing, False

    expense = Expense(
        company_id=purchase.company_id,
        project_id=purchase.project_id,
        supplier_id=purchase.supplier_id,
        source_purchase_id=purchase.id,
        category="materials",
        label=f"{purchase.reference} — {purchase.description}",
        amount=purchase.amount,
        expense_date=purchase.purchase_date or date.today(),
        note=f"Comptabilisé depuis l'achat {purchase.reference}.",
    )
    db.add(expense)
    if purchase.status == "À commander":
        purchase.status = "Commandé"
    db.flush()
    return expense, True
