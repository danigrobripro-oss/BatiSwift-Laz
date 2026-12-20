from __future__ import annotations

import re
from fastapi import APIRouter, Body, Depends, Query, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.api.deps import (
    AuthContext,
    ensure_company_member,
    ensure_project_access,
    get_auth_context,
    require_permission,
)
from app.core.errors import AppError
from app.db.session import get_db
from app.models.collaboration import AuditLog, Comment, Notification
from app.models.planning import Task
from app.models.tenant import Membership, User
from app.schemas.collaboration import (
    AuditLogRead,
    CommentCreate,
    CommentRead,
    ConvertCommentToTaskRequest,
    NotificationRead,
)
from app.schemas.common import MessageResponse
from app.schemas.planning import TaskRead
from app.services.audit import create_notification, log_audit

router = APIRouter(tags=["Collaboration & Notifications"])

_MENTION_RE = re.compile(r"@([a-zA-Z0-9._-]+)")


@router.get("/comments", response_model=list[CommentRead])
def list_comments(
    entity_type: str | None = Query(default=None),
    entity_id: str | None = Query(default=None),
    ctx: AuthContext = Depends(require_permission("collaboration", "view")),
    db: Session = Depends(get_db),
) -> list[CommentRead]:
    stmt = select(Comment).where(Comment.company_id == ctx.company.id).order_by(Comment.created_at.asc())
    if entity_type:
        stmt = stmt.where(Comment.entity_type == entity_type)
    if entity_id:
        stmt = stmt.where(Comment.entity_id == entity_id)
    return [CommentRead.model_validate(c) for c in db.scalars(stmt).all()]


@router.post("/comments", response_model=CommentRead, status_code=status.HTTP_201_CREATED)
def create_comment(
    payload: CommentCreate,
    ctx: AuthContext = Depends(require_permission("collaboration", "create")),
    db: Session = Depends(get_db),
) -> CommentRead:
    if payload.parent_id:
        parent = db.scalar(
            select(Comment).where(Comment.id == payload.parent_id, Comment.company_id == ctx.company.id)
        )
        if not parent:
            raise AppError("PARENT_NOT_FOUND", "Commentaire parent introuvable.", status_code=404)

    comment = Comment(
        company_id=ctx.company.id,
        author_id=ctx.user.id,
        parent_id=payload.parent_id,
        entity_type=payload.entity_type,
        entity_id=payload.entity_id,
        body=payload.body,
        reactions={},
    )
    db.add(comment)
    db.flush()

    # Notifications de mention @nom ou @email
    mentions = set(_MENTION_RE.findall(payload.body))
    if mentions:
        members = db.execute(
            select(User)
            .join(Membership, Membership.user_id == User.id)
            .where(Membership.company_id == ctx.company.id, Membership.is_active.is_(True))
        ).scalars().all()
        for user in members:
            if user.id == ctx.user.id:
                continue
            handle = user.email.split("@")[0].lower()
            first = user.full_name.split(" ")[0].lower() if user.full_name else ""
            if any(m.lower() in {handle, first} for m in mentions):
                create_notification(
                    db,
                    company_id=ctx.company.id,
                    user_id=user.id,
                    kind="mention",
                    title=f"{ctx.user.full_name} vous a mentionné",
                    body=payload.body[:240],
                    target_page="collaboration",
                    target_id=comment.id,
                )

    db.commit()
    db.refresh(comment)
    return CommentRead.model_validate(comment)


@router.post("/comments/{comment_id}/convert-to-task", response_model=TaskRead, status_code=status.HTTP_201_CREATED)
def convert_comment_to_task(
    comment_id: str,
    payload: ConvertCommentToTaskRequest = Body(default_factory=ConvertCommentToTaskRequest),
    ctx: AuthContext = Depends(require_permission("planning", "create")),
    db: Session = Depends(get_db),
) -> TaskRead:
    comment = db.scalar(select(Comment).where(Comment.id == comment_id, Comment.company_id == ctx.company.id))
    if not comment:
        raise AppError("COMMENT_NOT_FOUND", "Commentaire introuvable.", status_code=404)

    target_project_id = payload.project_id or (comment.entity_id if comment.entity_type == "project" else None)
    if target_project_id:
        ensure_project_access(db, ctx, target_project_id)
    ensure_company_member(db, payload.assignee_id, ctx.company.id, "Collaborateur assigné")

    task = Task(
        company_id=ctx.company.id,
        project_id=target_project_id,
        assignee_id=payload.assignee_id,
        title=comment.body.strip()[:120] or "Action issue d'un commentaire",
        task_date=payload.task_date,
        priority=payload.priority,
        status="À faire",
        notes=comment.body,
    )
    db.add(task)
    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "comment.convert_task", f"Commentaire converti en tâche : {task.title}")
    db.commit()
    db.refresh(task)
    return TaskRead.model_validate(task)


@router.get("/notifications", response_model=list[NotificationRead])
def list_notifications(
    unread_only: bool = Query(default=False),
    ctx: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> list[NotificationRead]:
    stmt = select(Notification).where(
        Notification.company_id == ctx.company.id,
        or_(Notification.user_id.is_(None), Notification.user_id == ctx.user.id),
    )
    if unread_only:
        stmt = stmt.where(Notification.is_read.is_(False))
    rows = db.scalars(stmt.order_by(Notification.created_at.desc()).limit(100)).all()
    return [NotificationRead.model_validate(n) for n in rows]


@router.post("/notifications/{notification_id}/read", response_model=NotificationRead)
def mark_notification_read(
    notification_id: str,
    ctx: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> NotificationRead:
    notif = db.scalar(
        select(Notification).where(
            Notification.id == notification_id,
            Notification.company_id == ctx.company.id,
            or_(Notification.user_id.is_(None), Notification.user_id == ctx.user.id),
        )
    )
    if not notif:
        raise AppError("NOTIFICATION_NOT_FOUND", "Notification introuvable.", status_code=404)
    notif.is_read = True
    db.commit()
    db.refresh(notif)
    return NotificationRead.model_validate(notif)


@router.post("/notifications/read-all", response_model=MessageResponse)
def mark_all_notifications_read(
    ctx: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> MessageResponse:
    rows = db.scalars(
        select(Notification).where(
            Notification.company_id == ctx.company.id,
            or_(Notification.user_id.is_(None), Notification.user_id == ctx.user.id),
            Notification.is_read.is_(False),
        )
    ).all()
    for n in rows:
        n.is_read = True
    db.commit()
    return MessageResponse(message=f"{len(rows)} notification(s) marquée(s) comme lue(s).")


@router.get("/audit-logs", response_model=list[AuditLogRead])
def list_audit_logs(
    limit: int = Query(default=100, ge=1, le=500),
    ctx: AuthContext = Depends(require_permission("settings", "view")),
    db: Session = Depends(get_db),
) -> list[AuditLogRead]:
    rows = db.scalars(
        select(AuditLog)
        .where(AuditLog.company_id == ctx.company.id)
        .order_by(AuditLog.created_at.desc())
        .limit(limit)
    ).all()
    return [AuditLogRead.model_validate(a) for a in rows]
