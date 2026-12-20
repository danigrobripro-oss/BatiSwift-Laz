from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class TaskCreate(BaseModel):
    project_id: str | None = None
    assignee_id: str | None = None
    title: str = Field(min_length=1, max_length=255)
    task_date: date | None = None
    task_type: str = Field(default="Tâche", max_length=40)
    priority: str = Field(default="medium", pattern="^(low|medium|high)$")
    status: str = Field(default="À faire", max_length=32)
    notes: str = Field(default="", max_length=4000)


class TaskUpdate(BaseModel):
    project_id: str | None = None
    assignee_id: str | None = None
    title: str | None = Field(default=None, min_length=1, max_length=255)
    task_date: date | None = None
    task_type: str | None = Field(default=None, max_length=40)
    priority: str | None = Field(default=None, pattern="^(low|medium|high)$")
    status: str | None = Field(default=None, max_length=32)
    notes: str | None = Field(default=None, max_length=4000)


class TaskRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    company_id: str
    project_id: str | None
    assignee_id: str | None
    title: str
    task_date: date | None
    task_type: str
    priority: str
    status: str
    notes: str
    created_at: datetime
    updated_at: datetime


class TimeEntryCreate(BaseModel):
    project_id: str
    user_id: str | None = None
    work_date: date
    hours: Decimal = Field(gt=0, le=24)
    hourly_rate: Decimal | None = Field(default=None, ge=0)
    note: str = Field(default="", max_length=2000)


class TimeEntryUpdate(BaseModel):
    project_id: str | None = None
    user_id: str | None = None
    work_date: date | None = None
    hours: Decimal | None = Field(default=None, gt=0, le=24)
    hourly_rate: Decimal | None = Field(default=None, ge=0)
    note: str | None = Field(default=None, max_length=2000)


class TimeEntryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    company_id: str
    project_id: str
    user_id: str | None
    work_date: date
    hours: Decimal
    hourly_rate: Decimal
    cost: Decimal = Decimal("0.00")
    note: str
    created_at: datetime
    updated_at: datetime
