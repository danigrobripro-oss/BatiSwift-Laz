"""Tables d'intégration BâtiSwift Pro : autorisations, jetons délégués, idempotency

Revision ID: 0002_pro_integration
Revises: 0001_initial_schema
Create Date: 2025-01-20
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0002_pro_integration"
down_revision: Union[str, None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    ]


def upgrade() -> None:
    # Table des autorisations Pro persistantes
    op.create_table(
        "pro_authorizations",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("company_id", sa.String(64), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(64), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("pro_client_id", sa.String(128), nullable=False),
        sa.Column("scopes", sa.Text(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="active"),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_user_id", sa.String(64), nullable=False),
        sa.UniqueConstraint("company_id", "pro_client_id", name="uq_pro_auth_company_client"),
        * _timestamps(),
    )
    op.create_index("idx_pro_auth_company", "pro_authorizations", ["company_id"])
    op.create_index("idx_pro_auth_user", "pro_authorizations", ["user_id"])

    # Table des codes d'autorisation à usage unique
    op.create_table(
        "pro_authorization_codes",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("company_id", sa.String(64), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(64), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("pro_client_id", sa.String(128), nullable=False),
        sa.Column("code_hash", sa.String(128), nullable=False, unique=True),
        sa.Column("scopes", sa.Text(), nullable=False),
        sa.Column("used", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        *_timestamps(),
    )
    op.create_index("idx_pro_auth_code_hash", "pro_authorization_codes", ["code_hash"])
    op.create_index("idx_pro_auth_code_company", "pro_authorization_codes", ["company_id"])

    # Table des jetons délégués Pro
    op.create_table(
        "pro_delegated_tokens",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("company_id", sa.String(64), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(64), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("pro_client_id", sa.String(128), nullable=False),
        sa.Column("token_hash", sa.String(128), nullable=False, unique=True),
        sa.Column("scopes", sa.Text(), nullable=False),
        sa.Column("revoked", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        *_timestamps(),
    )
    op.create_index("idx_pro_delegated_hash", "pro_delegated_tokens", ["token_hash"])
    op.create_index("idx_pro_delegated_company", "pro_delegated_tokens", ["company_id"])

    # Table d'idempotency pour éviter les doubles exécutions
    op.create_table(
        "idempotency_keys",
        sa.Column("key", sa.String(255), primary_key=True),
        sa.Column("endpoint", sa.String(255), nullable=False),
        sa.Column("user_id", sa.String(64), nullable=False),
        sa.Column("company_id", sa.String(64), nullable=False),
        sa.Column("request_hash", sa.String(128), nullable=False),
        sa.Column("response_status", sa.Integer(), nullable=False),
        sa.Column("response_body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("idx_idempotency_company", "idempotency_keys", ["company_id"])
    op.create_index("idx_idempotency_expires", "idempotency_keys", ["expires_at"])


def downgrade() -> None:
    op.drop_index("idx_idempotency_expires", table_name="idempotency_keys")
    op.drop_index("idx_idempotency_company", table_name="idempotency_keys")
    op.drop_table("idempotency_keys")

    op.drop_index("idx_pro_delegated_company", table_name="pro_delegated_tokens")
    op.drop_index("idx_pro_delegated_hash", table_name="pro_delegated_tokens")
    op.drop_table("pro_delegated_tokens")

    op.drop_index("idx_pro_auth_code_company", table_name="pro_authorization_codes")
    op.drop_index("idx_pro_auth_code_hash", table_name="pro_authorization_codes")
    op.drop_table("pro_authorization_codes")

    op.drop_index("idx_pro_auth_user", table_name="pro_authorizations")
    op.drop_index("idx_pro_auth_company", table_name="pro_authorizations")
    op.drop_table("pro_authorizations")
