from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, JSON, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, generate_id


class Company(Base, TimestampMixin):
    __tablename__ = "companies"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: generate_id("cmp"))
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    trade: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    address: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    email: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    phone: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    website: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    registration: Mapped[str] = mapped_column(String(120), default="", nullable=False)

    # Préférences internationales (langue, devise, dates, nombres, fuseau, unités)
    language: Mapped[str] = mapped_column(String(10), default="fr", nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="EUR", nullable=False)
    date_format: Mapped[str] = mapped_column(String(16), default="fr-FR", nullable=False)
    number_format: Mapped[str] = mapped_column(String(16), default="fr-FR", nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), default="Europe/Paris", nullable=False)
    unit_system: Mapped[str] = mapped_column(String(16), default="metric", nullable=False)

    # Modèle de document & permissions personnalisées
    doc_template: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    role_permissions: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    subscription_plan: Mapped[str] = mapped_column(String(80), default="Laz Essentiel", nullable=False)

    memberships: Mapped[list[Membership]] = relationship(back_populates="company", cascade="all, delete-orphan")


class User(Base, TimestampMixin):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: generate_id("usr"))
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Lien optionnel vers l'identité principale BâtiSwift SSO
    ecosystem_subject: Mapped[str | None] = mapped_column(String(160), unique=True, nullable=True)

    memberships: Mapped[list[Membership]] = relationship(back_populates="user", cascade="all, delete-orphan")


class Membership(Base, TimestampMixin):
    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("company_id", "user_id", name="uq_membership_company_user"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: generate_id("mbr"))
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True, nullable=False)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    role: Mapped[str] = mapped_column(String(32), default="member", nullable=False)
    hourly_rate: Mapped[float] = mapped_column(Numeric(10, 2), default=40, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    company: Mapped[Company] = relationship(back_populates="memberships")
    user: Mapped[User] = relationship(back_populates="memberships")


class Invitation(Base, TimestampMixin):
    __tablename__ = "invitations"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: generate_id("invt"))
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True, nullable=False)
    email: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    role: Mapped[str] = mapped_column(String(32), default="member", nullable=False)
    hourly_rate: Mapped[float] = mapped_column(Numeric(10, 2), default=40, nullable=False)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class RefreshSession(Base, TimestampMixin):
    __tablename__ = "refresh_sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: generate_id("ses"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    company_id: Mapped[str] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True, nullable=False)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SsoTempEntry(Base):
    """Stockage persistant des transactions OIDC et pending links (sans Redis).

    Seul le hash SHA-256 de la clé brute est persisté afin d'éviter toute
    exposition en base tout en garantissant la cohérence multi-workers.
    """

    __tablename__ = "sso_temp_entries"

    key_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True, nullable=False)
