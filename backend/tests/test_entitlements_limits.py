"""Tests de la limite de places Pro/Laz adossée au registre central agent-btp.

Couvre :
- le client entitlements (httpx mocké via MockTransport, cache court) en mode
  non strict (consultations, dégradation fail-open) et mode strict (opérations
  sensibles, fail-closed : RegistryUnavailable) ;
- la résolution de la limite par plan (pro_independant → 1, pro_equipe → 10,
  laz_equipe → max_users) ;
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

import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.models.tenant import Invitation, Membership, User
from app.services import entitlements
from app.services.entitlements import (
    count_occupied_seats,
    get_company_rights,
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


# ---------------------------------------------------------------------------
# Résolution de la limite par plan (unitaire)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "rights, expected",
    [
        ({"plan": "pro_independant"}, 1),
        ({"plan": "pro_equipe"}, 10),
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


def test_pro_independant_invitation_refused(client, registry):
    set_plans(registry, {})  # rempli ci-dessous après enregistrement
    auth = register_owner(client, "owner-indigo@example.com")
    cid = company_id_of(auth)
    set_plans(registry, {cid: {"plan": "pro_independant", "pro_active": True, "max_users": 1}})
    headers = auth_headers(auth)

    # Le propriétaire occupe l'unique place : aucune invitation possible.
    resp = invite(client, headers, "second@example.com")
    assert resp.status_code == 403, resp.text
    assert resp.json()["error"]["code"] == "MEMBER_LIMIT_REACHED"

    # Les fonctions classiques restent utilisables (pas de blocage global).
    assert client.get("/api/v1/companies/members", headers=headers).status_code == 200


def test_pro_independant_member_activation_refused(client, db_session, registry):
    auth = register_owner(client, "owner-indigo2@example.com")
    cid = company_id_of(auth)
    set_plans(registry, {cid: {"plan": "pro_independant"}})
    headers = auth_headers(auth)

    membership = add_member(db_session, cid, "inactif@example.com", is_active=False)
    db_session.commit()

    # Réactiver un membre consommerait une 2e place : refusé.
    resp = client.patch(
        f"/api/v1/companies/members/{membership.id}",
        headers=headers,
        json={"is_active": True},
    )
    assert resp.status_code == 403, resp.text
    assert resp.json()["error"]["code"] == "MEMBER_LIMIT_REACHED"


def test_pro_equipe_limit_ten_total(client, db_session, registry):
    auth = register_owner(client, "owner-equipe@example.com")
    cid = company_id_of(auth)
    set_plans(registry, {cid: {"plan": "pro_equipe", "pro_active": True}})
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
    set_plans(registry, {cid: {"plan": "pro_equipe"}})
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
    set_plans(registry, {cid: {"plan": "pro_equipe"}})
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
    set_plans(registry, {cid: {"plan": "laz_equipe", "max_users": 3}, cid2: {"plan": "laz_equipe", "max_users": 3}})
    add_member(db_session, cid2, "a2@example.com")
    db_session.commit()
    resp = invite(client, auth_headers(other), "c2@example.com")
    assert resp.status_code == 201, resp.text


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
    set_plans(registry, {cid: {"plan": "laz_equipe", "max_users": 5}})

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
    set_plans(registry, {cid: {"plan": "laz_equipe", "max_users": 2}})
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
