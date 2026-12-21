"""Lot E : synchro Marketplace→Laz.

Ajoute :
- table marketplace_lead_links (lien lead Marketplace ↔ contact Laz, dé-dup)
- champs contacts.source et contacts.marketplace_lead_id (champs d'origine)

Revision ID: 0003_marketplace_sync
Revises: 0002_pro_integration
Create Date: 2025-01-21
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0003_marketplace_sync"
down_revision: Union[str, None] = "0002_pro_integration"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Table des liens lead Marketplace ↔ contact Laz
    op.create_table(
        "marketplace_lead_links",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column(
            "company_id",
            sa.String(64),
            sa.ForeignKey("companies.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("marketplace_lead_id", sa.String(64), nullable=False),
        sa.Column(
            "contact_id",
            sa.String(64),
            sa.ForeignKey("contacts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("payload_hash", sa.String(128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "company_id",
            "marketplace_lead_id",
            name="uq_marketplace_lead_link_company_lead",
        ),
    )
    op.create_index(
        "idx_marketplace_lead_links_company",
        "marketplace_lead_links",
        ["company_id"],
    )
    op.create_index(
        "idx_marketplace_lead_links_lead",
        "marketplace_lead_links",
        ["marketplace_lead_id"],
    )

    # Champs d'origine sur les contacts
    op.add_column("contacts", sa.Column("source", sa.String(64), nullable=True))
    op.add_column(
        "contacts",
        sa.Column("marketplace_lead_id", sa.String(64), nullable=True),
    )
    op.create_index(
        "idx_contacts_marketplace_lead_id",
        "contacts",
        ["marketplace_lead_id"],
    )


def downgrade() -> None:
    op.drop_index("idx_contacts_marketplace_lead_id", table_name="contacts")
    op.drop_column("contacts", "marketplace_lead_id")
    op.drop_column("contacts", "source")

    op.drop_index("idx_marketplace_lead_links_lead", table_name="marketplace_lead_links")
    op.drop_index("idx_marketplace_lead_links_company", table_name="marketplace_lead_links")
    op.drop_table("marketplace_lead_links")
