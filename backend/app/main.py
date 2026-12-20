from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1 import api_router
from app.core.config import get_settings
from app.core.errors import AppError

logger = logging.getLogger("batiswift.laz")


def create_app() -> FastAPI:
    settings = get_settings()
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
        allow_headers=["Authorization", "Content-Type", "Accept"],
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

    @app.get("/health", tags=["Santé"])
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "batiswift-laz-api", "version": "1.0.0"}

    app.include_router(api_router, prefix=settings.api_v1_prefix)
    return app


app = create_app()
