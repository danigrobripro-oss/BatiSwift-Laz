from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, filter_visible_project_ids, get_auth_context
from app.core.permissions import has_permission
from app.db.session import get_db
from app.models.crm import Contact
from app.models.finance import Expense, Purchase
from app.models.planning import Task
from app.models.project import Project
from app.schemas.sync import SyncPullResponse, SyncPushRequest, SyncPushResponse
from app.services.sync import process_sync_operation

router = APIRouter(prefix="/sync", tags=["Synchronisation hors connexion"])


def _can_view(ctx: AuthContext, module: str) -> bool:
    custom = ctx.company.role_permissions.get(ctx.membership.role) if isinstance(ctx.company.role_permissions, dict) else None
    return has_permission(ctx.membership.role, module, "view", custom)


@router.post("/push", response_model=SyncPushResponse)
def sync_push(
    payload: SyncPushRequest,
    ctx: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> SyncPushResponse:
    results = [process_sync_operation(db, ctx, op) for op in payload.operations]
    db.commit()
    return SyncPushResponse(results=results, server_time=datetime.now(timezone.utc))


@router.get("/pull", response_model=SyncPullResponse)
def sync_pull(
    since: datetime | None = Query(default=None),
    ctx: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> SyncPullResponse:
    visible_ids = filter_visible_project_ids(db, ctx)

    def _fetch(
        model: type,
        module: str,
        fields: tuple[str, ...],
        scope_project: bool = False,
    ) -> list[dict[str, object]]:
        if not _can_view(ctx, module):
            return []
        stmt = select(model).where(model.company_id == ctx.company.id)
        if since is not None:
            stmt = stmt.where(model.updated_at >= since)
        rows = db.scalars(stmt.limit(500)).all()
        if scope_project and visible_ids is not None:
            rows = [
                r
                for r in rows
                if (r.id in visible_ids if model is Project else (r.project_id is None or r.project_id in visible_ids))
            ]
        out: list[dict[str, object]] = []
        for r in rows:
            item: dict[str, object] = {}
            for f in fields:
                val = getattr(r, f, None)
                if hasattr(val, "isoformat"):
                    val = val.isoformat()
                elif val is not None and f == "amount":
                    val = str(val)
                item[f] = val
            out.append(item)
        return out

    changes = {
        "contacts": _fetch(Contact, "contacts", ("id", "name", "contact_type", "email", "phone", "updated_at")),
        "projects": _fetch(Project, "projects", ("id", "name", "status", "progress", "version", "updated_at"), scope_project=True),
        "tasks": _fetch(Task, "planning", ("id", "project_id", "title", "status", "priority", "updated_at"), scope_project=True),
        "purchases": _fetch(Purchase, "purchases", ("id", "reference", "description", "amount", "status", "updated_at"), scope_project=True),
        "expenses": _fetch(Expense, "finance", ("id", "project_id", "label", "category", "amount", "source_purchase_id", "updated_at"), scope_project=True),
    }
    return SyncPullResponse(since=since, server_time=datetime.now(timezone.utc), changes=changes)
