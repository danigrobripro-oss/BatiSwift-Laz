from __future__ import annotations

from typing import Any
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, ensure_project_access
from app.core.errors import AppError
from app.core.permissions import has_permission
from app.models.collaboration import Comment, SyncOperation
from app.models.commercial import Invoice, Quote
from app.models.crm import Contact
from app.models.finance import Expense, Purchase
from app.models.planning import Task, TimeEntry
from app.models.project import Project
from app.schemas.sync import SyncOperationInput, SyncOperationResult

ENTITY_MODEL_MAP: dict[str, type[Any]] = {
    "contact": Contact,
    "project": Project,
    "quote": Quote,
    "invoice": Invoice,
    "expense": Expense,
    "purchase": Purchase,
    "task": Task,
    "time_entry": TimeEntry,
    "comment": Comment,
}

ENTITY_PERMISSION_MODULE: dict[str, str] = {
    "contact": "contacts",
    "project": "projects",
    "quote": "quotes",
    "invoice": "invoices",
    "expense": "finance",
    "purchase": "purchases",
    "task": "planning",
    "time_entry": "planning",
    "comment": "collaboration",
}

UPDATABLE_FIELDS: dict[str, set[str]] = {
    "contact": {"name", "company_name", "contact_type", "email", "phone", "address", "notes"},
    "project": {"name", "project_type", "address", "status", "progress", "description"},
    "quote": {"object", "status", "notes"},
    "invoice": {"object", "status"},
    "expense": {"category", "label", "note"},
    "purchase": {"description", "status"},
    "task": {"title", "task_type", "priority", "status", "notes"},
    "time_entry": {"note"},
    "comment": {"body"},
}

_ALLOWED_ENUMS: dict[tuple[str, str], set[str]] = {
    ("contact", "contact_type"): {"client", "supplier", "both"},
    ("expense", "category"): {"materials", "labor", "subcontract", "overhead", "other"},
    ("task", "priority"): {"low", "medium", "high"},
}


def _has_op_permission(ctx: AuthContext, entity_type: str, action: str) -> bool:
    module = ENTITY_PERMISSION_MODULE.get(entity_type)
    if not module:
        return False
    perm_action = "delete" if action == "delete" else ("create" if action == "create" else "edit")
    custom = ctx.company.role_permissions.get(ctx.membership.role) if isinstance(ctx.company.role_permissions, dict) else None
    return has_permission(ctx.membership.role, module, perm_action, custom)


def _validate_field_value(entity_type: str, key: str, value: Any) -> tuple[bool, Any]:
    if key == "progress" and entity_type == "project":
        try:
            num = int(value)
        except (TypeError, ValueError):
            return False, None
        if not (0 <= num <= 100):
            return False, None
        return True, num
    enum_set = _ALLOWED_ENUMS.get((entity_type, key))
    if enum_set is not None and value not in enum_set:
        return False, None
    if value is not None and not isinstance(value, (str, int, float)):
        return False, None
    if isinstance(value, str) and len(value) > 4000:
        return False, None
    return True, value


def _snapshot(obj: Any) -> dict[str, Any]:
    data: dict[str, Any] = {"id": obj.id}
    if hasattr(obj, "version"):
        data["version"] = obj.version
    if hasattr(obj, "updated_at") and obj.updated_at is not None:
        data["updated_at"] = obj.updated_at.isoformat()
    for field in ("name", "title", "object", "status", "progress", "label", "body"):
        if hasattr(obj, field):
            data[field] = getattr(obj, field)
    return data


