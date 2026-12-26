"""Tests Lot E : synchro Marketplace→Laz dans Laz (dé-dup, isolation, champs origine).

Utilise les fixtures pytest de conftest.py (SQLite en mémoire).
Couvre :
- création + lien MarketplaceLeadLink
- seconde synchro → mise à jour sans doublon
- isolation company_id (un autre company ne voit pas le lien)
- champs d'origine (source, marketplace_lead_id) stockés
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.db.base import Base
from app.db.session import get_db
from app.models.tenant import Company, User, Membership
from app.models.crm import Contact
from app.models.pro_integration import (
    ProDelegatedToken,
    MarketplaceLeadLink,
)


def _hash_token(raw: str) -> str:
    import hashlib
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _create_user_and_company(db, suffix=""):
    company = Company(
        id=f"cmp_test{suffix}",
        name=f"Entreprise Test{suffix}",
        trade="BTP",
        email=f"test{suffix}@example.com",
    )
    db.add(company)
    db.flush()
    user = User(
        id=f"usr_test{suffix}",
        email=f"test{suffix}@example.com",
        full_name=f"Test User{suffix}",
        password_hash="hash",
        is_active=True,
    )
    db.add(user)
    db.flush()
    membership = Membership(
        id=f"mbr_test{suffix}",
        company_id=company.id,
        user_id=user.id,
        role="owner",
        hourly_rate=45,
        is_active=True,
    )
    db.add(membership)
    db.commit()
    return company, user


def _create_delegated_token(db, company_id, user_id, scopes, raw_token="delegated-token-test"):
    token = ProDelegatedToken(
        company_id=company_id,
        user_id=user_id,
        pro_client_id="batiswift-pro",
        token_hash=_hash_token(raw_token),
        scopes=json.dumps(scopes),
        revoked=False,
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
    )
    db.add(token)
    db.commit()
    return raw_token


def test_marketplace_lead_sync_creates_contact_and_link(db_session, client):
    """Première synchro : contact créé + lien MarketplaceLeadLink créé."""
    company, user = _create_user_and_company(db_session, suffix="_l1")
    raw_token = _create_delegated_token(
        db_session, company.id, user.id, ["contacts:write", "contacts:read"]
    )

    response = client.post(
        "/api/v1/contacts",
        headers={"Authorization": f"Bearer {raw_token}"},
        json={
            "name": "Jean Dupont",
            "phone": "0612345678",
            "address": "Paris",
            "source": "marketplace",
            "marketplace_lead_id": "lead-123",
            "notes": "Lead Marketplace | Ville : Paris",
        },
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["name"] == "Jean Dupont"
    assert data["source"] == "marketplace"
    assert data["marketplace_lead_id"] == "lead-123"

    # Vérifier le lien en base
    link = (
        db_session.query(MarketplaceLeadLink)
        .filter_by(
            company_id=company.id,
            marketplace_lead_id="lead-123",
        )
        .one_or_none()
    )
    assert link is not None
    assert link.contact_id == data["id"]


def test_marketplace_lead_sync_second_sync_updates_without_duplicate(db_session, client):
    """Seconde synchro avec le même lead : mise à jour sans doublon."""
    company, user = _create_user_and_company(db_session, suffix="_l2")
    raw_token = _create_delegated_token(
        db_session, company.id, user.id, ["contacts:write", "contacts:read"]
    )

    # Première synchro
    response1 = client.post(
        "/api/v1/contacts",
        headers={"Authorization": f"Bearer {raw_token}"},
        json={
            "name": "Jean Dupont",
            "phone": "0612345678",
            "source": "marketplace",
            "marketplace_lead_id": "lead-456",
        },
    )
    assert response1.status_code == 201
    contact_id_1 = response1.json()["id"]

    # Seconde synchro avec les mêmes données (ou mises à jour)
    response2 = client.post(
        "/api/v1/contacts",
        headers={"Authorization": f"Bearer {raw_token}"},
        json={
            "name": "Jean Dupont Mis à jour",
            "phone": "0698765432",
            "source": "marketplace",
            "marketplace_lead_id": "lead-456",
        },
    )
    assert response2.status_code in (200, 201)
    contact_id_2 = response2.json()["id"]

    # Pas de doublon : le même contact_id est retourné
    assert contact_id_1 == contact_id_2
    assert response2.json()["name"] == "Jean Dupont Mis à jour"
    assert response2.json()["phone"] == "0698765432"

    # Un seul contact en base pour ce lead
    contacts = db_session.query(Contact).filter_by(
        company_id=company.id,
        marketplace_lead_id="lead-456",
    ).all()
    assert len(contacts) == 1

    # Un seul lien en base
    links = db_session.query(MarketplaceLeadLink).filter_by(
        company_id=company.id,
        marketplace_lead_id="lead-456",
    ).all()
    assert len(links) == 1


def test_marketplace_lead_sync_company_isolation(db_session, client):
    """Isolation company_id : un autre company ne voit pas le lien."""
    company1, user1 = _create_user_and_company(db_session, suffix="_iso1")
    company2, user2 = _create_user_and_company(db_session, suffix="_iso2")
    raw_token1 = _create_delegated_token(
        db_session, company1.id, user1.id, ["contacts:write", "contacts:read"], "token-iso1"
    )
    raw_token2 = _create_delegated_token(
        db_session, company2.id, user2.id, ["contacts:write", "contacts:read"], "token-iso2"
    )

    # Company1 crée un contact avec un lead
    response1 = client.post(
        "/api/v1/contacts",
        headers={"Authorization": f"Bearer {raw_token1}"},
        json={
            "name": "Contact Company1",
            "source": "marketplace",
            "marketplace_lead_id": "lead-shared",
        },
    )
    assert response1.status_code == 201

    # Company2 synchronise le MÊME lead : doit créer SON PROPRE contact (pas de doublon cross-company)
    response2 = client.post(
        "/api/v1/contacts",
        headers={"Authorization": f"Bearer {raw_token2}"},
        json={
            "name": "Contact Company2",
            "source": "marketplace",
            "marketplace_lead_id": "lead-shared",
        },
    )
    assert response2.status_code == 201

    # Les deux contacts sont distincts (isolation company_id)
    assert response1.json()["id"] != response2.json()["id"]

    # Chaque company a son propre lien
    link1 = db_session.query(MarketplaceLeadLink).filter_by(
        company_id=company1.id,
        marketplace_lead_id="lead-shared",
    ).first()
    link2 = db_session.query(MarketplaceLeadLink).filter_by(
        company_id=company2.id,
        marketplace_lead_id="lead-shared",
    ).first()
    assert link1 is not None
    assert link2 is not None
    assert link1.contact_id != link2.contact_id


def test_marketplace_lead_sync_origin_fields_stored(db_session, client):
    """Champs d'origine (source, marketplace_lead_id) bien stockés."""
    company, user = _create_user_and_company(db_session, suffix="_orig")
    raw_token = _create_delegated_token(
        db_session, company.id, user.id, ["contacts:write", "contacts:read"]
    )

    response = client.post(
        "/api/v1/contacts",
        headers={"Authorization": f"Bearer {raw_token}"},
        json={
            "name": "Marie Martin",
            "source": "marketplace",
            "marketplace_lead_id": "lead-789",
            "phone": "0611223344",
        },
    )
    assert response.status_code == 201
    data = response.json()
    assert data["source"] == "marketplace"
    assert data["marketplace_lead_id"] == "lead-789"

    # Vérifier en base aussi
    contact = db_session.get(Contact, data["id"])
    assert contact.source == "marketplace"
    assert contact.marketplace_lead_id == "lead-789"


