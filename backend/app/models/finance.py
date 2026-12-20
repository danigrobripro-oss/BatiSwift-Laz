from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import Date, ForeignKey, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TenantMixin, TimestampMixin, generate_id


class Purchase(Base, TenantMixin, TimestampMixin):
    """Processus d'approvisionnement distinct d'une dépense."""

    __tablename__ = "purchases"
    __table_args__ = (UniqueConstraint("company_id", "reference", name="uq_purchase_company_ref"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: generate_id("pur"))
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True, nullable=False)
    supplier_id: Mapped[str | None] = mapped_column(ForeignKey("contacts.id", ondelete="SET NULL"), index=True, nullable=True)
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), index=True, nullable=True)

    reference: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str] = mapped_column(String(400), nullable=False)
    qty: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=Decimal("1.000"), nullable=False)
    unit: Mapped[str] = mapped_column(String(24), default="lot", nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="À commander", nullable=False)
    purchase_date: Mapped[date | None] = mapped_column(Date, nullable=True)


class Expense(Base, TenantMixin, TimestampMixin):
    """Dépense comptabilisée dans la rentabilité chantier ou les frais généraux.
    Contrainte UNIQUE sur source_purchase_id : interdit strictement toute double comptabilisation."""

    __tablename__ = "expenses"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: generate_id("exp"))
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True, nullable=False)
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), index=True, nullable=True)
    supplier_id: Mapped[str | None] = mapped_column(ForeignKey("contacts.id", ondelete="SET NULL"), nullable=True)
    source_purchase_id: Mapped[str | None] = mapped_column(
        ForeignKey("purchases.id", ondelete="SET NULL"), unique=True, nullable=True
    )

    category: Mapped[str] = mapped_column(String(32), default="other", nullable=False)  # materials|labor|subcontract|overhead|other
    label: Mapped[str] = mapped_column(String(255), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    expense_date: Mapped[date] = mapped_column(Date, nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
