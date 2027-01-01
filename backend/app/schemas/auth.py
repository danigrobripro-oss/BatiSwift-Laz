from __future__ import annotations

from datetime import datetime
from typing import Literal
from pydantic import BaseModel, ConfigDict, EmailStr, Field


class RegisterRequest(BaseModel):
    full_name: str = Field(min_length=2, max_length=200)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    company_name: str = Field(min_length=2, max_length=200)
    trade: str = Field(default="", max_length=160)
    language: str = Field(default="fr", max_length=10)
    currency: str = Field(default="EUR", max_length=8)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)
    company_id: str | None = None


class UserSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    full_name: str
    is_active: bool


class MembershipSummary(BaseModel):
    id: str
    company_id: str
    company_name: str
    role: str
    hourly_rate: float
    is_active: bool


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserSummary
    active_membership: MembershipSummary
    memberships: list[MembershipSummary]


class SubscriptionSummary(BaseModel):
    status: Literal["active", "inactive", "unknown"]
    registry_status: Literal["available", "unavailable"]
    plan: str | None = None
    mode: Literal["solo", "team"] | None = None
    laz_active: bool
    pro_active: bool
    max_users: int | None = None
    current_period_end: str | None = None
    cancel_at_period_end: bool = False
    source: str | None = None
    entitlement_sources: list[dict[str, object]] = Field(default_factory=list)


class MeResponse(BaseModel):
    user: UserSummary
    active_membership: MembershipSummary
    memberships: list[MembershipSummary]
    permissions: dict[str, list[str]]
    subscription: SubscriptionSummary
    created_at: datetime | None = None