def test_marketplace_lead_sync_non_delegated_token_ignores_dedup(db_session, client):
    """Un jeton utilisateur standard (non délégué) ne déclenche pas la dé-dup."""
    import jwt
    from app.core.config import get_settings

    company, user = _create_user_and_company(db_session, suffix="_std")
    settings = get_settings()
    payload = {
        "sub": user.id,
        "cid": company.id,
        "role": "owner",
        "type": "access",
        "iat": int(datetime.now(timezone.utc).timestamp()),
        "exp": int((datetime.now(timezone.utc) + timedelta(minutes=30)).timestamp()),
    }
    user_token = jwt.encode(payload, settings.jwt_secret_key, algorithm="HS256")

    # Premier contact avec marketplace_lead_id via jeton utilisateur
    response1 = client.post(
        "/api/v1/contacts",
        headers={"Authorization": f"Bearer {user_token}"},
        json={
            "name": "Contact Standard 1",
            "source": "marketplace",
            "marketplace_lead_id": "lead-std",
        },
    )
    assert response1.status_code == 201

    # Deuxième contact avec le MÊME lead via jeton utilisateur :
    # la dé-dup ne s'applique PAS (pas un jeton délégué Pro)
    response2 = client.post(
        "/api/v1/contacts",
        headers={"Authorization": f"Bearer {user_token}"},
        json={
            "name": "Contact Standard 2",
            "source": "marketplace",
            "marketplace_lead_id": "lead-std",
        },
    )
    assert response2.status_code == 201
    # Deux contacts distincts créés (pas de dé-dup pour jeton utilisateur)
    assert response1.json()["id"] != response2.json()["id"]

    # Mais aucun lien MarketplaceLeadLink n'est créé pour un jeton utilisateur
    links = db_session.query(MarketplaceLeadLink).filter_by(
        company_id=company.id,
    ).all()
    assert len(links) == 0
