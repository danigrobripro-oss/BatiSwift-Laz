from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import (
    AuthContext,
    ensure_company_member,
    ensure_project_access,
    filter_visible_project_ids,
    require_permission,
)
from app.core.errors import AppError
from app.db.session import get_db
from app.models.planning import Task, TimeEntry
from app.models.tenant import Membership
from app.schemas.common import MessageResponse
from app.schemas.planning import (
    TaskCreate,
    TaskRead,
    TaskUpdate,
    TimeEntryCreate,
    TimeEntryRead,
    TimeEntryUpdate,
)
from app.services.audit import log_audit
from app.services.profitability import round_money

router = APIRouter(tags=["Planning & Heures"])


@router.get("/tasks", response_model=list[TaskRead])
def list_tasks(
    project_id: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    ctx: AuthContext = Depends(require_permission("planning", "view")),
    db: Session = Depends(get_db),
) -> list[TaskRead]:
    visible_ids = filter_visible_project_ids(db, ctx)
    stmt = select(Task).where(Task.company_id == ctx.company.id).order_by(Task.task_date.asc().nulls_last())
    if project_id:
        stmt = stmt.where(Task.project_id == project_id)
    if status_filter:
        stmt = stmt.where(Task.status == status_filter)
    rows = db.scalars(stmt).all()
    if visible_ids is not None:
        rows = [t for t in rows if t.project_id is None or t.project_id in visible_ids]
    return [TaskRead.model_validate(t) for t in rows]


@router.post("/tasks", response_model=TaskRead, status_code=status.HTTP_201_CREATED)
def create_task(
    payload: TaskCreate,
    ctx: AuthContext = Depends(require_permission("planning", "create")),
    db: Session = Depends(get_db),
) -> TaskRead:
    if payload.project_id:
        ensure_project_access(db, ctx, payload.project_id)
    ensure_company_member(db, payload.assignee_id, ctx.company.id, "Collaborateur assigné")
    task = Task(company_id=ctx.company.id, **payload.model_dump())
    db.add(task)
    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "task.create", f"Tâche créée : {task.title}")
    db.commit()
    db.refresh(task)
    return TaskRead.model_validate(task)


@router.patch("/tasks/{task_id}", response_model=TaskRead)
def update_task(
    task_id: str,
    payload: TaskUpdate,
    ctx: AuthContext = Depends(require_permission("planning", "edit")),
    db: Session = Depends(get_db),
) -> TaskRead:
    task = db.scalar(select(Task).where(Task.id == task_id, Task.company_id == ctx.company.id))
    if not task:
        raise AppError("TASK_NOT_FOUND", "Tâche introuvable.", status_code=404)
    if task.project_id:
        ensure_project_access(db, ctx, task.project_id)
    if payload.project_id:
        ensure_project_access(db, ctx, payload.project_id)
    if payload.assignee_id:
        ensure_company_member(db, payload.assignee_id, ctx.company.id, "Collaborateur assigné")
    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(task, k, v)
    db.commit()
    db.refresh(task)
    return TaskRead.model_validate(task)


@router.delete("/tasks/{task_id}", response_model=MessageResponse)
def delete_task(
    task_id: str,
    ctx: AuthContext = Depends(require_permission("planning", "delete")),
    db: Session = Depends(get_db),
) -> MessageResponse:
    task = db.scalar(select(Task).where(Task.id == task_id, Task.company_id == ctx.company.id))
    if not task:
        raise AppError("TASK_NOT_FOUND", "Tâche introuvable.", status_code=404)
    db.delete(task)
    db.commit()
    return MessageResponse(message="Tâche supprimée.")


def _to_time_read(entry: TimeEntry) -> TimeEntryRead:
    return TimeEntryRead(
        id=entry.id,
        company_id=entry.company_id,
        project_id=entry.project_id,
        user_id=entry.user_id,
        work_date=entry.work_date,
        hours=entry.hours,
        hourly_rate=entry.hourly_rate,
        cost=round_money(entry.hours * entry.hourly_rate),
        note=entry.note,
        created_at=entry.created_at,
        updated_at=entry.updated_at,
    )


@router.get("/time-entries", response_model=list[TimeEntryRead])
def list_time_entries(
    project_id: str | None = Query(default=None),
    ctx: AuthContext = Depends(require_permission("planning", "view")),
    db: Session = Depends(get_db),
) -> list[TimeEntryRead]:
    visible_ids = filter_visible_project_ids(db, ctx)
    stmt = select(TimeEntry).where(TimeEntry.company_id == ctx.company.id).order_by(TimeEntry.work_date.desc())
    if project_id:
        stmt = stmt.where(TimeEntry.project_id == project_id)
    rows = db.scalars(stmt).all()
    if visible_ids is not None:
        rows = [t for t in rows if t.project_id in visible_ids]
    return [_to_time_read(t) for t in rows]


@router.post("/time-entries", response_model=TimeEntryRead, status_code=status.HTTP_201_CREATED)
def create_time_entry(
    payload: TimeEntryCreate,
    ctx: AuthContext = Depends(require_permission("planning", "create")),
    db: Session = Depends(get_db),
) -> TimeEntryRead:
    ensure_project_access(db, ctx, payload.project_id)
    target_user_id = payload.user_id or ctx.user.id
    ensure_company_member(db, target_user_id, ctx.company.id, "Collaborateur")
    rate = payload.hourly_rate
    if rate is None:
        mbr = db.scalar(
            select(Membership).where(Membership.company_id == ctx.company.id, Membership.user_id == target_user_id)
        )
        rate = Decimal(str(mbr.hourly_rate)) if mbr else Decimal("40.00")

    entry = TimeEntry(
        company_id=ctx.company.id,
        project_id=payload.project_id,
        user_id=target_user_id,
        work_date=payload.work_date,
        hours=payload.hours,
        hourly_rate=rate,
        note=payload.note,
    )
    db.add(entry)
    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "time.create", f"{entry.hours} h saisies sur chantier")
    db.commit()
    db.refresh(entry)
    return _to_time_read(entry)


@router.patch("/time-entries/{entry_id}", response_model=TimeEntryRead)
def update_time_entry(
    entry_id: str,
    payload: TimeEntryUpdate,
    ctx: AuthContext = Depends(require_permission("planning", "edit")),
    db: Session = Depends(get_db),
) -> TimeEntryRead:
    entry = db.scalar(select(TimeEntry).where(TimeEntry.id == entry_id, TimeEntry.company_id == ctx.company.id))
    if not entry:
        raise AppError("TIME_ENTRY_NOT_FOUND", "Saisie d'heures introuvable.", status_code=404)
    ensure_project_access(db, ctx, entry.project_id)
    if payload.project_id:
        ensure_project_access(db, ctx, payload.project_id)
    if payload.user_id:
        ensure_company_member(db, payload.user_id, ctx.company.id, "Collaborateur")
    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(entry, k, v)
    db.commit()
    db.refresh(entry)
    return _to_time_read(entry)


@router.delete("/time-entries/{entry_id}", response_model=MessageResponse)
def delete_time_entry(
    entry_id: str,
    ctx: AuthContext = Depends(require_permission("planning", "delete")),
    db: Session = Depends(get_db),
) -> MessageResponse:
    entry = db.scalar(select(TimeEntry).where(TimeEntry.id == entry_id, TimeEntry.company_id == ctx.company.id))
    if not entry:
        raise AppError("TIME_ENTRY_NOT_FOUND", "Saisie d'heures introuvable.", status_code=404)
    db.delete(entry)
    db.commit()
    return MessageResponse(message="Saisie d'heures supprimée.")
