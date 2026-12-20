from __future__ import annotations

import secrets
from functools import lru_cache
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    app_name: str = "BâtiSwift Laz API"
    api_v1_prefix: str = "/api/v1"

    database_url: str = Field(
        default="postgresql+psycopg://batiswift:batiswift@localhost:5432/batiswift_laz"
    )

    # En l'absence de variable d'environnement en dev/test, une clé éphémère est générée en mémoire
    # (aucun secret codé en dur dans le dépôt public). En production, la clé explicite (>= 32 car.) est obligatoire.
    jwt_secret_key: str = Field(default_factory=lambda: secrets.token_urlsafe(48))
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 14

    allowed_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    document_storage_path: str = "./storage/documents"
    max_upload_bytes: int = 26_214_400  # 25 Mo
    cookie_secure: bool = False

    # Intégration BâtiSwift Pro (délégation de jetons)
    pro_client_id: str = "batiswift-pro"
    pro_client_secret: str = Field(default_factory=lambda: secrets.token_urlsafe(32))

    @field_validator("jwt_secret_key", mode="before")
    @classmethod
    def _ensure_jwt_secret(cls, value: str | None, info) -> str:
        raw = str(value or "").strip()
        env = str((info.data or {}).get("app_env", "development")).lower()
        if not raw:
            if env == "production":
                raise ValueError("JWT_SECRET_KEY est obligatoire lorsque APP_ENV=production.")
            return secrets.token_urlsafe(48)
        if env == "production" and len(raw) < 32:
            raise ValueError("JWT_SECRET_KEY doit contenir au moins 32 caractères en production.")
        return raw

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip() and o.strip() != "*"]


@lru_cache
def get_settings() -> Settings:
    return Settings()
