"""Droits de l'entreprise Laz adossés au registre central d'abonnements agent-btp.

Contrat d'API (implémenté côté agent-btp, ne pas modifier) :
    GET {AGENT_BTP_API_URL}/api/internal/v1/entitlements?laz_company_id=<company_id>
    Header : X-Ecosystem-Key: <ECOSYSTEM_API_KEY>
    Réponse : {pro_active, laz_active, plan, max_users, current_period_end, ...}
              ou 404 si la compagnie est inconnue du registre.

Politique fail-closed pour les OPÉRATIONS SENSIBLES (création d'invitation,
activation de membre) via ensure_member_capacity :
- registre INDISPONIBLE (non configuré, erreur réseau/timeout, HTTP 5xx/503/
  autre, JSON invalide) → 503 REGISTRY_UNAVAILABLE, opération refusée ;
- registre JOIGNABLE mais entreprise inconnue (404) ou offre sans limite de
  membres exploitable → 403 NO_EXPLOITABLE_RIGHTS, aucun droit implicite ;
- limite de l'offre atteinte → 403 MEMBER_LIMIT_REACHED (comportement existant).

Les CONSULTATIONS ne passent pas par ensure_member_capacity et restent
fonctionnelles en dégradation (get_company_rights en mode non strict retourne
None sans exception).
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.permissions import RoleName
from app.models.tenant import Company, Invitation, Membership, User

logger = logging.getLogger(__name__)

ENTITLEMENTS_PATH = "/api/internal/v1/entitlements"
CACHE_TTL_SECONDS = 60.0
REQUEST_TIMEOUT_SECONDS = 5.0

# Plans Pro : limites fixes de places, propriétaire compris.
PLAN_MEMBER_LIMITS: dict[str, int] = {
    "pro_independant": 1,
    "pro_equipe": 10,
}

# Cache court (par compagnie) pour éviter un appel registre par requête.
# valeur : (timestamp monotone, droits ou None)
# Seules les RÉPONSES VALIDES (200 JSON objet, 404 compagnie inconnue) sont
# cachées : une indisponibilité (panne, JSON invalide, service non configuré)
# n'est JAMAIS cachée, pour ne pas figer un état dégradé.
_rights_cache: dict[str, tuple[float, dict | None]] = {}

# Transport httpx injectable (tests avec MockTransport) ; None = transport par défaut.
_transport: httpx.BaseTransport | None = None


class RegistryUnavailable(Exception):
    """Registre central non configuré, injoignable ou réponse techniquement invalide.

    Levée par get_company_rights en mode strict (opérations sensibles) : la
    politique fail-closed refuse alors l'opération avec une erreur 503 explicite.
    """


def _clear_rights_cache() -> None:
    """Vide le cache des droits (tests)."""
    _rights_cache.clear()


def get_company_rights(
    company_id: str,
    *,
    transport: httpx.BaseTransport | None = None,
    strict: bool = False,
) -> dict | None:
    """Interroge le registre central agent-btp pour les droits d'une compagnie Laz.

    Deux états clairement distingués :
    - registre JOIGNABLE : retourne le dictionnaire d'entitlements (200 JSON
      objet), ou None si la compagnie est inconnue du registre (404 — réponse
      valide, pas une panne) ;
    - registre INDISPONIBLE : service non configuré (AGENT_BTP_API_URL /
      ECOSYSTEM_API_KEY absents), erreur réseau/timeout, HTTP autre que 200/404
      (401, 503, 5xx…), JSON invalide ou payload non-objet → en mode strict
      lève RegistryUnavailable (fail-closed), sinon retourne None
      (dégradation fail-open des consultations).
    """
    settings = get_settings()
    base_url = settings.agent_btp_api_url.strip()
    api_key = settings.ecosystem_api_key.strip()

    def _unavailable(reason: str) -> None:
        logger.warning("Registre entitlements indisponible pour %s : %s", company_id, reason)
        if strict:
            raise RegistryUnavailable(reason)
        return None

    if not base_url or not api_key:
        return _unavailable("service non configuré (AGENT_BTP_API_URL/ECOSYSTEM_API_KEY absents)")

    now = time.monotonic()
    cached = _rights_cache.get(company_id)
    if cached is not None and now - cached[0] < CACHE_TTL_SECONDS:
        return cached[1]

    try:
        with httpx.Client(transport=transport or _transport, timeout=REQUEST_TIMEOUT_SECONDS) as client:
            response = client.get(
                f"{base_url}{ENTITLEMENTS_PATH}",
                params={"laz_company_id": company_id},
                headers={"X-Ecosystem-Key": api_key},
            )
    except httpx.HTTPError as exc:
        return _unavailable(f"erreur réseau : {exc}")

    if response.status_code == httpx.codes.NOT_FOUND:
        # Réponse valide : la compagnie est inconnue du registre (état « joignable »).
        rights = None
    elif response.status_code == httpx.codes.OK:
        try:
            payload = response.json()
        except ValueError:
            return _unavailable("réponse non-JSON")
        if not isinstance(payload, dict):
            return _unavailable("réponse inattendue (payload JSON non-objet)")
        rights = payload
    else:
        return _unavailable(f"HTTP {response.status_code}")

    _rights_cache[company_id] = (now, rights)
    return rights


def resolve_member_limit(rights: dict | None) -> int | None:
    """Résout le nombre maximal de places (propriétaire compris) pour des droits donnés.

    - pro_independant → 1 place au total (propriétaire compris, aucun membre supplémentaire)
    - pro_equipe      → 10 places au total (propriétaire compris)
    - laz_equipe      → max_users retourné par le registre
    - plan absent/inconnu, max_users invalide, droits None → None (aucune limite
      exploitable ; en opération sensible, ensure_member_capacity refuse alors
      avec 403 NO_EXPLOITABLE_RIGHTS).
    """
    if not rights:
        return None
    plan = rights.get("plan")
    if plan in PLAN_MEMBER_LIMITS:
        return PLAN_MEMBER_LIMITS[plan]
    if plan == "laz_equipe":
        max_users = rights.get("max_users")
        if isinstance(max_users, int) and not isinstance(max_users, bool) and max_users > 0:
            return max_users
        return None
    return None


def count_occupied_seats(db: Session, company_id: str) -> int:
    """Places occupées ou réservées dans l'entreprise.

    = propriétaire (toujours 1 place) + membres actifs supplémentaires
    + invitations au statut « pending » non expirées (places réservées).

    Anti double comptage : une invitation « pending » dont l'e-mail correspond
    à un membre DÉJÀ ACTIF de l'entreprise ne compte PAS (la place est déjà
    consommée par le membre actif ; l'invitation aurait dû quitter « pending »
    lors de l'activation — voir PATCH /companies/members/{id}). Les invitations
    expirées, révoquées, refusées ou acceptées ne comptent pas non plus.
    """
    memberships = db.scalars(select(Membership).where(Membership.company_id == company_id)).all()
    owner_seat = 1 if any(m.role == RoleName.OWNER.value for m in memberships) else 0
    active_members = sum(1 for m in memberships if m.is_active and m.role != RoleName.OWNER.value)

    # E-mails (normalisés) des membres actifs : une invitation pending qui les
    # vise est redondante avec la place déjà occupée par le membre actif.
    active_emails: set[str] = set()
    active_user_ids = [m.user_id for m in memberships if m.is_active]
    if active_user_ids:
        rows = db.execute(select(User.email).where(User.id.in_(active_user_ids))).all()
        active_emails = {email.strip().lower() for (email,) in rows if email}

    now = datetime.now(timezone.utc)
    pending = db.scalars(
        select(Invitation).where(
            Invitation.company_id == company_id,
            Invitation.status == "pending",
        )
    ).all()
    valid_invitations = sum(
        1
        for i in pending
        if i.expires_at.replace(tzinfo=timezone.utc) > now
        and i.email.strip().lower() not in active_emails
    )

    return owner_seat + active_members + valid_invitations


def ensure_member_capacity(db: Session, company_id: str, *, additional_seats: int = 1) -> None:
    """Valide la capacité de places avant une OPÉRATION SENSIBLE (fail-closed).

    À appeler dans la transaction avant toute création d'invitation ou
    activation effective d'un membre. Trois refus possibles, aucun dépassement
    possible :
    - 503 REGISTRY_UNAVAILABLE : registre non configuré, injoignable (réseau,
      timeout, 5xx, 503…) ou réponse techniquement invalide (JSON invalide) ;
    - 403 NO_EXPLOITABLE_RIGHTS : registre joignable mais entreprise inconnue
      (404) ou offre sans plan reconnu / sans limite de membres exploitable —
      aucun droit implicite n'est déduit ;
    - 403 MEMBER_LIMIT_REACHED : limite de l'offre atteinte (comportement
      existant préservé).

    additional_seats=0 est utilisé quand la place est DÉJÀ réservée par une
    invitation « pending » en cours de conversion en membre actif (activation
    d'un membre titulaire d'une invitation) : la place est alors convertie,
    pas consommée une seconde fois.

    La ligne « companies » est verrouillée (SELECT … FOR UPDATE, PostgreSQL) après
    résolution de la limite : les contrôles concurrents sur une même entreprise sont
    sérialisés, ce qui protège contre le contournement par créations simultanées
    d'invitations (pas de TOCTOU sur le compteur de places).
    """
    try:
        rights = get_company_rights(company_id, strict=True)
    except RegistryUnavailable as exc:
        raise AppError(
            "REGISTRY_UNAVAILABLE",
            "Registre central indisponible : opération temporairement refusée, réessayez.",
            status_code=503,
        ) from exc

    limit = resolve_member_limit(rights)
    if limit is None:
        raise AppError(
            "NO_EXPLOITABLE_RIGHTS",
            (
                "Aucun droit d'équipe exploitable pour votre entreprise dans le registre central "
                "(entreprise inconnue du registre ou offre sans limite de membres définie) : "
                "opération refusée."
            ),
            status_code=403,
        )

    db.scalar(select(Company).where(Company.id == company_id).with_for_update())

    occupied = count_occupied_seats(db, company_id)
    if occupied + additional_seats > limit:
        raise AppError(
            "MEMBER_LIMIT_REACHED",
            (
                f"Limite de places de votre offre atteinte : {occupied}/{limit} places occupées ou "
                "réservées (propriétaire, membres actifs, invitations en attente). Libérez une place "
                "(membre désactivé ou invitation expirée/révoquée) ou changez d'offre pour ajouter "
                "des collaborateurs."
            ),
            status_code=403,
        )
