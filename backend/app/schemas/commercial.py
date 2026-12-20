from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class QuoteLineInput(BaseModel):
    line_type: str = Field(default="service", pattern="^(service|material)$")
    description: str = Field(min_length=1, max_length=500)
    qty: Decimal = Field(default=Decimal("1.000"), ge=0)
    unit: str = Field(default="u", max_length=24)
    unit_price: Decimal = Field(default=Decimal("0.00"), ge=0)


class QuoteLineRead(QuoteLineInput):
    model_config = ConfigDict(from_attributes=True)

    id: str
    position: int


class QuoteCreate(BaseModel):
    reference: str | None = Field(default=None, max_length=64)
    client_id: str | None = None
    project_id: str | None = None
    object: str = Field(min_length=1, max_length=255)
    status: str = Field(default="Brouillon", max_length=32)
    valid_until: date | None = None
    notes: str = Field(default="", max_length=8000)
    lines: list[QuoteLineInput] = Field(default_factory=list)


class QuoteUpdate(BaseModel):
    client_id: str | None = None
    project_id: str | None = None
    object: str | None = Field(default=None, min_length=1, max_length=255)
    status: str | None = Field(default=None, max_length=32)
    valid_until: date | None = None
    notes: str | None = Field(default=None, max_length=8000)
    lines: list[QuoteLineInput] | None = None
    version: int | None = None


class QuoteStatusUpdate(BaseModel):
    status: str = Field(min_length=1, max_length=32)


class QuoteRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    company_id: str
    client_id: str | None
    project_id: str | None
    reference: str
    object: str
    status: str
    valid_until: date | None
    notes: str
    version: int
    total: Decimal = Decimal("0.00")
    lines: list[QuoteLineRead] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class InvoiceLineInput(BaseModel):
    description: str = Field(min_length=1, max_length=500)
    qty: Decimal = Field(default=Decimal("1.000"), ge=0)
    unit: str = Field(default="u", max_length=24)
    unit_price: Decimal = Field(default=Decimal("0.00"), ge=0)


class InvoiceLineRead(InvoiceLineInput):
    model_config = ConfigDict(from_attributes=True)

    id: str
    position: int


class PaymentCreate(BaseModel):
    invoice_id: str
    paid_date: date
    amount: Decimal = Field(gt=0)
    method: str = Field(default="Virement", max_length=40)
    reference: str = Field(default="", max_length=120)
    note: str = Field(default="", max_length=2000)


class PaymentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    company_id: str
    invoice_id: str
    paid_date: date
    amount: Decimal
    method: str
    reference: str
    note: str
    created_at: datetime


class InvoiceCreate(BaseModel):
    reference: str | None = Field(default=None, max_length=64)
    client_id: str | None = None
    project_id: str | None = None
    quote_id: str | None = None
    invoice_type: str = Field(default="standard", pattern="^(standard|deposit|intermediate|final)$")
    object: str = Field(default="", max_length=255)
    status: str = Field(default="Brouillon", max_length=32)
    issued_at: date | None = None
    due_date: date | None = None
    lines: list[InvoiceLineInput] = Field(default_factory=list)


class InvoiceUpdate(BaseModel):
    client_id: str | None = None
    project_id: str | None = None
    invoice_type: str | None = Field(default=None, pattern="^(standard|deposit|intermediate|final)$")
    object: str | None = Field(default=None, max_length=255)
    status: str | None = Field(default=None, max_length=32)
    issued_at: date | None = None
    due_date: date | None = None
    lines: list[InvoiceLineInput] | None = None
    version: int | None = None


class InvoiceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    company_id: str
    client_id: str | None
    project_id: str | None
    quote_id: str | None
    reference: str
    invoice_type: str
    object: str
    status: str
    issued_at: date | None
    due_date: date | None
    version: int
    total: Decimal = Decimal("0.00")
    paid_amount: Decimal = Decimal("0.00")
    remaining_amount: Decimal = Decimal("0.00")
    lines: list[InvoiceLineRead] = Field(default_factory=list)
    payments: list[PaymentRead] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class MilestoneCreate(BaseModel):
    client_id: str | None = None
    project_id: str | None = None
    invoice_id: str | None = None
    label: str = Field(min_length=1, max_length=200)
    milestone_type: str = Field(default="Acompte", max_length=32)
    amount: Decimal = Field(ge=0)
    due_date: date | None = None
    status: str = Field(default="À venir", max_length=32)


class MilestoneUpdate(BaseModel):
    label: str | None = Field(default=None, min_length=1, max_length=200)
    milestone_type: str | None = Field(default=None, max_length=32)
    amount: Decimal | None = Field(default=None, ge=0)
    due_date: date | None = None
    status: str | None = Field(default=None, max_length=32)
    invoice_id: str | None = None


class MilestoneRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    company_id: str
    client_id: str | None
    project_id: str | None
    invoice_id: str | None
    label: str
    milestone_type: str
    amount: Decimal
    due_date: date | None
    status: str
    created_at: datetime
    updated_at: datetime
