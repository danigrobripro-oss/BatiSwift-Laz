from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from app.core.config import get_settings

try:
    from argon2 import PasswordHasher
    from argon2.exceptions import VerifyMismatchError

    _ph = PasswordHasher()
    _HAS_ARGON2 = True
except ImportError:
    _ph = None
    _HAS_ARGON2 = False

try:
    import jwt  # PyJWT
except ImportError:
    jwt = None  # type: ignore[assignment]


def hash_password(password: str) -> str:
    if not password or len(password) < 8:
        raise ValueError("Le mot de passe doit contenir au moins 8 caractères.")
    if _HAS_ARGON2 and _ph is not None:
        return _ph.hash(password)
    # Fallback stdlib scrypt (utile si argon2-cffi absent lors de tests isolés)
    salt = secrets.token_hex(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt.encode("utf-8"), n=2**14, r=8, p=1)
    return f"scrypt${salt}${dk.hex()}"


def verify_password(plain_password: str, hashed_password: str) -> bool:
    if not plain_password or not hashed_password:
        return False
    if hashed_password.startswith("scrypt$"):
        parts = hashed_password.split("$")
        if len(parts) != 3:
            return False
        _, salt, expected_hex = parts
        dk = hashlib.scrypt(
            plain_password.encode("utf-8"), salt=salt.encode("utf-8"), n=2**14, r=8, p=1
        )
        return hmac.compare_digest(dk.hex(), expected_hex)
    if _HAS_ARGON2 and _ph is not None:
        try:
            return _ph.verify(hashed_password, plain_password)
        except VerifyMismatchError:
            return False
    return False


def create_access_token(
    subject: str,
    company_id: str,
    role: str,
    extra: dict[str, Any] | None = None,
) -> str:
    if jwt is None:
        raise RuntimeError("PyJWT doit être installé pour émettre des jetons JWT.")
    settings = get_settings()
    now = datetime.now(timezone.utc)
    exp = now + timedelta(minutes=settings.access_token_expire_minutes)
    payload: dict[str, Any] = {
        "sub": subject,
        "cid": company_id,
        "role": role,
        "type": "access",
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    if extra:
        payload.update(extra)
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def create_refresh_token_pair() -> tuple[str, str, datetime]:
    """Retourne (token_brut_cookie, hash_sha256_db, expiration)."""
    settings = get_settings()
    raw = secrets.token_urlsafe(48)
    token_hash = hash_token(raw)
    exp = datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_expire_days)
    return raw, token_hash, exp


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def decode_access_token(token: str) -> dict[str, Any]:
    if jwt is None:
        raise RuntimeError("PyJWT doit être installé pour vérifier les jetons JWT.")
    settings = get_settings()
    payload = jwt.decode(token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])
    if payload.get("type") != "access":
        raise ValueError("Type de jeton invalide.")
    return payload
