from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, generate_id


class ProAuthorization(Base, TimestampMixin):
    """Autorisation de délégation accordé à BâtiSwift Pro pour une entreprise.

    Stocke les scopes accordés et l'état de l'autorisation.
    """

    __tablename__ = "pro_authorizations"
    __table_args__ = (
        UniqueConstraint("company_id", "pro_client_id", name="uq_pro_auth_company_client"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: generate_id("pra"))
    company_id: Mapped[str] = mapped_column(String(64), ForeignKey("companies.id", ondelete="CASCADE"), index=True, nullable=False)
    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    pro_client_id: Mapped[str] = mapped_column(String(128), nullable=False)
    scopes: Mapped[str] = mapped_column(Text, nullable=False, default="[]")  # JSON array
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="active")  # active | revoked
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_user_id: Mapped[str] = mapped_column(String(64), nullable=False)


class ProAuthorizationCode(Base, TimestampMixin):
    """Code d'autorisation à usage unique pour l'échange de jetons."""

    __tablename__ = "pro_authorization_codes"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: generate_id("pac"))
    company_id: Mapped[str] = mapped_column(String(64), ForeignKey("companies.id", ondelete="CASCADE"), index=True, nullable=False)
    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    pro_client_id: Mapped[str] = mapped_column(String(128), nullable=False)
    code_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    scopes: Mapped[str] = mapped_column(Text, nullable=False, default="[]")  # JSON array
    used: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ProDelegatedToken(Base, TimestampMixin):
    """Jeton délégué émis à Pro pour agir au nom d'un utilisateur.

    Le jeton brut n'est stocké que sous forme hashée.
    """

    __tablename__ = "pro_delegated_tokens"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: generate_id("pdt"))
    company_id: Mapped[str] = mapped_column(String(64), ForeignKey("companies.id", ondelete="CASCADE"), index=True, nullable=False)
    user_id: Mapped[str] = mapped_column(String(64), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    pro_client_id: Mapped[str] = mapped_column(String(128), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    scopes: Mapped[str] = mapped_column(Text, nullable=False, default="[]")  # JSON array
    revoked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    refresh_token_hash: Mapped[str | None] = mapped_column(String(128), unique=True, index=True, nullable=True)
    refresh_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class IdempotencyKey(Base):
    """Clé d'idempotence pour éviter les doubles exécutions d'opérations."""

    __tablename__ = "idempotency_keys"

    key: Mapped[str] = mapped_column(String(255), primary_key=True)
    endpoint: Mapped[str] = mapped_column(String(255), nullable=False)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    company_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    request_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    response_status: Mapped[int] = mapped_column(nullable=False)
    response_body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ProServerAuthRateLimit(Base):
    """Compteur de rate limit pour les appels server-to-server Pro.

    Une ligne par couple (remote, pro_client_id), partagée par tous les workers :
    le compteur est incrémenté atomiquement en SQL (UPSERT ``ON CONFLICT``) et
    la fenêtre expire d'elle-même — après ``expires_at``, le compteur redémarre
    à 1 lors de la prochaine requête. Aucune donnée en mémoire de processus.
    """

    __tablename__ = "pro_server_auth_rate_limits"

    bucket_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    remote: Mapped[str] = mapped_column(String(64), nullable=False)
    client_id: Mapped[str] = mapped_column(String(128), nullable=False)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    counter: Mapped[int] = mapped_column(nullable=False, default=0)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)


class MarketplaceLeadLink(Base, TimestampMixin):
    """Lien lead Marketplace ↔ contact Laz (lot E).

    Garantit l'idempotence de la synchro Marketplace→Laz : pour un même
    lead (marketplace_lead_id) et une même entreprise (company_id), un seul
    contact Laz est créé. Une seconde synchro MET À JOUR le contact existant
    au lieu de créer un doublon.
    """

    __tablename__ = "marketplace_lead_links"
    __table_args__ = (
        UniqueConstraint(
            "company_id",
            "marketplace_lead_id",
            name="uq_marketplace_lead_link_company_lead",
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: generate_id("mll"))
    company_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("companies.id", ondelete="CASCADE"), index=True, nullable=False
    )
    marketplace_lead_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    contact_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False
    )
    payload_hash: Mapped[str] = mapped_column(String(128), nullable=False)
