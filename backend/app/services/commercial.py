from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.commercial import Invoice, InvoiceLine, Payment, Quote, QuoteLine
from app.models.project import Project, ProjectBudget, ProjectStatusHistory
from app.services.profitability import round_money


def quote_total(quote: Quote) -> Decimal:
    return round_money(
        sum((line.qty * line.unit_price for line in quote.lines), Decimal("0.00"))
    )


def invoice_total(invoice: Invoice) -> Decimal:
    return round_money(
        sum((line.qty * line.unit_price for line in invoice.lines), Decimal("0.00"))
    )


def invoice_paid_amount(invoice: Invoice) -> Decimal:
    return round_money(sum((p.amount for p in invoice.payments), Decimal("0.00")))


def next_reference(db: Session, model: type[Quote] | type[Invoice], company_id: str, prefix: str) -> str:
    year = date.today().year
    count = db.scalar(
        select(func.count()).select_from(model).where(model.company_id == company_id)
    ) or 0
    return f"{prefix}-{year}-{count + 1:03d}"


def recalc_invoice_status(invoice: Invoice) -> None:
    if invoice.status in {"Brouillon", "Annulée"}:
        return
    total = invoice_total(invoice)
    paid = invoice_paid_amount(invoice)
    if total > Decimal("0.00") and paid >= total:
        invoice.status = "Payée"
    elif paid > Decimal("0.00"):
        invoice.status = "Partielle"
    elif invoice.due_date and invoice.due_date < date.today():
        invoice.status = "En retard"
    else:
        invoice.status = "Émise"


def convert_quote_to_project(
    db: Session,
    quote: Quote,
    actor_name: str,
    manager_id: str | None = None,
) -> Project:
    if quote.project_id:
        existing = db.get(Project, quote.project_id)
        if existing and existing.company_id == quote.company_id:
            return existing

    material_sum = round_money(
        sum((l.qty * l.unit_price for l in quote.lines if l.line_type == "material"), Decimal("0.00"))
    )
    service_sum = round_money(
        sum((l.qty * l.unit_price for l in quote.lines if l.line_type != "material"), Decimal("0.00"))
    )
    total = round_money(material_sum + service_sum)

    project = Project(
        company_id=quote.company_id,
        client_id=quote.client_id,
        manager_id=manager_id,
        source_quote_id=quote.id,
        name=quote.object,
        project_type="Chantier issu du devis " + quote.reference,
        status="À préparer",
        progress=0,
        description=quote.notes or f"Créé depuis le devis {quote.reference}.",
    )
    db.add(project)
    db.flush()

    budget = ProjectBudget(
        company_id=quote.company_id,
        project_id=project.id,
        planned_revenue=total,
        materials=round_money(material_sum * Decimal("0.75")),
        labor=round_money(service_sum * Decimal("0.55")),
        planned_hours=round_money((service_sum * Decimal("0.55")) / Decimal("45")) if service_sum > 0 else Decimal("0.00"),
        subcontract=Decimal("0.00"),
        other=Decimal("0.00"),
    )
    db.add(budget)
    db.add(
        ProjectStatusHistory(
            company_id=quote.company_id,
            project_id=project.id,
            status="À préparer",
            changed_by=actor_name,
        )
    )
    quote.project_id = project.id
    if quote.status in {"Brouillon", "Envoyé"}:
        quote.status = "Accepté"
    quote.version += 1
    db.flush()
    return project


def convert_quote_to_invoice(
    db: Session,
    quote: Quote,
    invoice_type: str = "standard",
) -> Invoice:
    if not quote.lines:
        raise AppError("EMPTY_QUOTE", "Le devis ne contient aucune ligne à facturer.", status_code=400)

    today = date.today()
    invoice = Invoice(
        company_id=quote.company_id,
        client_id=quote.client_id,
        project_id=quote.project_id,
        quote_id=quote.id,
        reference=next_reference(db, Invoice, quote.company_id, "FAC"),
        invoice_type=invoice_type,
        object=quote.object,
        status="Brouillon",
        issued_at=today,
        due_date=today + timedelta(days=30),
    )
    db.add(invoice)
    db.flush()

    for idx, qline in enumerate(quote.lines):
        db.add(
            InvoiceLine(
                invoice_id=invoice.id,
                position=idx,
                description=qline.description,
                qty=qline.qty,
                unit=qline.unit,
                unit_price=qline.unit_price,
            )
        )
    db.flush()
    return invoice


def apply_payment(db: Session, invoice: Invoice, payment: Payment) -> None:
    db.add(payment)
    db.flush()
    db.refresh(invoice)
    if invoice.status == "Brouillon":
        invoice.status = "Émise"
    recalc_invoice_status(invoice)
    invoice.version += 1
    db.flush()
