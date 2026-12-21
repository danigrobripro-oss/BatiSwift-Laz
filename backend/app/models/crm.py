from __future__ import annotations

from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TenantMixin, TimestampMixin, generate_id


class Contact(Base, TenantMixin, TimestampMixin):
    """Fiche unifiée client, fournisseur ou les deux."""

    __tablename__ = "contacts"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: generate_id("cnt"))
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    company_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    contact_type: Mapped[str] = mapped_column(String(24), default="client", nullable=False)  # client|supplier|both
    email: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    phone: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    address: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # Lot E : champs d'origine pour la synchro Marketplace→Laz
    source: Mapped[str | None] = mapped_column(String(64), default=None, nullable=True)
    marketplace_lead_id: Mapped[str | None] = mapped_column(String(64), default=None, nullable=True, index=True)
