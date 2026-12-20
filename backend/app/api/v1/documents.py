from __future__ import annotations

from urllib.parse import urlparse

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import AuthContext, ensure_tenant_fk, require_permission
from app.core.config import get_settings
from app.core.errors import AppError
from app.db.session import get_db
from app.models.collaboration import Document, DocumentLink
from app.models.commercial import Invoice, Quote
from app.models.crm import Contact
from app.models.finance import Expense, Purchase
from app.models.planning import Task
from app.models.project import Project
from app.schemas.collaboration import DocumentExternalCreate, DocumentLinkInput, DocumentRead
from app.schemas.common import MessageResponse
from app.services.audit import log_audit
from app.services.storage import (
    delete_stored_file,
    resolve_stored_file,
    sanitize_filename,
    save_uploaded_file,
)

router = APIRouter(prefix="/documents", tags=["Documents"])

_LINK_MODEL_MAP = {
    "project": Project,
    "contact": Contact,
    "quote": Quote,
    "invoice": Invoice,
    "expense": Expense,
    "purchase": Purchase,
    "task": Task,
}


def _ensure_link_target(db: Session, company_id: str, entity_type: str, entity_id: str) -> None:
    model = _LINK_MODEL_MAP.get(entity_type)
    if model is None:
        raise AppError("INVALID_ENTITY_TYPE", "Type d'entité de rattachement non autorisé.", status_code=400)
    ensure_tenant_fk(db, model, entity_id, company_id, "Entité rattachée")


def _validate_external_url(raw: str) -> str:
    parsed = urlparse(raw.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise AppError("INVALID_URL", "Seules les URL http:// ou https:// sont autorisées.", status_code=400)
    return raw.strip()


@router.get("", response_model=list[DocumentRead])
def list_documents(
    entity_type: str | None = Query(default=None),
    entity_id: str | None = Query(default=None),
    ctx: AuthContext = Depends(require_permission("documents", "view")),
    db: Session = Depends(get_db),
) -> list[DocumentRead]:
    stmt = (
        select(Document)
        .options(selectinload(Document.links))
        .where(Document.company_id == ctx.company.id)
        .order_by(Document.created_at.desc())
    )
    if entity_type and entity_id:
        stmt = stmt.join(DocumentLink, DocumentLink.document_id == Document.id).where(
            DocumentLink.company_id == ctx.company.id,
            DocumentLink.entity_type == entity_type,
            DocumentLink.entity_id == entity_id,
        )
    return [DocumentRead.model_validate(d) for d in db.scalars(stmt).all()]


@router.post("/upload", response_model=DocumentRead, status_code=status.HTTP_201_CREATED)
async def upload_document(
    file: UploadFile = File(...),
    name: str | None = Form(default=None),
    doc_type: str = Form(default="Document"),
    entity_type: str | None = Form(default=None),
    entity_id: str | None = Form(default=None),
    ctx: AuthContext = Depends(require_permission("documents", "create")),
    db: Session = Depends(get_db),
) -> DocumentRead:
    settings = get_settings()
    content = await file.read(settings.max_upload_bytes + 1)
    if len(content) > settings.max_upload_bytes:
        raise AppError(
            "FILE_TOO_LARGE",
            f"Le fichier dépasse la taille maximale autorisée ({settings.max_upload_bytes // (1024 * 1024)} Mo).",
            status_code=413,
        )
    if entity_type and entity_id:
        _ensure_link_target(db, ctx.company.id, entity_type, entity_id)
    storage_key, safe_name = save_uploaded_file(ctx.company.id, file.filename or "document", content)

    doc = Document(
        company_id=ctx.company.id,
        uploaded_by_id=ctx.user.id,
        name=(name.strip()[:255] if name and name.strip() else safe_name),
        doc_type=doc_type[:64],
        source="upload",
        storage_key=storage_key,
        mime_type=file.content_type or "application/octet-stream",
        size_bytes=len(content),
    )
    db.add(doc)
    db.flush()

    if entity_type and entity_id:
        db.add(
            DocumentLink(
                company_id=ctx.company.id,
                document_id=doc.id,
                entity_type=entity_type,
                entity_id=entity_id,
            )
        )
    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "document.upload", f"Ajout document {doc.name}")
    db.commit()
    doc = db.scalar(select(Document).options(selectinload(Document.links)).where(Document.id == doc.id))
    return DocumentRead.model_validate(doc)


