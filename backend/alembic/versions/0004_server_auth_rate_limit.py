"""Rate limit server-to-server Pro partagé entre workers.

Ajoute la table pro_server_auth_rate_limits : un compteur par couple
(remote, pro_client_id), incrémenté atomiquement en SQL (UPSERT) avec
expiration de fenêtre. Remplace le compteur en mémoire par process.

Revision ID: 0004_server_auth_rate_limit
Revises: 0003_marketplace_sync
Create Date: 2025-01-22
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0004_server_auth_rate_limit"
down_revision: Union[str, None] = "0003_marketplace_sync"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(table_name: str) -> bool:
    return table_name in sa.inspect(op.get_bind()).get_table_names()


def upgrade() -> None:
    if not _table_exists("pro_server_auth_rate_limits"):
        op.create_table(
            "pro_server_auth_rate_limits",
            sa.Column("bucket_key", sa.String(128), primary_key=True),
            sa.Column("remote", sa.String(64), nullable=False),
            sa.Column("client_id", sa.String(128), nullable=False),
            sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
            sa.Column("counter", sa.Integer(), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        )
    existing_indexes = sa.inspect(op.get_bind()).get_indexes(
        "pro_server_auth_rate_limits"
    )
    if not any(
        item.get("column_names") == ["expires_at"]
        for item in existing_indexes
    ):
        op.create_index(
            "idx_pro_server_auth_rate_limits_expires_at",
            "pro_server_auth_rate_limits",
            ["expires_at"],
        )


def downgrade() -> None:
    if not _table_exists("pro_server_auth_rate_limits"):
        return
    existing_indexes = {
        item["name"]
        for item in sa.inspect(op.get_bind()).get_indexes(
            "pro_server_auth_rate_limits"
        )
    }
    if "idx_pro_server_auth_rate_limits_expires_at" in existing_indexes:
        op.drop_index(
            "idx_pro_server_auth_rate_limits_expires_at",
            table_name="pro_server_auth_rate_limits",
        )
    op.drop_table("pro_server_auth_rate_limits")
