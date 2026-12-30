from __future__ import annotations

import os
import re
import tempfile
import uuid
from pathlib import Path

from app.core.config import get_settings
from app.core.errors import AppError

ALLOWED_EXTENSIONS = {
    ".pdf", ".png", ".jpg", ".jpeg", ".webp", ".gif",
    ".doc", ".docx", ".xls", ".xlsx", ".csv", ".txt",
    ".dwg", ".dxf", ".zip",
}

_SAFE_SEGMENT_RE = re.compile(r"[^a-zA-Z0-9._-]+")


def _storage_root() -> Path:
    settings = get_settings()
    root = Path(settings.document_storage_path).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def _ensure_within_root(root: Path, candidate: Path) -> Path:
    resolved_root = root.resolve()
    resolved_candidate = candidate.resolve()
    root_prefix = str(resolved_root) + os.sep
    if not str(resolved_candidate).startswith(root_prefix):
        raise AppError("INVALID_STORAGE_PATH", "Chemin de fichier non autorisé.", status_code=400)
    return resolved_candidate


def sanitize_filename(raw_name: str) -> str:
    base = Path(raw_name or "document").name
    cleaned = _SAFE_SEGMENT_RE.sub("_", base).strip("._")
    return cleaned[:120] or "document"


def save_uploaded_file(company_id: str, original_filename: str, content: bytes) -> tuple[str, str]:
    settings = get_settings()
    if len(content) == 0:
        raise AppError("EMPTY_FILE", "Le fichier envoyé est vide.", status_code=400)
    if len(content) > settings.max_upload_bytes:
        raise AppError(
            "FILE_TOO_LARGE",
            f"Le fichier dépasse la taille maximale autorisée ({settings.max_upload_bytes // (1024 * 1024)} Mo).",
            status_code=413,
        )

    safe_name = sanitize_filename(original_filename)
    ext = Path(safe_name).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise AppError(
            "UNSUPPORTED_FILE_TYPE",
            f"Format de fichier non autorisé ({ext or 'sans extension'}).",
            status_code=400,
        )

    safe_company = _SAFE_SEGMENT_RE.sub("_", company_id)
    key = f"{safe_company}/{uuid.uuid4().hex}{ext}"

    root = _storage_root()
    target = _ensure_within_root(root, root / key)
    target.parent.mkdir(parents=True, exist_ok=True)
    # Écriture atomique : évite tout fichier partiel/corrompu en cas d'arrêt brutal
    # sans jamais écraser un document existant (clé UUID unique).
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".upload-", delete=False) as tmp:
            tmp_path = tmp.name
            tmp.write(content)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp_path, target)
        tmp_path = None
    finally:
        if tmp_path:
            try:
                Path(tmp_path).unlink(missing_ok=True)
            except OSError:
                pass
    return key, safe_name


def check_storage_writable() -> bool:
    """Vérifie sans altérer de document existant que le répertoire de stockage est accessible en écriture."""
    try:
        root = _storage_root()
        with tempfile.NamedTemporaryFile(dir=root, prefix=".health-", delete=True) as tmp:
            tmp.write(b"ok")
            tmp.flush()
        return True
    except OSError:
        return False


def resolve_stored_file(storage_key: str) -> Path:
    if not storage_key or ".." in Path(storage_key).parts:
        raise AppError("INVALID_STORAGE_PATH", "Clé documentaire invalide.", status_code=400)
    root = _storage_root()
    target = _ensure_within_root(root, root / storage_key)
    if not target.is_file():
        raise AppError("FILE_NOT_FOUND", "Fichier introuvable sur le stockage.", status_code=404)
    return target


def delete_stored_file(storage_key: str | None) -> None:
    if not storage_key:
        return
    try:
        path = resolve_stored_file(storage_key)
        path.unlink(missing_ok=True)
    except AppError:
        return
