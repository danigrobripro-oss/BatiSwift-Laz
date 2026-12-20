from __future__ import annotations

from typing import Any
from sqlalchemy.orm import Session

from app.models.collaboration import AuditLog, Notification


def log_audit(
    db: Session,
    company_id: str,
    actor_id: str | None,
    actor_name: str,
    action: str,
    summary: str,
    details: dict[str, Any] | None = None,
) -> AuditLog:
    entry = AuditLog(
        company_id=company_id,
        actor_id=actor_id,
        actor_name=actor_name,
        action=action,
        summary=summary[:500],
        details=details or {},
    )
    db.add(entry)
    return entry


def create_notification(
    db: Session,
    company_id: str,
    title: str,
    body: str = "",
    kind: str = "info",
    user_id: str | None = None,
    target_page: str = "dashboard",
    target_id: str | None = None,
) -> Notification:
    notif = Notification(
        company_id=company_id,
        user_id=user_id,
        kind=kind,
        title=title[:200],
        body=body,
        target_page=target_page,
        target_id=target_id,
        is_read=False,
    )
    db.add(notif)
    return notif
