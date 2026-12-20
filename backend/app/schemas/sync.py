from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class SyncOperationInput(BaseModel):
    client_op_id: str = Field(min_length=1, max_length=120)
    entity_type: str = Field(pattern="^(contact|project|quote|invoice|expense|purchase|task|time_entry|comment)$")
    entity_id: str = Field(min_length=1, max_length=64)
    action: str = Field(pattern="^(create|update|delete)$")
    base_version: int | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class SyncPushRequest(BaseModel):
    operations: list[SyncOperationInput] = Field(default_factory=list, max_length=200)


class SyncOperationResult(BaseModel):
    client_op_id: str
    entity_type: str
    entity_id: str
    status: str  # accepted|duplicate|conflict|rejected
    message: str = ""
    server_version: int | None = None
    server_snapshot: dict[str, Any] | None = None


class SyncPushResponse(BaseModel):
    results: list[SyncOperationResult]
    server_time: datetime


class SyncPullResponse(BaseModel):
    since: datetime | None
    server_time: datetime
    changes: dict[str, list[dict[str, Any]]]
