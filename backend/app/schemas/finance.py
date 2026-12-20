from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class PurchaseCreate(BaseModel):
    reference: str | None = Field(default=None, max_length=64)
    supplier_id: str | None = None
    project_id: str | None = None
    description: str = Field(min_length=1, max_length=400)
    qty: Decimal = Field(default=Decimal("1.000"), ge=0)
    unit: str = Field(default="lot", max_length=24)
    amount: Decimal = Field(ge=0)
    status: str = Field(default="À commander", max_length=32)
    purchase_date: date | None = None


class PurchaseUpdate(BaseModel):
    supplier_id: str | None = None
    project_id: str | None = None
    description: str | None = Field(default=None, min_length=1, max_length=400)
    qty: Decimal | None = Field(default=None, ge=0)
    unit: str | None = Field(default=None, max_length=24)
    amount: Decimal | None = Field(default=None, ge=0)
    status: str | None = Field(default=None, max_length=32)
    purchase_date: date | None = None


class PurchaseRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    company_id: str
    supplier_id: str | None
    project_id: str | None
    reference: str
    description: str
    qty: Decimal
    unit: str
    amount: Decimal
    status: str
    purchase_date: date | None
    recorded_expense_id: str | None = None
    created_at: datetime
    updated_at: datetime


class ExpenseCreate(BaseModel):
    project_id: str | None = None
    supplier_id: str | None = None
    category: str = Field(default="other", pattern="^(materials|labor|subcontract|overhead|other)$")
    label: str = Field(min_length=1, max_length=255)
    amount: Decimal = Field(ge=0)
    expense_date: date
    note: str = Field(default="", max_length=4000)


class ExpenseUpdate(BaseModel):
    project_id: str | None = None
    supplier_id: str | None = None
    category: str | None = Field(default=None, pattern="^(materials|labor|subcontract|overhead|other)$")
    label: str | None = Field(default=None, min_length=1, max_length=255)
    amount: Decimal | None = Field(default=None, ge=0)
    expense_date: date | None = None
    note: str | None = Field(default=None, max_length=4000)


class ExpenseRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    company_id: str
    project_id: str | None
    supplier_id: str | None
    source_purchase_id: str | None
    category: str
    label: str
    amount: Decimal
    expense_date: date
    note: str
    created_at: datetime
    updated_at: datetime