@router.post("/external", response_model=DocumentRead, status_code=status.HTTP_201_CREATED)
def create_external_document(
    payload: DocumentExternalCreate,
    ctx: AuthContext = Depends(require_permission("documents", "create")),
    db: Session = Depends(get_db),
) -> DocumentRead:
    url = _validate_external_url(payload.external_url)
    doc = Document(
        company_id=ctx.company.id,
        uploaded_by_id=ctx.user.id,
        name=payload.name,
        doc_type=payload.doc_type,
        source="external",
        external_url=url,
    )
    db.add(doc)
    db.flush()
    for link in payload.links:
        _ensure_link_target(db, ctx.company.id, link.entity_type, link.entity_id)
        db.add(
            DocumentLink(
                company_id=ctx.company.id,
                document_id=doc.id,
                entity_type=link.entity_type,
                entity_id=link.entity_id,
            )
        )
    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "document.link_external", f"Lien externe ajouté : {doc.name}")
    db.commit()
    doc = db.scalar(select(Document).options(selectinload(Document.links)).where(Document.id == doc.id))
    return DocumentRead.model_validate(doc)


@router.post("/{document_id}/links", response_model=DocumentRead)
def add_document_link(
    document_id: str,
    payload: DocumentLinkInput,
    ctx: AuthContext = Depends(require_permission("documents", "edit")),
    db: Session = Depends(get_db),
) -> DocumentRead:
    doc = db.scalar(
        select(Document).options(selectinload(Document.links)).where(Document.id == document_id, Document.company_id == ctx.company.id)
    )
    if not doc:
        raise AppError("DOCUMENT_NOT_FOUND", "Document introuvable.", status_code=404)
    _ensure_link_target(db, ctx.company.id, payload.entity_type, payload.entity_id)
    existing = db.scalar(
        select(DocumentLink.id).where(
            DocumentLink.document_id == doc.id,
            DocumentLink.entity_type == payload.entity_type,
            DocumentLink.entity_id == payload.entity_id,
        )
    )
    if not existing:
        db.add(
            DocumentLink(
                company_id=ctx.company.id,
                document_id=doc.id,
                entity_type=payload.entity_type,
                entity_id=payload.entity_id,
            )
        )
        db.commit()
        db.refresh(doc, attribute_names=["links"])
    return DocumentRead.model_validate(doc)


@router.get("/{document_id}/download")
def download_document(
    document_id: str,
    ctx: AuthContext = Depends(require_permission("documents", "view")),
    db: Session = Depends(get_db),
) -> FileResponse:
    doc = db.scalar(select(Document).where(Document.id == document_id, Document.company_id == ctx.company.id))
    if not doc:
        raise AppError("DOCUMENT_NOT_FOUND", "Document introuvable.", status_code=404)
    if doc.source != "upload" or not doc.storage_key:
        raise AppError("NOT_LOCAL_FILE", "Ce document est un lien externe.", status_code=400)
    path = resolve_stored_file(doc.storage_key)
    return FileResponse(
        path=str(path),
        media_type=doc.mime_type or "application/octet-stream",
        filename=sanitize_filename(doc.name),
    )


@router.delete("/{document_id}", response_model=MessageResponse)
def delete_document(
    document_id: str,
    ctx: AuthContext = Depends(require_permission("documents", "delete")),
    db: Session = Depends(get_db),
) -> MessageResponse:
    doc = db.scalar(select(Document).where(Document.id == document_id, Document.company_id == ctx.company.id))
    if not doc:
        raise AppError("DOCUMENT_NOT_FOUND", "Document introuvable.", status_code=404)
    key = doc.storage_key
    name = doc.name
    db.delete(doc)
    log_audit(db, ctx.company.id, ctx.user.id, ctx.user.full_name, "document.delete", f"Suppression document {name}")
    db.commit()
    delete_stored_file(key)
    return MessageResponse(message="Document supprimé.")
