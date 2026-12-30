"""Ajoute le refresh token rotatif hashé sur pro_delegated_tokens.

Revision ID: 0005_pro_delegated_refresh
Revises: 0004_server_auth_rate_limit
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0005_pro_delegated_refresh"
down_revision: Union[str, None] = "0004_server_auth_rate_limit"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INDEX_NAME = "ix_pro_delegated_tokens_refresh_token_hash"


def _columns(table_name: str) -> set[str]:
    return {col["name"] for col in sa.inspect(op.get_bind()).get_columns(table_name)}


def _indexes(table_name: str) -> set[str]:
    return {idx["name"] for idx in sa.inspect(op.get_bind()).get_indexes(table_name)}


def upgrade() -> None:
    bind = op.get_bind()
    if "pro_delegated_tokens" not in sa.inspect(bind).get_table_names():
        return
    cols = _columns("pro_delegated_tokens")
    if "refresh_token_hash" not in cols:
        op.add_column(
            "pro_delegated_tokens",
            sa.Column("refresh_token_hash", sa.String(length=128), nullable=True),
        )
    if "refresh_expires_at" not in cols:
        op.add_column(
            "pro_delegated_tokens",
            sa.Column("refresh_expires_at", sa.DateTime(timezone=True), nullable=True),
        )
    if INDEX_NAME not in _indexes("pro_delegated_tokens"):
        op.create_index(
            INDEX_NAME,
            "pro_delegated_tokens",
            ["refresh_token_hash"],
            unique=True,
        )


def downgrade() -> None:
    bind = op.get_bind()
    if "pro_delegated_tokens" not in sa.inspect(bind).get_table_names():
        return
    if INDEX_NAME in _indexes("pro_delegated_tokens"):
        op.drop_index(INDEX_NAME, table_name="pro_delegated_tokens")
    cols = _columns("pro_delegated_tokens")
    if "refresh_expires_at" in cols:
        op.drop_column("pro_delegated_tokens", "refresh_expires_at")
    if "refresh_token_hash" in cols:
        op.drop_column("pro_delegated_tokens", "refresh_token_hash")
