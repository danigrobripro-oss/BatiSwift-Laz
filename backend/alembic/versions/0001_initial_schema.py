"""Schéma initial BâtiSwift Laz (multi-entreprise, commercial, chantiers, finances, planning, collaboration, sync)

Revision ID: 0001_initial_schema
Revises: None
Create Date: 2026-12-20
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0001_initial_schema"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    ]


def upgrade() -> None:
    # 1. Multi-entreprise & authentification
    op.create_table(
        "companies",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("trade", sa.String(160), nullable=False, server_default=""),
        sa.Column("address", sa.String(500), nullable=False, server_default=""),
        sa.Column("email", sa.String(255), nullable=False, server_default=""),
        sa.Column("phone", sa.String(64), nullable=False, server_default=""),
        sa.Column("website", sa.String(255), nullable=False, server_default=""),
        sa.Column("registration", sa.String(120), nullable=False, server_default=""),
        sa.Column("language", sa.String(10), nullable=False, server_default="fr"),
        sa.Column("currency", sa.String(8), nullable=False, server_default="EUR"),
        sa.Column("date_format", sa.String(16), nullable=False, server_default="fr-FR"),
        sa.Column("number_format", sa.String(16), nullable=False, server_default="fr-FR"),
        sa.Column("timezone", sa.String(64), nullable=False, server_default="Europe/Paris"),
        sa.Column("unit_system", sa.String(16), nullable=False, server_default="metric"),
        sa.Column("doc_template", sa.JSON(), nullable=False),
        sa.Column("role_permissions", sa.JSON(), nullable=False),
        sa.Column("subscription_plan", sa.String(80), nullable=False, server_default="Laz Essentiel"),
        *_timestamps(),
    )

    op.create_table(
        "users",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("full_name", sa.String(200), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("ecosystem_subject", sa.String(160), nullable=True, unique=True),
        *_timestamps(),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)

    op.create_table(
        "memberships",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("company_id", sa.String(64), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(64), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role", sa.String(32), nullable=False, server_default="member"),
        sa.Column("hourly_rate", sa.Numeric(10, 2), nullable=False, server_default="40.00"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        *_timestamps(),
        sa.UniqueConstraint("company_id", "user_id", name="uq_membership_company_user"),
    )
    op.create_index("ix_memberships_company_id", "memberships", ["company_id"])
    op.create_index("ix_memberships_user_id", "memberships", ["user_id"])

    op.create_table(
        "invitations",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("company_id", sa.String(64), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("full_name", sa.String(200), nullable=False, server_default=""),
        sa.Column("role", sa.String(32), nullable=False, server_default="member"),
        sa.Column("hourly_rate", sa.Numeric(10, 2), nullable=False, server_default="40.00"),
        sa.Column("token_hash", sa.String(128), nullable=False, unique=True),
        sa.Column("status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        *_timestamps(),
    )
    op.create_index("ix_invitations_company_id", "invitations", ["company_id"])
    op.create_index("ix_invitations_email", "invitations", ["email"])

    op.create_table(
        "refresh_sessions",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.String(64), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("company_id", sa.String(64), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token_hash", sa.String(128), nullable=False),
        sa.Column("revoked", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        *_timestamps(),
    )
    op.create_index("ix_refresh_sessions_user_id", "refresh_sessions", ["user_id"])
    op.create_index("ix_refresh_sessions_company_id", "refresh_sessions", ["company_id"])
    op.create_index("ix_refresh_sessions_token_hash", "refresh_sessions", ["token_hash"], unique=True)

    # 2. CRM
    op.create_table(
        "contacts",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("company_id", sa.String(64), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("company_name", sa.String(200), nullable=False, server_default=""),
        sa.Column("contact_type", sa.String(24), nullable=False, server_default="client"),
        sa.Column("email", sa.String(255), nullable=False, server_default=""),
        sa.Column("phone", sa.String(64), nullable=False, server_default=""),
        sa.Column("address", sa.String(500), nullable=False, server_default=""),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        *_timestamps(),
    )
    op.create_index("ix_contacts_company_id", "contacts", ["company_id"])

    # 3. Chantiers & budgets
    op.create_table(
        "projects",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("company_id", sa.String(64), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("client_id", sa.String(64), sa.ForeignKey("contacts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("manager_id", sa.String(64), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("source_quote_id", sa.String(64), nullable=True),
        sa.Column("name", sa.String(220), nullable=False),
        sa.Column("project_type", sa.String(120), nullable=False, server_default=""),
        sa.Column("address", sa.String(500), nullable=False, server_default=""),
        sa.Column("start_date", sa.Date(), nullable=True),
        sa.Column("end_date", sa.Date(), nullable=True),
        sa.Column("status", sa.String(40), nullable=False, server_default="À préparer"),
        sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("restrict_access", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        *_timestamps(),
    )
    op.create_index("ix_projects_company_id", "projects", ["company_id"])
    op.create_index("ix_projects_client_id", "projects", ["client_id"])

    op.create_table(
        "project_budgets",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("company_id", sa.String(64), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.String(64), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("planned_revenue", sa.Numeric(14, 2), nullable=False, server_default="0.00"),
        sa.Column("materials", sa.Numeric(14, 2), nullable=False, server_default="0.00"),
        sa.Column("labor", sa.Numeric(14, 2), nullable=False, server_default="0.00"),
        sa.Column("planned_hours", sa.Numeric(10, 2), nullable=False, server_default="0.00"),
        sa.Column("subcontract", sa.Numeric(14, 2), nullable=False, server_default="0.00"),
        sa.Column("other", sa.Numeric(14, 2), nullable=False, server_default="0.00"),
        *_timestamps(),
    )
    op.create_index("ix_project_budgets_company_id", "project_budgets", ["company_id"])

    op.create_table(
        "project_status_history",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("company_id", sa.String(64), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.String(64), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(40), nullable=False),
        sa.Column("changed_by", sa.String(200), nullable=False, server_default=""),
        *_timestamps(),
    )
    op.create_index("ix_project_status_history_company_id", "project_status_history", ["company_id"])
    op.create_index("ix_project_status_history_project_id", "project_status_history", ["project_id"])

    op.create_table(
        "project_members",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("company_id", sa.String(64), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.String(64), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(64), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        *_timestamps(),
        sa.UniqueConstraint("project_id", "user_id", name="uq_project_member"),
    )
    op.create_index("ix_project_members_company_id", "project_members", ["company_id"])
    op.create_index("ix_project_members_project_id", "project_members", ["project_id"])
    op.create_index("ix_project_members_user_id", "project_members", ["user_id"])

    # 4. Commercial
    op.create_table(
        "quotes",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("company_id", sa.String(64), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("client_id", sa.String(64), sa.ForeignKey("contacts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("project_id", sa.String(64), sa.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True),
        sa.Column("reference", sa.String(64), nullable=False),
        sa.Column("object", sa.String(255), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="Brouillon"),
        sa.Column("valid_until", sa.Date(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        *_timestamps(),
        sa.UniqueConstraint("company_id", "reference", name="uq_quote_company_ref"),
    )
    op.create_index("ix_quotes_company_id", "quotes", ["company_id"])
    op.create_index("ix_quotes_client_id", "quotes", ["client_id"])
    op.create_index("ix_quotes_project_id", "quotes", ["project_id"])

    op.create_table(
        "quote_lines",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("quote_id", sa.String(64), sa.ForeignKey("quotes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("line_type", sa.String(24), nullable=False, server_default="service"),
        sa.Column("description", sa.String(500), nullable=False),
        sa.Column("qty", sa.Numeric(12, 3), nullable=False, server_default="1.000"),
        sa.Column("unit", sa.String(24), nullable=False, server_default="u"),
        sa.Column("unit_price", sa.Numeric(14, 2), nullable=False, server_default="0.00"),
    )
    op.create_index("ix_quote_lines_quote_id", "quote_lines", ["quote_id"])

    op.create_table(
        "invoices",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("company_id", sa.String(64), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("client_id", sa.String(64), sa.ForeignKey("contacts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("project_id", sa.String(64), sa.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True),
        sa.Column("quote_id", sa.String(64), sa.ForeignKey("quotes.id", ondelete="SET NULL"), nullable=True),
        sa.Column("reference", sa.String(64), nullable=False),
        sa.Column("invoice_type", sa.String(24), nullable=False, server_default="standard"),
        sa.Column("object", sa.String(255), nullable=False, server_default=""),
        sa.Column("status", sa.String(32), nullable=False, server_default="Brouillon"),
        sa.Column("issued_at", sa.Date(), nullable=True),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        *_timestamps(),
        sa.UniqueConstraint("company_id", "reference", name="uq_invoice_company_ref"),
    )
    op.create_index("ix_invoices_company_id", "invoices", ["company_id"])
    op.create_index("ix_invoices_client_id", "invoices", ["client_id"])
    op.create_index("ix_invoices_project_id", "invoices", ["project_id"])

    op.create_table(
        "invoice_lines",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("invoice_id", sa.String(64), sa.ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("description", sa.String(500), nullable=False),
        sa.Column("qty", sa.Numeric(12, 3), nullable=False, server_default="1.000"),
        sa.Column("unit", sa.String(24), nullable=False, server_default="u"),
        sa.Column("unit_price", sa.Numeric(14, 2), nullable=False, server_default="0.00"),
    )
    op.create_index("ix_invoice_lines_invoice_id", "invoice_lines", ["invoice_id"])

    op.create_table(
        "payments",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("company_id", sa.String(64), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("invoice_id", sa.String(64), sa.ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False),
        sa.Column("paid_date", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("method", sa.String(40), nullable=False, server_default="Virement"),
        sa.Column("reference", sa.String(120), nullable=False, server_default=""),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        *_timestamps(),
    )
    op.create_index("ix_payments_company_id", "payments", ["company_id"])
    op.create_index("ix_payments_invoice_id", "payments", ["invoice_id"])

    op.create_table(
        "milestones",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("company_id", sa.String(64), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("client_id", sa.String(64), sa.ForeignKey("contacts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("project_id", sa.String(64), sa.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True),
        sa.Column("invoice_id", sa.String(64), sa.ForeignKey("invoices.id", ondelete="SET NULL"), nullable=True),
        sa.Column("label", sa.String(200), nullable=False),
        sa.Column("milestone_type", sa.String(32), nullable=False, server_default="Acompte"),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("status", sa.String(32), nullable=False, server_default="À venir"),
        *_timestamps(),
    )
    op.create_index("ix_milestones_company_id", "milestones", ["company_id"])

    # 5. Achats & Dépenses
    op.create_table(
        "purchases",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("company_id", sa.String(64), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("supplier_id", sa.String(64), sa.ForeignKey("contacts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("project_id", sa.String(64), sa.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True),
        sa.Column("reference", sa.String(64), nullable=False),
        sa.Column("description", sa.String(400), nullable=False),
        sa.Column("qty", sa.Numeric(12, 3), nullable=False, server_default="1.000"),
        sa.Column("unit", sa.String(24), nullable=False, server_default="lot"),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="À commander"),
        sa.Column("purchase_date", sa.Date(), nullable=True),
        *_timestamps(),
        sa.UniqueConstraint("company_id", "reference", name="uq_purchase_company_ref"),
    )
    op.create_index("ix_purchases_company_id", "purchases", ["company_id"])
    op.create_index("ix_purchases_supplier_id", "purchases", ["supplier_id"])
    op.create_index("ix_purchases_project_id", "purchases", ["project_id"])

    op.create_table(
        "expenses",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("company_id", sa.String(64), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.String(64), sa.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True),
        sa.Column("supplier_id", sa.String(64), sa.ForeignKey("contacts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("source_purchase_id", sa.String(64), sa.ForeignKey("purchases.id", ondelete="SET NULL"), nullable=True, unique=True),
        sa.Column("category", sa.String(32), nullable=False, server_default="other"),
        sa.Column("label", sa.String(255), nullable=False),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("expense_date", sa.Date(), nullable=False),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        *_timestamps(),
    )
    op.create_index("ix_expenses_company_id", "expenses", ["company_id"])
    op.create_index("ix_expenses_project_id", "expenses", ["project_id"])

    # 6. Planning & Heures
    op.create_table(
        "tasks",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("company_id", sa.String(64), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.String(64), sa.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True),
        sa.Column("assignee_id", sa.String(64), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("task_date", sa.Date(), nullable=True),
        sa.Column("task_type", sa.String(40), nullable=False, server_default="Tâche"),
        sa.Column("priority", sa.String(16), nullable=False, server_default="medium"),
        sa.Column("status", sa.String(32), nullable=False, server_default="À faire"),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        *_timestamps(),
    )
    op.create_index("ix_tasks_company_id", "tasks", ["company_id"])
    op.create_index("ix_tasks_project_id", "tasks", ["project_id"])
    op.create_index("ix_tasks_assignee_id", "tasks", ["assignee_id"])

    op.create_table(
        "time_entries",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("company_id", sa.String(64), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.String(64), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(64), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("work_date", sa.Date(), nullable=False),
        sa.Column("hours", sa.Numeric(8, 2), nullable=False),
        sa.Column("hourly_rate", sa.Numeric(10, 2), nullable=False),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        *_timestamps(),
    )
    op.create_index("ix_time_entries_company_id", "time_entries", ["company_id"])
    op.create_index("ix_time_entries_project_id", "time_entries", ["project_id"])
    op.create_index("ix_time_entries_user_id", "time_entries", ["user_id"])

    # 7. Documents, collaboration, notifications, audit, sync
    op.create_table(
        "documents",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("company_id", sa.String(64), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("uploaded_by_id", sa.String(64), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("doc_type", sa.String(64), nullable=False, server_default="Document"),
        sa.Column("source", sa.String(24), nullable=False, server_default="upload"),
        sa.Column("storage_key", sa.String(500), nullable=True),
        sa.Column("mime_type", sa.String(120), nullable=True),
        sa.Column("size_bytes", sa.Integer(), nullable=True),
        sa.Column("external_url", sa.String(1000), nullable=True),
        *_timestamps(),
    )
    op.create_index("ix_documents_company_id", "documents", ["company_id"])

    op.create_table(
        "document_links",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("company_id", sa.String(64), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("document_id", sa.String(64), sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("entity_type", sa.String(32), nullable=False),
        sa.Column("entity_id", sa.String(64), nullable=False),
        *_timestamps(),
        sa.UniqueConstraint("document_id", "entity_type", "entity_id", name="uq_doc_link"),
    )
    op.create_index("ix_document_links_company_id", "document_links", ["company_id"])
    op.create_index("ix_document_links_document_id", "document_links", ["document_id"])
    op.create_index("ix_document_links_entity_type", "document_links", ["entity_type"])
    op.create_index("ix_document_links_entity_id", "document_links", ["entity_id"])

    op.create_table(
        "comments",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("company_id", sa.String(64), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("author_id", sa.String(64), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("parent_id", sa.String(64), sa.ForeignKey("comments.id", ondelete="CASCADE"), nullable=True),
        sa.Column("entity_type", sa.String(32), nullable=False),
        sa.Column("entity_id", sa.String(64), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("reactions", sa.JSON(), nullable=False),
        *_timestamps(),
    )
    op.create_index("ix_comments_company_id", "comments", ["company_id"])
    op.create_index("ix_comments_entity_type", "comments", ["entity_type"])
    op.create_index("ix_comments_entity_id", "comments", ["entity_id"])

    op.create_table(
        "notifications",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("company_id", sa.String(64), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(64), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
        sa.Column("kind", sa.String(32), nullable=False, server_default="info"),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False, server_default=""),
        sa.Column("target_page", sa.String(64), nullable=False, server_default="dashboard"),
        sa.Column("target_id", sa.String(64), nullable=True),
        sa.Column("is_read", sa.Boolean(), nullable=False, server_default=sa.false()),
        *_timestamps(),
    )
    op.create_index("ix_notifications_company_id", "notifications", ["company_id"])
    op.create_index("ix_notifications_user_id", "notifications", ["user_id"])

    op.create_table(
        "audit_logs",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("company_id", sa.String(64), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("actor_id", sa.String(64), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("actor_name", sa.String(200), nullable=False, server_default=""),
        sa.Column("action", sa.String(80), nullable=False),
        sa.Column("summary", sa.String(500), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
        *_timestamps(),
    )
    op.create_index("ix_audit_logs_company_id", "audit_logs", ["company_id"])
    op.create_index("ix_audit_logs_action", "audit_logs", ["action"])

    op.create_table(
        "sync_operations",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("company_id", sa.String(64), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("client_op_id", sa.String(120), nullable=False),
        sa.Column("entity_type", sa.String(40), nullable=False),
        sa.Column("entity_id", sa.String(64), nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="accepted"),
        sa.Column("payload", sa.JSON(), nullable=True),
        *_timestamps(),
        sa.UniqueConstraint("company_id", "client_op_id", name="uq_sync_op_idempotent"),
    )
    op.create_index("ix_sync_operations_company_id", "sync_operations", ["company_id"])


def downgrade() -> None:
    tables = [
        "sync_operations",
        "audit_logs",
        "notifications",
        "comments",
        "document_links",
        "documents",
        "time_entries",
        "tasks",
        "expenses",
        "purchases",
        "milestones",
        "payments",
        "invoice_lines",
        "invoices",
        "quote_lines",
        "quotes",
        "project_members",
        "project_status_history",
        "project_budgets",
        "projects",
        "contacts",
        "refresh_sessions",
        "invitations",
        "memberships",
        "users",
        "companies",
    ]
    for table in tables:
        op.drop_table(table)
