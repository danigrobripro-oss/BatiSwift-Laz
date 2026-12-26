"""Rate limit server-to-server Pro adossé à la base PostgreSQL.

Remplace le compteur en mémoire de `pro_integration.py`, qui était propre à
chaque worker (aucune cohérence entre processes, perdu au redémarrage).

Principe :
- une ligne `pro_server_auth_rate_limits` par couple (remote, pro_client_id) ;
- l'incrémentation est une instruction SQL unique et atomique
  (INSERT ... ON CONFLICT DO UPDATE ... RETURNING), donc sans course entre
  workers, sur PostgreSQL comme sur SQLite (tests) ;
- la fenêtre expire : après `expires_at`, le compteur redémarre atomiquement
  à 1 dans la même instruction (CASE WHEN expires_at <= now) ;
- les lignes expirées sont purgées au mieux, au plus une fois par fenêtre
  par process (maintenance sans effet sur la correction).

La syntaxe UPSERT utilisée est commune à PostgreSQL et SQLite :
la qualification de colonne par le nom de table dans DO UPDATE et le
clause RETURNING sont supportés par les deux dialectes.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from time import monotonic

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.errors import AppError

SERVER_AUTH_RATE_LIMIT = 60
SERVER_AUTH_RATE_WINDOW_SECONDS = 60

_UPSERT_SQL = text(
    """
    INSERT INTO pro_server_auth_rate_limits
        (bucket_key, remote, client_id, window_start, counter, expires_at)
    VALUES
        (:bucket_key, :remote, :client_id, :window_start, 1, :expires_at)
    ON CONFLICT (bucket_key) DO UPDATE SET
        counter = CASE
            WHEN pro_server_auth_rate_limits.expires_at <= :now THEN 1
            ELSE pro_server_auth_rate_limits.counter + 1
        END,
        window_start = CASE
            WHEN pro_server_auth_rate_limits.expires_at <= :now THEN :window_start
            ELSE pro_server_auth_rate_limits.window_start
        END,
        expires_at = CASE
            WHEN pro_server_auth_rate_limits.expires_at <= :now THEN :expires_at
            ELSE pro_server_auth_rate_limits.expires_at
        END
    RETURNING counter
    """
)

_DELETE_EXPIRED_SQL = text(
    "DELETE FROM pro_server_auth_rate_limits WHERE expires_at <= :now"
)

# Maintenance best-effort : au plus une purge par fenêtre et par process.
# Cette garde est locale au process mais n'a aucun effet sur la correction
# du comptage (partagé en base) ; une purge ratée se rattrape à la suivante.
_last_cleanup_at = 0.0


def _bucket_key(remote: str, client_id: str) -> str:
    return hashlib.sha256(f"{remote}|{client_id}".encode("utf-8")).hexdigest()


def cleanup_expired_rate_limits(db: Session, now: datetime) -> int:
    """Supprime les compteurs expirés. Retourne le nombre de lignes purgées."""
    result = db.execute(_DELETE_EXPIRED_SQL, {"now": now})
    return result.rowcount or 0


def enforce_server_auth_rate_limit(
    db: Session,
    remote: str,
    client_id: str,
    *,
    limit: int = SERVER_AUTH_RATE_LIMIT,
    window_seconds: int = SERVER_AUTH_RATE_WINDOW_SECONDS,
    now: datetime | None = None,
) -> int:
    """Enregistre une tentative d'authentification server-to-server Pro.

    Incrémente atomiquement le compteur partagé en base pour le couple
    (remote, client_id). La fenêtre de `window_seconds` secondes redémarre
    automatiquement à la première requête suivant l'expiration.

    Retourne le compteur courant après incrémentation. Lève une AppError
    429 « RATE_LIMITED » dès que le compteur dépasse `limit`.

    Le commit est fait ici volontairement : le compteur doit persistér même
    lorsque la tentative d'authentification échoue ensuite (secret invalide,
    code expiré…), sinon le rate limit ne compterait que les succès.
    """
    global _last_cleanup_at
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    window_start = current
    expires_at = current + timedelta(seconds=window_seconds)

    try:
        if monotonic() - _last_cleanup_at >= window_seconds:
            cleanup_expired_rate_limits(db, current)
            _last_cleanup_at = monotonic()

        row = db.execute(
            _UPSERT_SQL,
            {
                "bucket_key": _bucket_key(remote, client_id),
                "remote": remote,
                "client_id": client_id,
                "window_start": window_start,
                "counter": 1,
                "expires_at": expires_at,
                "now": current,
            },
        ).first()
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise AppError(
            "RATE_LIMIT_UNAVAILABLE",
            "La limitation de débit est temporairement indisponible.",
            status_code=503,
        ) from exc
    counter = int(row[0]) if row else 1
    if counter > limit:
        raise AppError(
            "RATE_LIMITED",
            "Trop de tentatives d'authentification Pro. Réessayez plus tard.",
            status_code=429,
        )
    return counter
