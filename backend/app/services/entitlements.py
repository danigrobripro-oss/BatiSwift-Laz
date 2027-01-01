"""Droits de l'entreprise Laz adossés au registre central d'abonnements agent-btp.

Contrat d'API (implémenté côté agent-btp) :
    GET {AGENT_BTP_API_URL}/api/internal/v1/entitlements
    Paramètres : auth0_issuer/auth0_sub du propriétaire lié par SSO, ou
                 laz_company_id pour les connexions déléguées existantes.
    Header : X-Ecosystem-Key: <ECOSYSTEM_API_KEY>
    Réponse : {pro_active, laz_active, plan, max_users, current_period_end, ...}
              ou 404 si la compagnie est inconnue du registre.

Politique fail-closed pour les OPÉRATIONS SENSIBLES (création d'invitation,
activation de membre) via ensure_member_capacity :
- registre INDISPONIBLE (non configuré, erreur réseau/timeout, HTTP 5xx/503/
  autre, JSON invalide) → 503 REGISTRY_UNAVAILABLE, opération refusée ;
- registre JOIGNABLE mais entreprise inconnue (404) ou offre Équipe sans
  limite de sièges exploitable → 403 NO_EXPLOITABLE_RIGHTS, aucun droit implicite ;
- les offres Solo n'ont pas de plafond collectif ; chaque invité est vérifié
  individuellement lors de ses opérations métier ;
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

SOLO_PLANS = {"laz_solo", "pro_independant"}
TEAM_PLANS = {"laz_equipe", "pro_equipe"}
PRO_PLANS = {"pro_independant", "pro_equipe"}
KNOWN_PLANS = SOLO_PLANS | TEAM_PLANS

# Cache court (par compagnie) pour éviter un appel registre par requête.
# valeur : (timestamp monotone, droits ou None)
# Seules les RÉPONSES VALIDES (200 JSON objet, 404 compagnie inconnue) sont
# cachées : une indisponibilité (panne, JSON invalide, service non configuré)
# n'est JAMAIS cachée, pour ne pas figer un état dégradé.
_rights_cache: dict[tuple[str, ...], tuple[float, dict | None]] = {}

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
    identity: tuple[str, str] | None = None,
    transport: httpx.BaseTransport | None = None,
    strict: bool = False,
) -> dict | None:
    """Interroge le registre central agent-btp pour les droits d'une compagnie Laz.

    Pour une entreprise liée au SSO, l'identité OIDC du propriétaire Laz
    résout directement l'artisan central ; les connexions déléguées historiques
    continuent d'utiliser laz_company_id. Deux états sont distingués :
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

    cache_key = ("identity", *identity) if identity else ("company", company_id)
    now = time.monotonic()
    cached = _rights_cache.get(cache_key)
    if cached is not None and now - cached[0] < CACHE_TTL_SECONDS:
        return cached[1]

    try:
        with httpx.Client(transport=transport or _transport, timeout=REQUEST_TIMEOUT_SECONDS) as client:
            params = (
                {"auth0_issuer": identity[0], "auth0_sub": identity[1]}
                if identity
                else {"laz_company_id": company_id}
            )
            response = client.get(
                f"{base_url}{ENTITLEMENTS_PATH}",
                params=params,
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

    _rights_cache[cache_key] = (now, rights)
    return rights


def resolve_member_limit(rights: dict | None) -> int | None:
    """Résout la capacité d'une offre Équipe depuis le registre central.

    Les offres Solo n'ont pas de sièges collectifs : les invitations restent
    possibles et chaque invité est autorisé individuellement. Les limites
    Équipe sont exclusivement celles renvoyées par Agent BTP.
    """
    if not rights:
        return None
    plan = rights.get("plan")
    if plan in SOLO_PLANS:
        return None
    if plan in TEAM_PLANS:
        max_users = rights.get("max_users")
        if isinstance(max_users, int) and not isinstance(max_users, bool) and max_users > 0:
            return max_users
        return None
    return None


def _company_owner_identity(db: Session, company_id: str) -> tuple[str, str] | None:
    """Return the verified central identity linked to this Laz company's owner."""
    settings = get_settings()
    issuer = settings.oidc_issuer.strip()
    if not issuer:
        return None
    subject = db.scalar(
        select(User.ecosystem_subject)
        .join(Membership, Membership.user_id == User.id)
        .where(
            Membership.company_id == company_id,
            Membership.role == RoleName.OWNER.value,
            Membership.is_active.is_(True),
            User.is_active.is_(True),
            User.ecosystem_subject.is_not(None),
        )
    )
    return (issuer, subject) if subject else None


def get_company_entitlements(
    db: Session,
    company_id: str,
    *,
    strict: bool = False,
) -> dict | None:
    """Résout les droits du propriétaire via son identité SSO ou le lien historique."""
    return get_company_rights(
        company_id,
        identity=_company_owner_identity(db, company_id),
        strict=strict,
    )


def _access_summary(rights: dict | None, *, source: str) -> dict[str, object]:
    plan = rights.get("plan") if isinstance(rights, dict) else None
    plan = plan if isinstance(plan, str) and plan in KNOWN_PLANS else None
    laz_active = bool(plan and rights.get("laz_active") is True) if rights else False
    pro_active = bool(
        laz_active and plan in PRO_PLANS and rights.get("pro_active") is True
    ) if rights else False
    return {
        "status": "active" if laz_active else "inactive",
        "registry_status": "available",
        "plan": plan,
        "mode": "team" if plan in TEAM_PLANS else "solo" if plan in SOLO_PLANS else None,
        "laz_active": laz_active,
        "pro_active": pro_active,
        "max_users": resolve_member_limit(rights) if plan in TEAM_PLANS else None,
        "current_period_end": rights.get("current_period_end") if rights else None,
        "cancel_at_period_end": bool(rights.get("cancel_at_period_end", False)) if rights else False,
        "source": source,
        "entitlement_sources": extract_entitlement_sources(rights),
    }


def get_subscription_access(
    db: Session,
    company_id: str,
    user: User,
    membership_role: str,
    *,
    strict: bool = False,
) -> dict[str, object]:
    """Resolve les droits actifs du propriétaire/équipe ou les droits personnels d'un invité.

    Les sièges d'une offre Équipe couvrent les membres actifs de l'entreprise.
    Une offre Solo ne propage aucun droit payant aux invités : leur propre
    identité SSO doit avoir un abonnement Laz actif.
    """
    company_error: RegistryUnavailable | None = None
    try:
        company_rights = get_company_entitlements(db, company_id, strict=True)
    except RegistryUnavailable as exc:
        company_rights = None
        company_error = exc

    company_access = _access_summary(company_rights, source="company")
    if membership_role == RoleName.OWNER.value:
        if company_error is not None:
            if strict:
                raise company_error
            return _unavailable_access()
        return company_access

    if company_access["laz_active"] and company_access["plan"] in TEAM_PLANS:
        company_access["source"] = "team"
        return company_access

    settings = get_settings()
    issuer = settings.oidc_issuer.strip()
    subject = (user.ecosystem_subject or "").strip()
    user_error: RegistryUnavailable | None = None
    user_rights = None
    if issuer and subject:
        try:
            user_rights = get_company_rights(
                company_id,
                identity=(issuer, subject),
                strict=True,
            )
        except RegistryUnavailable as exc:
            user_error = exc

    user_access = _access_summary(user_rights, source="user")
    if user_access["laz_active"]:
        return user_access

    error = company_error or user_error
    if error is not None:
        if strict:
            raise error
        return _unavailable_access()
    return user_access if issuer and subject else company_access


def _unavailable_access() -> dict[str, object]:
    return {
        "status": "unknown",
        "registry_status": "unavailable",
        "plan": None,
        "mode": None,
        "laz_active": False,
        "pro_active": False,
        "max_users": None,
        "current_period_end": None,
        "cancel_at_period_end": False,
        "source": None,
        "entitlement_sources": [],
    }


def ensure_laz_subscription(
    db: Session,
    company_id: str,
    user: User,
    membership_role: str,
) -> dict[str, object]:
    try:
        access = get_subscription_access(
            db, company_id, user, membership_role, strict=True
        )
    except RegistryUnavailable as exc:
        raise AppError(
            "REGISTRY_UNAVAILABLE",
            "Registre central indisponible : opération temporairement refusée, réessayez.",
            status_code=503,
        ) from exc
    if not access["laz_active"]:
        raise AppError(
            "SUBSCRIPTION_REQUIRED",
            "Un abonnement Laz actif est requis pour effectuer cette opération.",
            status_code=403,
        )
    return access


def ensure_pro_subscription(
    db: Session,
    company_id: str,
    user: User,
    membership_role: str,
) -> dict[str, object]:
    access = ensure_laz_subscription(db, company_id, user, membership_role)
    if not access["pro_active"]:
        raise AppError(
            "PRO_SUBSCRIPTION_REQUIRED",
            "Un abonnement BâtiSwift Pro actif est requis pour cette délégation.",
            status_code=403,
        )
    return access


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
        rights = get_company_entitlements(db, company_id, strict=True)
    except RegistryUnavailable as exc:
        raise AppError(
            "REGISTRY_UNAVAILABLE",
            "Registre central indisponible : opération temporairement refusée, réessayez.",
            status_code=503,
        ) from exc

    access = _access_summary(rights, source="company")
    if access["plan"] not in KNOWN_PLANS:
        raise AppError(
            "NO_EXPLOITABLE_RIGHTS",
            (
                "Aucun droit d'équipe exploitable pour votre entreprise dans le registre central "
                "(entreprise inconnue du registre ou offre sans limite de membres définie) : "
                "opération refusée."
            ),
            status_code=403,
        )
    if not access["laz_active"]:
        raise AppError(
            "SUBSCRIPTION_REQUIRED",
            "Un abonnement Laz actif est requis pour inviter ou activer un collaborateur.",
            status_code=403,
        )
    if access["plan"] in SOLO_PLANS:
        return

    limit = resolve_member_limit(rights)
    if limit is None:
        raise AppError(
            "NO_EXPLOITABLE_RIGHTS",
            "La limite de places de l'offre Équipe est absente ou invalide dans le registre central.",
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


def extract_entitlement_sources(rights: dict | None) -> list[dict]:
    """Lit les sources de droits (personnel vs equipe) du contrat central v2.0.

    Compatible avec l'ancien format v1.0 (retourne une liste vide si absent).
    Ne remplace ni n'invente aucun droit : agent-btp reste la source unique.
    """
    if not isinstance(rights, dict):
        return []
    sources = rights.get("sources")
    return [s for s in sources if isinstance(s, dict)] if isinstance(sources, list) else []
