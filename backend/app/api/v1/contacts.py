from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, require_permission
from app.core.errors import AppError
from app.db.session import get_db
from app.models.crm import Contact
from app.schemas.common import MessageResponse
from app.schemas.crm import ContactCreate, ContactRead, ContactUpdate
from app.services.audit import log_audit

router = APIRouter(prefix="/contacts", tags=["Contacts CRM"])


@router.get("", response_model=list[ContactRead])
def list_contacts(
    contact_type: str | None = Query(default=None, pattern="^(client|supplier|both)$"),
    q: str | None = Query(default=None, max_length=120),
    ctx: AuthContext = Depends(require_permission("contacts", "view")),
    db: Session = Depends(get_db),
) -> list[ContactRead]:
    stmt = select(Contact).where(Contact.company_id == ctx.company.id)
    if contact_type:
        stmt = stmt.where(or_(Contact.contact_type == contact_type, Contact.contact_type == "both"))
    if q:
        pat = f"%{q.strip()}%"
        stmt = stmt.where(or_(Contact.name.ilike(pat), Contact.company_name.ilike(pat), Contact.email.ilike(pat)))
    rows = db.scalars(stmt.order_by(Contact.name.asc())).all()
    return [ContactRead.model_validate(r) for r in rows]


@router.post("", response_model=ContactRead, status_code=status.HTTP_201_CREATED)
def create_contact(
    payload: ContactCreate,
    ctx: AuthContext = Depends(require_permission("contacts", "create")),
    db: Session = Depends(get_db),
) -> ContactRead:
    contact = Contact(company_id=ctx.company.id, **payload.model_dump())
    db.add(contact)
    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "contact.create", f"Création du contact {contact.name}")
    db.commit()
    db.refresh(contact)
    return ContactRead.model_validate(contact)


@router.get("/{contact_id}", response_model=ContactRead)
def get_contact(
    contact_id: str,
    ctx: AuthContext = Depends(require_permission("contacts", "view")),
    db: Session = Depends(get_db),
) -> ContactRead:
    contact = db.scalar(select(Contact).where(Contact.id == contact_id, Contact.company_id == ctx.company.id))
    if not contact:
        raise AppError("CONTACT_NOT_FOUND", "Contact introuvable.", status_code=404)
    return ContactRead.model_validate(contact)


@router.patch("/{contact_id}", response_model=ContactRead)
def update_contact(
    contact_id: str,
    payload: ContactUpdate,
    ctx: AuthContext = Depends(require_permission("contacts", "edit")),
    db: Session = Depends(get_db),
) -> ContactRead:
    contact = db.scalar(select(Contact).where(Contact.id == contact_id, Contact.company_id == ctx.company.id))
    if not contact:
        raise AppError("CONTACT_NOT_FOUND", "Contact introuvable.", status_code=404)
    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(contact, k, v)
    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "contact.update", f"Mise à jour du contact {contact.name}")
    db.commit()
    db.refresh(contact)
    return ContactRead.model_validate(contact)


@router.delete("/{contact_id}", response_model=MessageResponse)
def delete_contact(
    contact_id: str,
    ctx: AuthContext = Depends(require_permission("contacts", "delete")),
    db: Session = Depends(get_db),
) -> MessageResponse:
    contact = db.scalar(select(Contact).where(Contact.id == contact_id, Contact.company_id == ctx.company.id))
    if not contact:
        raise AppError("CONTACT_NOT_FOUND", "Contact introuvable.", status_code=404)
    name = contact.name
    db.delete(contact)
    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "contact.delete", f"Suppression du contact {name}")
    db.commit()
    return MessageResponse(message="Contact supprimé.")
