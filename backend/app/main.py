from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from sqlalchemy.exc import IntegrityError

from app.api.deps import resolve_bearer_context
from app.api.v1 import api_router
from app.core.config import get_settings, validate_production_config
from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.pro_integration import IdempotencyKey

logger = logging.getLogger("batiswift.laz")


def create_app() -> FastAPI:
    settings = get_settings()
    if settings.is_production:
        # En production, le démarrage échoue si les secrets requis sont absents
        # ou si le cookie de refresh ne peut pas être Secure.
        problems = validate_production_config(settings)
        if problems:
            raise RuntimeError(
                "Configuration de production invalide, démarrage refusé : " + "; ".join(problems)
            )
    app = FastAPI(
        title=settings.app_name,
        version="1.0.0",
        description=(
            "API REST versionnée de BâtiSwift Laz — gestion opérationnelle internationale BTP "
            "(multi-entreprise, CRM, devis/factures, chantiers, rentabilité avant frais généraux, "
            "achats, planning, documents, collaboration et synchronisation hors connexion)."
        ),
        docs_url="/docs",
        redoc_url="/redoc",
    )

    # CORS strict sans wildcard '*' avec credentials
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Accept", "Idempotency-Key"],
    )

    @app.exception_handler(AppError)
    async def handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"error": exc.detail})

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Erreur interne non gérée: %s", exc)
        return JSONResponse(
            status_code=500,
            content={"error": {"code": "INTERNAL_ERROR", "message": "Une erreur interne est survenue."}},
        )

    @app.middleware("http")
    async def idempotency_middleware(request: Request, call_next):  # type: ignore[no-untyped-def]
        """Réutilise les réponses des mutations rejouées avec la même clé d'opération.

        La clé est limitée à l'utilisateur et à l'entreprise du jeton Bearer. Une
        requête en cours n'est jamais exécutée une seconde fois : le client conserve
        son opération et peut la réconcilier sans créer de doublon.
        """
        key = request.headers.get("Idempotency-Key", "").strip()
        if not key or request.method not in {"POST", "PUT", "PATCH", "DELETE"}:
            return await call_next(request)
        if request.url.path.startswith("/api/v1/auth/"):
            return await call_next(request)
        authorization = request.headers.get("Authorization", "")
        if not authorization.startswith("Bearer "):
            return await call_next(request)
        raw_token = authorization[7:].strip()

        # Résoudre l'identité AVANT de scoper la clé d'idempotence : le jeton
        # peut être un JWT utilisateur OU un jeton délégué Pro opaque (non JWT).
        # Le scoping reste user|company dans les deux cas.
        db_ctx = SessionLocal()
        try:
            ctx = resolve_bearer_context(raw_token, db_ctx)
        except Exception:
            ctx = None
        finally:
            db_ctx.close()
        if ctx is None:
            # Jeton illisible : la route protégée refusera l'accès (401,
            # échec fermé conservé). Sans identité résolue, impossible de
            # scoper la clé user|company — on ne fabrique pas d'entrée
            # d'idempotence pour une requête qui sera de toute façon refusée.
            return await call_next(request)
        user_id = ctx.user.id
        company_id = ctx.company.id

        body = await request.body()
        endpoint = f"{request.method} {request.url.path}?{request.url.query}"
        scoped_key = hashlib.sha256(f"{user_id}|{company_id}|{key}|{endpoint}".encode("utf-8")).hexdigest()
        digest = hashlib.sha256()
        digest.update(endpoint.encode("utf-8"))
        if request.headers.get("content-type", "").startswith("multipart/form-data"):
            # La boundary multipart change à chaque nouvelle tentative. La clé d'opération
            # identifie alors à elle seule la charge utile, sans réutiliser une boundary.
            digest.update(key.encode("utf-8"))
        else:
            digest.update(body)
        request_hash = digest.hexdigest()
        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(hours=24)

        def cached_response(entry: IdempotencyKey) -> Response:
            if entry.response_status == 425:
                return JSONResponse(
                    status_code=425,
                    content={"error": {
                        "code": "IDEMPOTENCY_IN_PROGRESS",
                        "message": "La mutation précédente est encore en cours ; aucune nouvelle exécution n'a été lancée.",
                    }},
                )
            try:
                envelope = json.loads(entry.response_body)
                return Response(
                    content=envelope["body"],
                    status_code=entry.response_status,
                    media_type=envelope.get("content_type", "application/json"),
                )
            except (KeyError, TypeError, ValueError, json.JSONDecodeError):
                return JSONResponse(
                    status_code=409,
                    content={"error": {
                        "code": "IDEMPOTENCY_CONFLICT",
                        "message": "Le résultat idempotent stocké est illisible.",
                    }},
                )

        db = SessionLocal()
        try:
            entry = db.get(IdempotencyKey, scoped_key)
            # Ne pas supprimer une entrée expirée : une file hors ligne peut être
            # rejouée après 24 h et une suppression recréerait un doublon.
            if entry:
                if entry.request_hash != request_hash:
                    return JSONResponse(
                        status_code=409,
                        content={"error": {
                            "code": "IDEMPOTENCY_CONFLICT",
                            "message": "Cette clé a déjà été utilisée avec une autre requête.",
                        }},
                    )
                return cached_response(entry)
            db.add(IdempotencyKey(
                key=scoped_key,
                endpoint=endpoint[:255],
                user_id=user_id,
                company_id=company_id,
                request_hash=request_hash,
                response_status=425,
                response_body=json.dumps({"processing": True}),
                created_at=now,
                expires_at=expires_at,
            ))
            db.commit()
        except IntegrityError:
            db.rollback()
            entry = db.get(IdempotencyKey, scoped_key)
            if entry is None:
                raise
            if entry.request_hash != request_hash:
                return JSONResponse(
                    status_code=409,
                    content={"error": {
                        "code": "IDEMPOTENCY_CONFLICT",
                        "message": "Cette clé a déjà été utilisée avec une autre requête.",
                    }},
                )
            return cached_response(entry)
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

        async def receive() -> dict[str, object]:
            return {"type": "http.request", "body": body, "more_body": False}

        response = await call_next(Request(request.scope, receive))
        response_body = b"".join([chunk async for chunk in response.body_iterator])
        content_type = response.headers.get("content-type", "application/json")

        db = SessionLocal()
        try:
            entry = db.get(IdempotencyKey, scoped_key)
            if entry:
                if response.status_code >= 400 or not content_type.startswith("application/json"):
                    # Une erreur ou une réponse non JSON n'est pas rejouée comme un succès.
                    db.delete(entry)
                else:
                    entry.response_status = response.status_code
                    entry.response_body = json.dumps({
                        "content_type": content_type,
                        "body": response_body.decode("utf-8"),
                    }, ensure_ascii=False)
                    entry.expires_at = expires_at
                db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

        headers = dict(response.headers)
        headers.pop("content-length", None)
        return Response(
            content=response_body,
            status_code=response.status_code,
            headers=headers,
            media_type=content_type.split(";", 1)[0],
        )

    @app.get("/health", tags=["Santé"])
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "batiswift-laz-api", "version": "1.0.0"}

    @app.get("/health/storage", tags=["Santé"])
    def health_storage() -> JSONResponse:
        from app.services.storage import check_storage_writable

        if check_storage_writable():
            return JSONResponse(status_code=200, content={"status": "ok", "writable": True})
        return JSONResponse(status_code=503, content={"status": "error", "writable": False})

    app.include_router(api_router, prefix=settings.api_v1_prefix)
    return app


app = create_app()
