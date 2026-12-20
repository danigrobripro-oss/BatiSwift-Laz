from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class CompanyRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    trade: str
    address: str
    email: str
    phone: str
    website: str
    registration: str
    language: str
    currency: str
    date_format: str
    number_format: str
    timezone: str
    unit_system: str
    doc_template: dict[str, Any]
    role_permissions: dict[str, Any]
    subscription_plan: str
    created_at: datetime
    updated_at: datetime


class CompanyUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    trade: str | None = Field(default=None, max_length=160)
    address: str | None = Field(default=None, max_length=500)
    email: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=64)
    website: str | None = Field(default=None, max_length=255)
    registration: str | None = Field(default=None, max_length=120)
    language: str | None = Field(default=None, max_length=10)
    currency: str | None = Field(default=None, max_length=8)
    date_format: str | None = Field(default=None, max_length=16)
    number_format: str | None = Field(default=None, max_length=16)
    timezone: str | None = Field(default=None, max_length=64)
    unit_system: str | None = Field(default=None, max_length=16)
    doc_template: dict[str, Any] | None = None


class MemberRead(BaseModel):
    id: str
    user_id: str
    email: str
    full_name: str
    role: str
    hourly_rate: Decimal
    is_active: bool


class MemberUpdate(BaseModel):
    role: str | None = Field(default=None, pattern="^(owner|admin|manager|member)$")
    hourly_rate: Decimal | None = Field(default=None, ge=0)
    is_active: bool | None = None


class InvitationCreate(BaseModel):
    email: EmailStr
    full_name: str = Field(default="", max_length=200)
    role: str = Field(default="member", pattern="^(admin|manager|member)$")
    hourly_rate: Decimal = Field(default=Decimal("40.00"), ge=0)


class InvitationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    full_name: str
    role: str
    hourly_rate: Decimal
    status: str
    expires_at: datetime
    created_at: datetime


class RolePermissionsUpdate(BaseModel):
    role: str = Field(pattern="^(admin|manager|member)$")
    permissions: dict[str, list[str]]
