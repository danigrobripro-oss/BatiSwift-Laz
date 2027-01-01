"""Tests de la limite de places Pro/Laz adossée au registre central agent-btp.

Couvre :
- le client entitlements (httpx mocké via MockTransport, cache court) en mode
  non strict (consultations, dégradation fail-open) et mode strict (opérations
  sensibles, fail-closed : RegistryUnavailable) ;
- la résolution de capacité (offres Solo sans plafond collectif, offres Équipe
  selon max_users renvoyé par le registre) ;
- le comptage des places occupées/réservées (propriétaire + membres actifs +
  invitations en attente non expirées, sans double comptage invitation/membre) ;
- la politique fail-closed sur les vrais chemins existants :
  POST /api/v1/companies/invitations (création) et PATCH /api/v1/companies/members/{id}
  (activation effective is_active=true) :
  * registre indisponible (non configuré, réseau, 503, JSON invalide) → 503
    REGISTRY_UNAVAILABLE, aucune modification partielle ;
  * registre joignable sans droit exploitable (404 ou réponse sans plan) → 403
    NO_EXPLOITABLE_RIGHTS ;
  * limite de l'offre atteinte → 403 MEMBER_LIMIT_REACHED ;
  * consultations (membres, invitations, entreprise) toujours fonctionnelles.

Cycle invitation → activation sans double comptage : une invitation pending
réserve 1 place ; l'activation du membre titulaire convertit l'invitation
(« accepted ») dans la même transaction — la place n'est comptée qu'une fois.

Aucune route d'acceptation d'invitation n'existe dans Laz à ce jour : la
conversion est branchée sur PATCH /companies/members/{id} is_active=true.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.security import create_access_token
from app.models.pro_integration import ProDelegatedToken
from app.models.tenant import Invitation, Membership, User
from app.services import entitlements
from app.services.entitlements import (
    count_occupied_seats,
    get_company_rights,
    get_subscription_access,
    resolve_member_limit,
)

# ---------------------------------------------------------------------------
# Fixtures & helpers
# ---------------------------------------------------------------------------


@pytest.fixture()
def registry(monkeypatch):
    """Registre agent-btp factice : env configurés + transport MockTransport injecté."""
    monkeypatch.setenv("AGENT_BTP_API_URL", "http://agent-btp.test")
    monkeypatch.setenv("ECOSYSTEM_API_KEY", "test-ecosystem-key")
    get_settings.cache_clear()
    entitlements._clear_rights_cache()

    state: dict = {"handler": None, "calls": []}

    def handler(request: httpx.Request) -> httpx.Response:
        state["calls"].append(request)
        if state["handler"] is None:
            return httpx.Response(503, json={"error": "handler non défini"})
        return state["handler"](request)

    monkeypatch.setattr(entitlements, "_transport", httpx.MockTransport(handler))
    yield state
    entitlements._clear_rights_cache()
    get_settings.cache_clear()


def set_plans(registry, plans: dict[str, dict | None]) -> None:
    """Programme le registre : company_id -> payload (None = 404 inconnu)."""

    def handler(request: httpx.Request) -> httpx.Response:
        company_id = request.url.params.get("laz_company_id", "")
        payload = plans.get(company_id)
        if payload is None:
            return httpx.Response(404, json={"error": "inconnu"})
        return httpx.Response(200, json=payload)

    registry["handler"] = handler


def register_owner(client, email: str) -> dict:
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Owner Test",
            "email": email,
            "password": "StrongPassword!2026",
            "company_name": f"Société {email}",
            "trade": "BTP",
            "language": "fr",
            "currency": "EUR",
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def auth_headers(auth: dict) -> dict:
    return {"Authorization": f"Bearer {auth['access_token']}"}


def company_id_of(auth: dict) -> str:
    return auth["active_membership"]["company_id"]


def add_member(db, company_id: str, email: str, role: str = "member", is_active: bool = True) -> Membership:
    user = User(email=email, full_name=email, password_hash="hash", is_active=True)
    db.add(user)
    db.flush()
    membership = Membership(
        company_id=company_id,
        user_id=user.id,
        role=role,
        hourly_rate=40,
        is_active=is_active,
    )
    db.add(membership)
    db.flush()
    return membership


def add_invitation(
    db,
    company_id: str,
    email: str,
    status: str = "pending",
    expires_at: datetime | None = None,
) -> Invitation:
    invitation = Invitation(
        company_id=company_id,
        email=email,
        full_name="",
        role="member",
        token_hash=uuid.uuid4().hex,
        status=status,
        expires_at=expires_at or (datetime.now(timezone.utc) + timedelta(days=7)),
    )
    db.add(invitation)
    db.flush()
    return invitation


def invite(client, headers: dict, email: str) -> httpx.Response:
    return client.post(
        "/api/v1/companies/invitations",
        headers=headers,
        json={"email": email, "full_name": "Invité", "role": "member"},
    )


# ---------------------------------------------------------------------------
# Client entitlements (unitaire, httpx MockTransport)
# ---------------------------------------------------------------------------


def test_rights_not_configured(monkeypatch):
    monkeypatch.delenv("AGENT_BTP_API_URL", raising=False)
    monkeypatch.delenv("ECOSYSTEM_API_KEY", raising=False)
    get_settings.cache_clear()
    entitlements._clear_rights_cache()
    try:
        assert get_company_rights("cmp_x") is None
    finally:
        get_settings.cache_clear()


def test_rights_request_contract(registry):
    set_plans(registry, {"cmp_1": {"plan": "pro_equipe", "max_users": 10}})
    rights = get_company_rights("cmp_1")
    assert rights == {"plan": "pro_equipe", "max_users": 10}

    request = registry["calls"][0]
    assert request.url.path == "/api/internal/v1/entitlements"
    assert request.url.params["laz_company_id"] == "cmp_1"
    assert request.headers["X-Ecosystem-Key"] == "test-ecosystem-key"


def test_rights_request_uses_verified_owner_identity(registry):
    set_plans(registry, {})
    rights = get_company_rights(
        "cmp_2",
        identity=("https://identity.example/", "auth0|owner-123"),
    )
    assert rights is None

    request = registry["calls"][0]
    assert request.url.params["auth0_issuer"] == "https://identity.example/"
    assert request.url.params["auth0_sub"] == "auth0|owner-123"
    assert "laz_company_id" not in request.url.params


def test_rights_404_unknown_company(registry):
    set_plans(registry, {})
    assert get_company_rights("cmp_inconnu") is None


@pytest.mark.parametrize("status_code", [401, 403, 500, 503])
def test_rights_http_errors_return_none(registry, status_code):
    registry["handler"] = lambda request: httpx.Response(status_code, json={"error": "err"})
    assert get_company_rights("cmp_1") is None


def test_rights_network_error_returns_none(registry):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connexion refusée", request=request)

    registry["handler"] = handler
    assert get_company_rights("cmp_1") is None


def test_rights_invalid_payload_returns_none(registry):
    registry["handler"] = lambda request: httpx.Response(200, content=b"pas du json")
    assert get_company_rights("cmp_1") is None

    registry["handler"] = lambda request: httpx.Response(200, json=["liste", "pas", "dict"])
    entitlements._clear_rights_cache()
    assert get_company_rights("cmp_1") is None


def test_rights_cache_avoids_repeat_calls(registry):
    set_plans(registry, {"cmp_1": {"plan": "pro_independant"}})
    assert get_company_rights("cmp_1") is not None
    assert get_company_rights("cmp_1") is not None
    assert len(registry["calls"]) == 1  # deuxième appel servi par le cache 60 s

    entitlements._clear_rights_cache()
    assert get_company_rights("cmp_1") is not None
    assert len(registry["calls"]) == 2

def test_rights_cache_separates_company_and_owner_identity(registry):
    registry["handler"] = lambda request: httpx.Response(
        200,
        json={
            "plan": "pro_equipe" if "auth0_sub" in request.url.params else "laz_solo",
            "max_users": 10 if "auth0_sub" in request.url.params else 1,
        },
    )

    company_rights = get_company_rights("cmp_linked")
    owner_rights = get_company_rights(
        "cmp_linked", identity=("https://identity.example/", "auth0|owner")
    )

    assert company_rights["plan"] == "laz_solo"
    assert owner_rights["plan"] == "pro_equipe"
    assert len(registry["calls"]) == 2


# ---------------------------------------------------------------------------
# Résolution de la limite par plan (unitaire)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "rights, expected",
    [
        ({"plan": "laz_solo", "max_users": 1}, None),
        ({"plan": "pro_independant"}, None),
        ({"plan": "pro_equipe"}, None),
        ({"plan": "laz_equipe", "max_users": 7}, 7),
        ({"plan": "laz_equipe"}, None),  # max_users absent
        ({"plan": "laz_equipe", "max_users": 0}, None),
        ({"plan": "laz_equipe", "max_users": "10"}, None),  # type invalide
        ({"plan": "offre_inconnue", "max_users": 5}, None),
        ({}, None),
        (None, None),
    ],
)
def test_resolve_member_limit(rights, expected):
    assert resolve_member_limit(rights) == expected


# ---------------------------------------------------------------------------
# Comptage des places occupées/réservées (unitaire, base de test)
# ---------------------------------------------------------------------------


def test_count_occupied_seats(db_session):
    company_id = "cmp_count"
    db_session.add(User(id="usr_owner", email="o@c.test", full_name="O", password_hash="h"))
    db_session.add(
        Membership(company_id=company_id, user_id="usr_owner", role="owner", hourly_rate=45, is_active=True)
    )
    add_member(db_session, company_id, "actif1@c.test", is_active=True)
    add_member(db_session, company_id, "actif2@c.test", is_active=True)
    add_member(db_session, company_id, "inactif@c.test", is_active=False)  # ne compte pas
    add_invitation(db_session, company_id, "pending1@c.test")  # compte
    add_invitation(db_session, company_id, "pending2@c.test")  # compte
    add_invitation(  # expirée : ne compte plus
        db_session,
        company_id,
        "expired@c.test",
        expires_at=datetime.now(timezone.utc) - timedelta(days=1),
    )
    add_invitation(db_session, company_id, "revoked@c.test", status="revoked")  # ne compte pas
    add_invitation(db_session, company_id, "accepted@c.test", status="accepted")  # ne compte pas
    db_session.commit()

    # 1 propriétaire + 2 actifs + 2 invitations en attente valides = 5
    assert count_occupied_seats(db_session, company_id) == 5


# ---------------------------------------------------------------------------
# Application de la limite sur les routes réelles
# ---------------------------------------------------------------------------


def test_solo_invites_do_not_have_a_collective_seat_limit(client, registry):
    set_plans(registry, {})  # rempli ci-dessous après enregistrement
    auth = register_owner(client, "owner-indigo@example.com")
    cid = company_id_of(auth)
    set_plans(registry, {cid: {"plan": "pro_independant", "laz_active": True, "pro_active": True}})
    headers = auth_headers(auth)

    # Solo n'a pas de plafond collectif ; l'invité devra avoir son propre droit.
    first = invite(client, headers, "second@example.com")
    second = invite(client, headers, "third@example.com")
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text

    # Les fonctions classiques restent utilisables (pas de blocage global).
    assert client.get("/api/v1/companies/members", headers=headers).status_code == 200


def test_solo_member_activation_does_not_consume_a_collective_seat(client, db_session, registry):
    auth = register_owner(client, "owner-indigo2@example.com")
    cid = company_id_of(auth)
    set_plans(registry, {cid: {"plan": "pro_independant", "laz_active": True, "pro_active": True}})
    headers = auth_headers(auth)

    membership = add_member(db_session, cid, "inactif@example.com", is_active=False)
    db_session.commit()

    # Solo n'a pas de quota d'équipe ; les droits personnels déterminent
    # séparément les permissions métier de ce membre.
    resp = client.patch(
        f"/api/v1/companies/members/{membership.id}",
        headers=headers,
        json={"is_active": True},
    )
    assert resp.status_code == 200, resp.text


def test_pro_equipe_limit_ten_total(client, db_session, registry):
    auth = register_owner(client, "owner-equipe@example.com")
    cid = company_id_of(auth)
    set_plans(registry, {cid: {"plan": "pro_equipe", "laz_active": True, "pro_active": True, "max_users": 10}})
    headers = auth_headers(auth)

    # 1 propriétaire + 8 membres actifs = 9 places occupées.
    for i in range(8):
        add_member(db_session, cid, f"m{i}@example.com")
    db_session.commit()

    # L'invitation suivante réserve la 10e place : acceptée.
    resp = invite(client, headers, "neuf@example.com")
    assert resp.status_code == 201, resp.text

    # Toutes les places sont désormais occupées ou réservées (10/10) : refus.
    resp = invite(client, headers, "dix@example.com")
    assert resp.status_code == 403, resp.text
    assert resp.json()["error"]["code"] == "MEMBER_LIMIT_REACHED"


def test_pro_equipe_expired_and_revoked_invitations_free_seats(client, db_session, registry):
    auth = register_owner(client, "owner-equipe2@example.com")
    cid = company_id_of(auth)
    set_plans(registry, {cid: {"plan": "pro_equipe", "laz_active": True, "max_users": 10}})
    headers = auth_headers(auth)

    # 1 propriétaire + 8 actifs = 9 places ; une invitation expirée et une révoquée
    # ne comptent plus : une nouvelle invitation tient dans la limite.
    for i in range(8):
        add_member(db_session, cid, f"m{i}@example.com")
    add_invitation(
        db_session,
        cid,
        "expired@example.com",
        expires_at=datetime.now(timezone.utc) - timedelta(days=1),
    )
    add_invitation(db_session, cid, "revoked@example.com", status="revoked")
    db_session.commit()

    resp = invite(client, headers, "valide@example.com")
    assert resp.status_code == 201, resp.text


def test_pro_equipe_member_activation_and_deactivation(client, db_session, registry):
    auth = register_owner(client, "owner-equipe3@example.com")
    cid = company_id_of(auth)
    set_plans(registry, {cid: {"plan": "pro_equipe", "laz_active": True, "max_users": 10}})
    headers = auth_headers(auth)

    # 1 propriétaire + 8 actifs + 1 invitation en attente = 10 places (limite).
    for i in range(8):
        add_member(db_session, cid, f"m{i}@example.com")
    add_invitation(db_session, cid, "pending@example.com")
    inactive = add_member(db_session, cid, "inactif@example.com", is_active=False)
    db_session.commit()

    # Activation au-delà de la limite : refusée.
    resp = client.patch(
        f"/api/v1/companies/members/{inactive.id}", headers=headers, json={"is_active": True}
    )
    assert resp.status_code == 403, resp.text

    # La désactivation libère une place : toujours autorisée, même à la limite.
    # (On désactive un membre actif non propriétaire — désactiver le propriétaire
    # révoquerait sa propre session, ce n'est pas le chemin testé ici.)
    other = (
        db_session.query(Membership)
        .filter_by(company_id=cid, is_active=True, role="member")
        .first()
    )
    assert other is not None
    resp = client.patch(
        f"/api/v1/companies/members/{other.id}", headers=headers, json={"is_active": False}
    )
    assert resp.status_code == 200, resp.text

    # La place libérée permet maintenant l'activation.
    resp = client.patch(
        f"/api/v1/companies/members/{inactive.id}", headers=headers, json={"is_active": True}
    )
    assert resp.status_code == 200, resp.text


def test_laz_equipe_uses_registry_max_users(client, db_session, registry):
    auth = register_owner(client, "owner-laz@example.com")
    cid = company_id_of(auth)
    set_plans(registry, {cid: {"plan": "laz_equipe", "laz_active": True, "max_users": 3}})
    headers = auth_headers(auth)

    # 1 propriétaire + 2 actifs = 3/3 : invitation refusée.
    add_member(db_session, cid, "a@example.com")
    add_member(db_session, cid, "b@example.com")
    db_session.commit()
    resp = invite(client, headers, "c@example.com")
    assert resp.status_code == 403, resp.text

    # Avec une place libre (2/3), l'invitation passe.
    other = register_owner(client, "owner-laz2@example.com")
    cid2 = company_id_of(other)
    set_plans(registry, {
        cid: {"plan": "laz_equipe", "laz_active": True, "max_users": 3},
        cid2: {"plan": "laz_equipe", "laz_active": True, "max_users": 3},
    })
    add_member(db_session, cid2, "a2@example.com")
    db_session.commit()
    resp = invite(client, auth_headers(other), "c2@example.com")
    assert resp.status_code == 201, resp.text


def test_sso_linked_company_owner_resolves_central_entitlement(
    client, db_session, registry, monkeypatch
):
    monkeypatch.setenv("OIDC_ISSUER", "https://identity.example/")
    get_settings.cache_clear()
    auth = register_owner(client, "owner-linked@example.com")
    owner = db_session.scalar(select(User).where(User.email == "owner-linked@example.com"))
    owner.ecosystem_subject = "auth0|owner-linked"
    db_session.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["auth0_issuer"] == "https://identity.example/"
        assert request.url.params["auth0_sub"] == "auth0|owner-linked"
        return httpx.Response(
            200,
            json={
                "plan": "laz_solo",
                "laz_active": True,
                "max_users": 1,
            },
        )

    registry["handler"] = handler
    response = invite(client, auth_headers(auth), "extra-member@example.com")

    assert response.status_code == 201
    assert len(registry["calls"]) == 1


@pytest.mark.parametrize("mode", ["unknown_company_404", "valid_response_no_plan"])
def test_sensitive_operations_refused_403_without_exploitable_rights(client, db_session, registry, mode):
    """Registre JOIGNABLE mais aucun droit exploitable → 403 (fail-closed).

    - company inconnue du registre (404) : aucun droit implicite ;
    - réponse 200 valide sans plan reconnu / sans limite exploitable : 403 aussi.
    Aucune invitation créée, aucun membre modifié (pas de modification partielle).
    """
    auth = register_owner(client, f"owner-{mode}@example.com")
    cid = company_id_of(auth)
    if mode == "unknown_company_404":
        set_plans(registry, {})  # 404 pour toute compagnie
    else:
        set_plans(registry, {cid: {"laz_active": False}})  # 200 sans plan reconnu
    headers = auth_headers(auth)

    # Création d'invitation refusée 403, AUCUNE invitation créée.
    resp = invite(client, headers, f"invite-{mode}@example.com")
    assert resp.status_code == 403, resp.text
    assert resp.json()["error"]["code"] == "NO_EXPLOITABLE_RIGHTS"
    assert db_session.scalars(select(Invitation).where(Invitation.company_id == cid)).all() == []

    # Activation refusée 403, membre toujours inactif.
    inactive = add_member(db_session, cid, f"inactif-{mode}@example.com", is_active=False)
    db_session.commit()
    resp = client.patch(
        f"/api/v1/companies/members/{inactive.id}", headers=headers, json={"is_active": True}
    )
    assert resp.status_code == 403, resp.text
    assert resp.json()["error"]["code"] == "NO_EXPLOITABLE_RIGHTS"
    db_session.expire_all()
    assert db_session.get(Membership, inactive.id).is_active is False


@pytest.mark.parametrize("mode", ["503", "network", "invalid_json", "not_configured"])
def test_sensitive_operations_refused_503_when_registry_unavailable(client, db_session, registry, monkeypatch, mode):
    """Registre INDISPONIBLE → 503 REGISTRY_UNAVAILABLE (fail-closed).

    Couvert : HTTP 503, erreur réseau, JSON invalide, service non configuré.
    Aucune invitation créée, aucun membre modifié ; les CONSULTATIONS
    (membres, invitations, entreprise courante) restent fonctionnelles.
    """
    if mode == "503":
        registry["handler"] = lambda request: httpx.Response(503, json={"error": "down"})
    elif mode == "network":
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("down", request=request)

        registry["handler"] = handler
    elif mode == "invalid_json":
        registry["handler"] = lambda request: httpx.Response(200, content=b"<html>pas json</html>")
    else:  # not_configured : variables d'environnement absentes
        monkeypatch.delenv("AGENT_BTP_API_URL", raising=False)
        monkeypatch.delenv("ECOSYSTEM_API_KEY", raising=False)
        get_settings.cache_clear()
        entitlements._clear_rights_cache()

    auth = register_owner(client, f"owner-{mode}@example.com")
    cid = company_id_of(auth)
    headers = auth_headers(auth)

    # Invitation refusée 503, AUCUNE invitation créée.
    resp = invite(client, headers, f"invite-{mode}@example.com")
    assert resp.status_code == 503, resp.text
    assert resp.json()["error"]["code"] == "REGISTRY_UNAVAILABLE"
    assert db_session.scalars(select(Invitation).where(Invitation.company_id == cid)).all() == []

    # Activation refusée 503, membre toujours inactif.
    inactive = add_member(db_session, cid, f"inactif-{mode}@example.com", is_active=False)
    db_session.commit()
    resp = client.patch(
        f"/api/v1/companies/members/{inactive.id}", headers=headers, json={"is_active": True}
    )
    assert resp.status_code == 503, resp.text
    assert resp.json()["error"]["code"] == "REGISTRY_UNAVAILABLE"
    db_session.expire_all()
    assert db_session.get(Membership, inactive.id).is_active is False

    # Les consultations ne dépendent pas de la vérification des droits :
    # elles restent fonctionnelles en dégradation.
    assert client.get("/api/v1/companies/members", headers=headers).status_code == 200
    assert client.get("/api/v1/companies/invitations", headers=headers).status_code == 200
    assert client.get("/api/v1/companies/current", headers=headers).status_code == 200
    me = client.get("/api/v1/auth/me", headers=headers)
    assert me.status_code == 200, me.text
    assert me.json()["subscription"]["status"] == "unknown"
    assert me.json()["subscription"]["registry_status"] == "unavailable"
    mutation = client.post(
        "/api/v1/contacts",
        headers=headers,
        json={"name": "Must remain blocked", "contact_type": "client"},
    )
    assert mutation.status_code == 503, mutation.text
    assert mutation.json()["error"]["code"] == "REGISTRY_UNAVAILABLE"


# ---------------------------------------------------------------------------
# Client entitlements en mode strict (opérations sensibles)
# ---------------------------------------------------------------------------


def test_get_company_rights_strict_raises_on_network_error(registry):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    registry["handler"] = handler
    with pytest.raises(entitlements.RegistryUnavailable):
        get_company_rights("cmp_1", strict=True)
    # Mode non strict (consultations) : dégradation fail-open, None sans exception.
    assert get_company_rights("cmp_1") is None


def test_get_company_rights_strict_404_is_valid_state(registry):
    """404 = registre joignable, compagnie inconnue : PAS une panne (pas d'exception)."""
    set_plans(registry, {})
    assert get_company_rights("cmp_inconnu", strict=True) is None


def test_get_company_rights_strict_not_configured(monkeypatch):
    monkeypatch.delenv("AGENT_BTP_API_URL", raising=False)
    monkeypatch.delenv("ECOSYSTEM_API_KEY", raising=False)
    get_settings.cache_clear()
    entitlements._clear_rights_cache()
    try:
        with pytest.raises(entitlements.RegistryUnavailable):
            get_company_rights("cmp_x", strict=True)
        assert get_company_rights("cmp_x") is None
    finally:
        get_settings.cache_clear()


def test_unavailable_state_is_not_cached(registry):
    """Une panne n'est jamais mise en cache : le prochain appel retente le registre."""
    registry["handler"] = lambda request: httpx.Response(503, json={"error": "down"})
    assert get_company_rights("cmp_1") is None
    set_plans(registry, {"cmp_1": {"plan": "pro_equipe"}})
    # Le registre est maintenant joignable : la réponse valide est retournée
    # (la panne 503 précédente n'a pas été cachée).
    assert get_company_rights("cmp_1") == {"plan": "pro_equipe"}


# ---------------------------------------------------------------------------
# POINT 3 : cycle invitation → activation sans double comptage
# ---------------------------------------------------------------------------


def test_count_occupied_seats_no_double_count_invitation_and_active_member(client, db_session, registry):
    """Invitation pending + membre actif avec le MÊME e-mail = UNE SEULE place."""
    auth = register_owner(client, "owner-dbl@example.com")
    cid = company_id_of(auth)
    set_plans(registry, {cid: {"plan": "laz_equipe", "laz_active": True, "max_users": 5}})

    add_invitation(db_session, cid, "dbl@example.com")
    add_member(db_session, cid, "dbl@example.com", is_active=True)
    db_session.commit()

    # Propriétaire (1) + membre actif (1) = 2 ; l'invitation pending redondante
    # ne compte pas (elle aurait fait 3 sans l'anti double comptage).
    assert count_occupied_seats(db_session, cid) == 2


def test_invitation_activation_cycle_no_double_counting(client, db_session, registry):
    """Cycle complet : invitation pending (1 place) → activation (toujours 1 place)
    → limite respectée (nouvelle invitation refusée, jamais de double comptage)."""
    auth = register_owner(client, "owner-cycle@example.com")
    cid = company_id_of(auth)
    set_plans(registry, {cid: {"plan": "laz_equipe", "laz_active": True, "max_users": 2}})
    headers = auth_headers(auth)

    # 1) Invitation pending : réserve 1 place (2/2 avec le propriétaire).
    resp = invite(client, headers, "cycle@example.com")
    assert resp.status_code == 201, resp.text
    invitation = db_session.scalars(select(Invitation).where(Invitation.company_id == cid)).one()
    assert invitation.status == "pending"
    assert count_occupied_seats(db_session, cid) == 2

    # 2) Le membre accepté existe (inactif) avec le MÊME e-mail : activation.
    # La place est déjà réservée par l'invitation : l'activation la convertit,
    # elle ne consomme pas de place nouvelle (sinon 2+1 > 2 → refus à tort).
    member = add_member(db_session, cid, "cycle@example.com", is_active=False)
    db_session.commit()
    resp = client.patch(
        f"/api/v1/companies/members/{member.id}", headers=headers, json={"is_active": True}
    )
    assert resp.status_code == 200, resp.text

    # L'invitation est transitionnée « accepted » dans la même transaction :
    # plus de double comptage, la place reste unique (propriétaire + membre).
    db_session.expire_all()
    invitation = db_session.get(Invitation, invitation.id)
    assert invitation.status == "accepted"
    assert count_occupied_seats(db_session, cid) == 2

    # 3) Limite respectée : une nouvelle invitation est refusée (2/2, jamais 3).
    resp = invite(client, headers, "autre@example.com")
    assert resp.status_code == 403, resp.text
    assert resp.json()["error"]["code"] == "MEMBER_LIMIT_REACHED"


@pytest.mark.parametrize(
    ("plan", "mode", "pro_active"),
    [
        ("pro_independant", "solo", True),
        ("pro_equipe", "team", True),
        ("laz_solo", "solo", False),
        ("laz_equipe", "team", False),
    ],
)
def test_auth_me_resolves_all_four_central_plans(client, registry, plan, mode, pro_active):
    auth = register_owner(client, f"plan-{plan}@example.com")
    cid = company_id_of(auth)
    set_plans(
        registry,
        {
            cid: {
                "plan": plan,
                "laz_active": True,
                "pro_active": pro_active,
                "max_users": 10 if mode == "team" else None,
            }
        },
    )

    response = client.get("/api/v1/auth/me", headers=auth_headers(auth))
    assert response.status_code == 200, response.text
    subscription = response.json()["subscription"]
    assert subscription["status"] == "active"
    assert subscription["registry_status"] == "available"
    assert subscription["plan"] == plan
    assert subscription["mode"] == mode
    assert subscription["laz_active"] is True
    assert subscription["pro_active"] is pro_active


@pytest.mark.parametrize("expired", [False, True])
def test_inactive_or_expired_subscription_is_read_only(client, registry, expired):
    auth = register_owner(client, f"inactive-{expired}@example.com")
    cid = company_id_of(auth)
    if expired:
        set_plans(
            registry,
            {cid: {"plan": "laz_solo", "laz_active": False, "pro_active": False, "status": "expired"}},
        )
    else:
        set_plans(registry, {})

    headers = auth_headers(auth)
    me = client.get("/api/v1/auth/me", headers=headers)
    assert me.status_code == 200, me.text
    assert me.json()["subscription"]["laz_active"] is False
    assert me.json()["subscription"]["registry_status"] == "available"
    assert client.get("/api/v1/contacts", headers=headers).status_code == 200

    mutation = client.post(
        "/api/v1/contacts",
        headers=headers,
        json={"name": "Must remain read-only", "contact_type": "client"},
    )
    assert mutation.status_code == 403, mutation.text
    assert mutation.json()["error"]["code"] == "SUBSCRIPTION_REQUIRED"

    sync = client.post(
        "/api/v1/sync/push",
        headers=headers,
        json={
            "operations": [
                {
                    "client_op_id": f"inactive-{expired}",
                    "entity_type": "contact",
                    "entity_id": "local-contact",
                    "action": "create",
                    "payload": {"name": "Must remain read-only"},
                }
            ]
        },
    )
    assert sync.status_code == 403, sync.text
    assert sync.json()["error"]["code"] == "SUBSCRIPTION_REQUIRED"


def test_laz_only_subscription_cannot_authorize_pro(client, db_session, registry):
    auth = register_owner(client, "laz-only-pro-denied@example.com")
    cid = company_id_of(auth)
    set_plans(registry, {cid: {"plan": "laz_solo", "laz_active": True, "pro_active": False}})

    response = client.post(
        "/api/v1/integrations/pro/authorize",
        headers=auth_headers(auth),
        json={"pro_client_id": "batiswift-pro", "scopes": ["dashboard:read"]},
    )
    assert response.status_code == 403, response.text
    assert response.json()["error"]["code"] == "PRO_SUBSCRIPTION_REQUIRED"

    raw_token = "delegated-under-laz-only-plan"
    db_session.add(
        ProDelegatedToken(
            company_id=cid,
            user_id=auth["user"]["id"],
            pro_client_id="batiswift-pro",
            token_hash=hashlib.sha256(raw_token.encode("utf-8")).hexdigest(),
            scopes=json.dumps(["contacts:read"]),
            revoked=False,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
    )
    db_session.commit()
    delegated_read = client.get(
        "/api/v1/contacts",
        headers={"Authorization": f"Bearer {raw_token}"},
    )
    assert delegated_read.status_code == 403, delegated_read.text
    assert delegated_read.json()["error"]["code"] == "PRO_SUBSCRIPTION_REQUIRED"


def test_subscription_change_is_reflected_after_entitlement_cache_ttl(
    client, registry, monkeypatch
):
    monkeypatch.delenv("OIDC_ISSUER", raising=False)
    get_settings.cache_clear()
    auth = register_owner(client, "subscription-transition@example.com")
    rights = {"plan": "pro_independant", "laz_active": True, "pro_active": True}
    registry["handler"] = lambda request: httpx.Response(200, json=rights)
    clock = [1000.0]
    monkeypatch.setattr(entitlements.time, "monotonic", lambda: clock[0])
    headers = auth_headers(auth)

    active = client.get("/api/v1/auth/me", headers=headers)
    assert active.json()["subscription"]["laz_active"] is True
    rights["laz_active"] = False
    rights["pro_active"] = False

    within_cache = client.get("/api/v1/auth/me", headers=headers)
    assert within_cache.json()["subscription"]["laz_active"] is True
    clock[0] += entitlements.CACHE_TTL_SECONDS + 1
    after_cache = client.get("/api/v1/auth/me", headers=headers)
    assert after_cache.json()["subscription"]["laz_active"] is False
    assert after_cache.json()["subscription"]["pro_active"] is False

@pytest.mark.parametrize(
    ("personal_rights", "expected_active"),
    [
        (None, False),
        ({"plan": "laz_solo", "laz_active": True}, True),
    ],
)
def test_solo_invited_member_needs_personal_subscription(
    client, db_session, registry, monkeypatch, personal_rights, expected_active
):
    monkeypatch.setenv("OIDC_ISSUER", "https://identity.example/")
    get_settings.cache_clear()
    auth = register_owner(client, f"solo-owner-{expected_active}@example.com")
    cid = company_id_of(auth)
    membership = add_member(
        db_session, cid, f"solo-guest-{expected_active}@example.com", role="manager"
    )
    guest = db_session.get(User, membership.user_id)
    guest.ecosystem_subject = f"auth0|solo-guest-{expected_active}"
    db_session.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        if "auth0_sub" in request.url.params:
            if personal_rights is None:
                return httpx.Response(404, json={"error": "no personal subscription"})
            return httpx.Response(200, json=personal_rights)
        return httpx.Response(
            200,
            json={"plan": "laz_solo", "laz_active": True, "pro_active": False},
        )

    registry["handler"] = handler
    access = get_subscription_access(db_session, cid, guest, membership.role)
    assert access["laz_active"] is expected_active
    assert access["source"] == "user"
    token = create_access_token(guest.id, cid, membership.role)
    mutation = client.post(
        "/api/v1/contacts",
        headers={"Authorization": f"Bearer {token}"},
        json={"name": "Solo guest access", "contact_type": "client"},
    )
    if not expected_active:
        with pytest.raises(AppError) as exc_info:
            entitlements.ensure_laz_subscription(db_session, cid, guest, membership.role)
        assert exc_info.value.detail["code"] == "SUBSCRIPTION_REQUIRED"
        assert mutation.status_code == 403
        assert mutation.json()["error"]["code"] == "SUBSCRIPTION_REQUIRED"
    else:
        assert mutation.status_code == 201, mutation.text


def test_team_member_inherits_active_team_entitlement(client, db_session, registry):
    auth = register_owner(client, "team-owner-inherited@example.com")
    cid = company_id_of(auth)
    membership = add_member(db_session, cid, "team-member-inherited@example.com", role="manager")
    member = db_session.get(User, membership.user_id)
    set_plans(registry, {
        cid: {
            "plan": "laz_equipe",
            "laz_active": True,
            "max_users": 6,
            "sources": [{
                "source_type": "team",
                "plan_code": "laz_equipe",
                "grants_pro": False,
                "grants_laz": True,
                "team_name": "Entreprise de test",
            }],
        },
    })

    access = get_subscription_access(db_session, cid, member, membership.role)
    assert access["laz_active"] is True
    assert access["pro_active"] is False
    assert access["mode"] == "team"
    assert access["max_users"] == 6
    assert access["source"] == "team"
    assert access["entitlement_sources"][0]["source_type"] == "team"
    token = create_access_token(member.id, cid, membership.role)
    me = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert me.status_code == 200
    assert me.json()["subscription"]["entitlement_sources"][0]["plan_code"] == "laz_equipe"
    mutation = client.post(
        "/api/v1/contacts",
        headers={"Authorization": f"Bearer {token}"},
        json={"name": "Team member access", "contact_type": "client"},
    )
    assert mutation.status_code == 201, mutation.text


def test_removed_team_member_cannot_use_an_old_access_token(client, db_session):
    auth = register_owner(client, "team-owner-removed@example.com")
    cid = company_id_of(auth)
    membership = add_member(db_session, cid, "team-member-removed@example.com", is_active=False)
    member = db_session.get(User, membership.user_id)
    token = create_access_token(member.id, cid, membership.role)

    response = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401, response.text
