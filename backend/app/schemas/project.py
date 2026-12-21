from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class ProjectBudgetInput(BaseModel):
    planned_revenue: Decimal = Field(default=Decimal("0.00"), ge=0)
    materials: Decimal = Field(default=Decimal("0.00"), ge=0)
    labor: Decimal = Field(default=Decimal("0.00"), ge=0)
    planned_hours: Decimal = Field(default=Decimal("0.00"), ge=0)
    subcontract: Decimal = Field(default=Decimal("0.00"), ge=0)
    other: Decimal = Field(default=Decimal("0.00"), ge=0)


class ProjectBudgetRead(ProjectBudgetInput):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str


class ProjectStatusHistoryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    status: str
    changed_by: str
    created_at: datetime


class ProjectMemberInput(BaseModel):
    user_id: str


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=220)
    client_id: str | None = None
    manager_id: str | None = None
    source_quote_id: str | None = None
    project_type: str = Field(default="", max_length=120)
    address: str = Field(default="", max_length=500)
    start_date: date | None = None
    end_date: date | None = None
    status: str = Field(default="À préparer", max_length=40)
    progress: int = Field(default=0, ge=0, le=100)
    restrict_access: bool = False
    description: str = Field(default="", max_length=8000)
    budget: ProjectBudgetInput | None = None
    member_ids: list[str] = Field(default_factory=list)


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=220)
    client_id: str | None = None
    manager_id: str | None = None
    project_type: str | None = Field(default=None, max_length=120)
    address: str | None = Field(default=None, max_length=500)
    start_date: date | None = None
    end_date: date | None = None
    status: str | None = Field(default=None, max_length=40)
    progress: int | None = Field(default=None, ge=0, le=100)
    restrict_access: bool | None = None
    description: str | None = Field(default=None, max_length=8000)
    version: int | None = None


class ProjectRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    company_id: str
    client_id: str | None
    manager_id: str | None
    source_quote_id: str | None
    name: str
    project_type: str
    address: str
    start_date: date | None
    end_date: date | None
    status: str
    progress: int
    restrict_access: bool
    description: str
    version: int
    budget: ProjectBudgetRead | None = None
    member_ids: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
