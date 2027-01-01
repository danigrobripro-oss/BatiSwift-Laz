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

    # Intégration BâtiSwift Pro (délégation de jetons).
    # Aucun secret n'est généré ou codé en dur : sans PRO_CLIENT_SECRET explicite,
    # l'échange de jetons Pro est refusé (503) et le démarrage de production échoue.
    pro_client_id: str = "batiswift-pro"
    # Allowlist optionnelle pour les appels server-to-server. Vide : utilise pro_client_id.
    # Plusieurs identifiants peuvent être séparés par des virgules.
    pro_allowed_client_ids: str = ""
    pro_client_secret: str = ""
    # Rate limit des appels server-to-server Pro (échange de jetons, révocation).
    # Compteur partagé en base PostgreSQL (table pro_server_auth_rate_limits),
    # fenêtre de `pro_server_auth_rate_window_seconds` secondes.
    pro_server_auth_rate_limit: int = 60
    pro_server_auth_rate_window_seconds: int = 60
    # URL publique de l'application BâtiSwift Pro, utilisée pour le lien profond
    # de connexion depuis Laz (?laz_auth_code=...&laz_company_id=...). Vide :
    # l'interface Laz affiche le code d'autorisation à saisir manuellement dans Pro.
    pro_app_url: str = ""

    # SSO OIDC vers l'identité centrale BâtiSwift (authorization code + PKCE).
    # Aucune valeur par défaut sensible : sans configuration explicite, le SSO reste
    # désactivé (/auth/sso-status enabled:false) et les routes SSO répondent 503.
    sso_enabled: bool = False
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_redirect_uri: str = ""
    oidc_scopes: str = "openid email profile"
    # URL publique de l'application frontend (cible des redirections du callback SSO).
    app_base_url: str = "http://localhost:3000"

    # Registre central des abonnements (agent-btp) : droits Laz/Pro et limites
    # d'équipe. S'il est indisponible, la consultation reste possible mais les
    # mutations payantes et délégations Pro échouent explicitement en 503.
    agent_btp_api_url: str = ""
    ecosystem_api_key: str = ""
    # Clé serveur distincte pour le control-plane BâtiAdmin ↔ Laz (lecture seule).
    laz_admin_api_key: str = ""

    @property
    def oidc_configured(self) -> bool:
        return all(
            str(v).strip()
            for v in (
                self.oidc_issuer,
                self.oidc_client_id,
                self.oidc_client_secret,
                self.oidc_redirect_uri,
            )
        )

    @property
    def sso_active(self) -> bool:
        """SSO utilisable : activé ET configuration OIDC complète."""
        return self.sso_enabled and self.oidc_configured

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

    @property
    def is_production(self) -> bool:
        return self.app_env.strip().lower() == "production"


def validate_production_config(settings: Settings) -> list[str]:
    """Vérifie que les secrets requis sont présents lorsque APP_ENV=production.

    Retourne la liste des problèmes détectés (vide si la configuration est valide).
    Appelée au démarrage de l'application : en production, tout problème doit faire
    échouer le démarrage plutôt que de fonctionner avec des secrets absents ou
    un cookie de refresh non Secure.
    """
    problems: list[str] = []
    if not settings.is_production:
        return problems
    if not settings.jwt_secret_key or len(settings.jwt_secret_key) < 32:
        problems.append("JWT_SECRET_KEY (obligatoire, >= 32 caractères en production)")
    if not settings.pro_client_secret:
        problems.append(
            "PRO_CLIENT_SECRET (obligatoire en production pour l'échange de jetons Pro)"
        )
    if not settings.cookie_secure:
        problems.append("COOKIE_SECURE doit être True en production (cookie de refresh Secure)")
    if settings.sso_enabled and not settings.oidc_configured:
        problems.append(
            "SSO activé (SSO_ENABLED=true) mais configuration OIDC incomplète : "
            "OIDC_ISSUER, OIDC_CLIENT_ID, OIDC_CLIENT_SECRET et OIDC_REDIRECT_URI sont obligatoires."
        )
    return problems


@lru_cache
def get_settings() -> Settings:
    return Settings()
