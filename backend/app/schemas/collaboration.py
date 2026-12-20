from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class DocumentLinkInput(BaseModel):
    entity_type: str = Field(pattern="^(project|contact|quote|invoice|expense|purchase|task)$")
    entity_id: str = Field(min_length=1, max_length=64)


class DocumentLinkRead(DocumentLinkInput):
    model_config = ConfigDict(from_attributes=True)

    id: str
    document_id: str


class DocumentExternalCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    doc_type: str = Field(default="Lien externe", max_length=64)
    external_url: str = Field(min_length=8, max_length=1000)
    links: list[DocumentLinkInput] = Field(default_factory=list)


class DocumentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    company_id: str
    uploaded_by_id: str | None
    name: str
    doc_type: str
    source: str
    mime_type: str | None
    size_bytes: int | None
    external_url: str | None
    links: list[DocumentLinkRead] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class CommentCreate(BaseModel):
    entity_type: str = Field(pattern="^(project|contact|quote|invoice|expense|purchase|task)$")
    entity_id: str = Field(min_length=1, max_length=64)
    parent_id: str | None = None
    body: str = Field(min_length=1, max_length=4000)


class CommentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    company_id: str
    author_id: str | None
    parent_id: str | None
    entity_type: str
    entity_id: str
    body: str
    reactions: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class ConvertCommentToTaskRequest(BaseModel):
    project_id: str | None = None
    assignee_id: str | None = None
    task_date: date | None = None
    priority: str = Field(default="medium", pattern="^(low|medium|high)$")


class NotificationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    company_id: str
    user_id: str | None
    kind: str
    title: str
    body: str
    target_page: str
    target_id: str | None
    is_read: bool
    created_at: datetime


class AuditLogRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    company_id: str
    actor_id: str | None
    actor_name: str
    action: str
    summary: str
    details: dict[str, Any]
    created_at: datetime
