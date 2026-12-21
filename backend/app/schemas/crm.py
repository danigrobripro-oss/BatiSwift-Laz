from __future__ import annotations

from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field


class ContactBase(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    company_name: str = Field(default="", max_length=200)
    contact_type: str = Field(default="client", pattern="^(client|supplier|both)$")
    email: str = Field(default="", max_length=255)
    phone: str = Field(default="", max_length=64)
    address: str = Field(default="", max_length=500)
    notes: str = Field(default="", max_length=4000)
    # Lot E : champs d'origine (synchro Marketplace→Laz)
    source: str | None = Field(default=None, max_length=64)
    marketplace_lead_id: str | None = Field(default=None, max_length=64)


class ContactCreate(ContactBase):
    pass


class ContactUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    company_name: str | None = Field(default=None, max_length=200)
    contact_type: str | None = Field(default=None, pattern="^(client|supplier|both)$")
    email: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=64)
    address: str | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=4000)
    source: str | None = Field(default=None, max_length=64)
    marketplace_lead_id: str | None = Field(default=None, max_length=64)


class ContactRead(ContactBase):
    model_config = ConfigDict(from_attributes=True)

    id: str
    company_id: str
    created_at: datetime
    updated_at: datetime