def process_sync_operation(
    db: Session,
    ctx: AuthContext,
    op: SyncOperationInput,
) -> SyncOperationResult:
    company_id = ctx.company.id

    # 1. Idempotence stricte : une opération déjà reçue n'est jamais appliquée deux fois
    existing_op = db.scalar(
        select(SyncOperation).where(
            SyncOperation.company_id == company_id,
            SyncOperation.client_op_id == op.client_op_id,
        )
    )
    if existing_op:
        return SyncOperationResult(
            client_op_id=op.client_op_id,
            entity_type=op.entity_type,
            entity_id=op.entity_id,
            status="duplicate",
            message="Opération déjà traitée précédemment.",
        )

    # 2. Contrôle RBAC côté serveur sur chaque mutation synchronisée
    if not _has_op_permission(ctx, op.entity_type, op.action):
        return SyncOperationResult(
            client_op_id=op.client_op_id,
            entity_type=op.entity_type,
            entity_id=op.entity_id,
            status="rejected",
            message=f"Permission insuffisante pour {op.entity_type}:{op.action}.",
        )

    model = ENTITY_MODEL_MAP.get(op.entity_type)
    if model is None:
        return SyncOperationResult(
            client_op_id=op.client_op_id,
            entity_type=op.entity_type,
            entity_id=op.entity_id,
            status="rejected",
            message="Type d'entité non pris en charge.",
        )

    record = db.scalar(
        select(model).where(
            model.company_id == company_id,
            model.id == op.entity_id,
        )
    )

    # 3. Contrôle d'accès par chantier si applicable
    if record is not None:
        target_project_id = record.id if op.entity_type == "project" else getattr(record, "project_id", None)
        if target_project_id:
            try:
                ensure_project_access(db, ctx, target_project_id)
            except AppError:
                return SyncOperationResult(
                    client_op_id=op.client_op_id,
                    entity_type=op.entity_type,
                    entity_id=op.entity_id,
                    status="rejected",
                    message="Accès restreint à ce chantier.",
                )

    if op.action == "update":
        if record is None:
            result = SyncOperationResult(
                client_op_id=op.client_op_id,
                entity_type=op.entity_type,
                entity_id=op.entity_id,
                status="conflict",
                message="Enregistrement introuvable sur le serveur (supprimé ou non synchronisé).",
            )
            db.add(
                SyncOperation(
                    company_id=company_id,
                    client_op_id=op.client_op_id,
                    entity_type=op.entity_type,
                    entity_id=op.entity_id,
                    action=op.action,
                    status="conflict",
                    payload=op.payload,
                )
            )
            return result

        # Détection de conflit optimiste
        if hasattr(record, "version") and op.base_version is not None and record.version != op.base_version:
            db.add(
                SyncOperation(
                    company_id=company_id,
                    client_op_id=op.client_op_id,
                    entity_type=op.entity_type,
                    entity_id=op.entity_id,
                    action=op.action,
                    status="conflict",
                    payload=op.payload,
                )
            )
            return SyncOperationResult(
                client_op_id=op.client_op_id,
                entity_type=op.entity_type,
                entity_id=op.entity_id,
                status="conflict",
                message=f"Version serveur ({record.version}) différente de la version locale ({op.base_version}).",
                server_version=record.version,
                server_snapshot=_snapshot(record),
            )

        allowed = UPDATABLE_FIELDS.get(op.entity_type, set())
        for key, value in op.payload.items():
            if key not in allowed or not hasattr(record, key):
                continue
            ok, clean_val = _validate_field_value(op.entity_type, key, value)
            if not ok:
                return SyncOperationResult(
                    client_op_id=op.client_op_id,
                    entity_type=op.entity_type,
                    entity_id=op.entity_id,
                    status="rejected",
                    message=f"Valeur invalide pour le champ '{key}'.",
                )
            setattr(record, key, clean_val)
        if hasattr(record, "version"):
            record.version += 1

        db.add(
            SyncOperation(
                company_id=company_id,
                client_op_id=op.client_op_id,
                entity_type=op.entity_type,
                entity_id=op.entity_id,
                action=op.action,
                status="accepted",
                payload=op.payload,
            )
        )
        db.flush()
        return SyncOperationResult(
            client_op_id=op.client_op_id,
            entity_type=op.entity_type,
            entity_id=op.entity_id,
            status="accepted",
            message="Modification synchronisée.",
            server_version=getattr(record, "version", None),
            server_snapshot=_snapshot(record),
        )

    if op.action == "delete":
        if record is not None:
            db.delete(record)
        db.add(
            SyncOperation(
                company_id=company_id,
                client_op_id=op.client_op_id,
                entity_type=op.entity_type,
                entity_id=op.entity_id,
                action=op.action,
                status="accepted",
                payload=None,
            )
        )
        db.flush()
        return SyncOperationResult(
            client_op_id=op.client_op_id,
            entity_type=op.entity_type,
            entity_id=op.entity_id,
            status="accepted",
            message="Suppression synchronisée.",
        )

    db.add(
        SyncOperation(
            company_id=company_id,
            client_op_id=op.client_op_id,
            entity_type=op.entity_type,
            entity_id=op.entity_id,
            action=op.action,
            status="accepted",
            payload=op.payload,
        )
    )
    db.flush()
    return SyncOperationResult(
        client_op_id=op.client_op_id,
        entity_type=op.entity_type,
        entity_id=op.entity_id,
        status="accepted",
        message="Opération de création enregistrée (rejouez via l'endpoint REST dédié si nécessaire).",
    )
