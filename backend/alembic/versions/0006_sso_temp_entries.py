"""Crée la table sso_temp_entries pour transactions OIDC et pending links.

Revision ID: 0006_sso_temp_entries
Revises: 0005_pro_delegated_refresh
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0006_sso_temp_entries"
down_revision: Union[str, None] = "0005_pro_delegated_refresh"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _indexes(table_name: str) -> set[str]:
    return {idx["name"] for idx in sa.inspect(op.get_bind()).get_indexes(table_name)}


def upgrade() -> None:
    bind = op.get_bind()
    if "sso_temp_entries" not in sa.inspect(bind).get_table_names():
        op.create_table(
            "sso_temp_entries",
            sa.Column("key_hash", sa.String(length=64), primary_key=True),
            sa.Column("kind", sa.String(length=32), nullable=False),
            sa.Column("payload_json", sa.Text(), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        )
    existing = _indexes("sso_temp_entries")
    if "ix_sso_temp_entries_kind" not in existing:
        op.create_index("ix_sso_temp_entries_kind", "sso_temp_entries", ["kind"])
    if "ix_sso_temp_entries_expires_at" not in existing:
        op.create_index("ix_sso_temp_entries_expires_at", "sso_temp_entries", ["expires_at"])


def downgrade() -> None:
    bind = op.get_bind()
    if "sso_temp_entries" in sa.inspect(bind).get_table_names():
        op.drop_table("sso_temp_entries")
