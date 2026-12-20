"""Tests unitaires des endpoints d'intégration Pro dans Laz.

Utilise SQLite en mémoire via la configuration de l'application.
Lance directement: python tests/test_pro_integration.py
"""
import os
import sys
import tempfile
import secrets
from datetime import datetime, timedelta, timezone

# Configuration SQLite fichier temporaire avant les imports de l'application
_tmp_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_tmp_db.close()
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp_db.name}"
os.environ["APP_ENV"] = "test"
TEST_PRO_SECRET = secrets.token_urlsafe(32)
os.environ["PRO_CLIENT_SECRET"] = TEST_PRO_SECRET

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fastapi.testclient import TestClient

from app.main import app
from app.db.base import Base
from app.db.session import engine, SessionLocal
from app.models.tenant import Company, User, Membership

# Créer les tables sur l'engine de l'application
Base.metadata.create_all(bind=engine)

client = TestClient(app)


def create_access_token(user_id: str, company_id: str, role: str) -> str:
    """Crée un JWT de test."""
    import jwt
    from app.core.config import get_settings
    settings = get_settings()
    payload = {
        "sub": user_id,
        "cid": company_id,
        "role": role,
        "type": "access",
        "iat": int(datetime.now(timezone.utc).timestamp()),
        "exp": int((datetime.now(timezone.utc) + timedelta(minutes=30)).timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm="HS256")


def run_tests():
    print("=== Tests unitaires Laz — Intégration Pro ===\n")

    # Créer les données de test
    db = SessionLocal()
    company = Company(
        id="cmp_test123",
        name="Entreprise Test",
        trade="BTP",
        email="test@example.com",
    )
    db.add(company)
    db.flush()

    user = User(
        id="usr_test456",
        email="test@example.com",
        full_name="Test User",
        password_hash="hash",
        is_active=True,
    )
    db.add(user)
    db.flush()

    membership = Membership(
        id="mbr_test789",
        company_id="cmp_test123",
        user_id="usr_test456",
        role="owner",
        hourly_rate=45,
        is_active=True,
    )
    db.add(membership)

    member_user = User(
        id="usr_member999",
        email="member@example.com",
        full_name="Member User",
        password_hash="hash",
        is_active=True,
    )
    db.add(member_user)
    db.flush()

    member_mbr = Membership(
        id="mbr_member999",
        company_id="cmp_test123",
        user_id="usr_member999",
        role="member",
        hourly_rate=40,
        is_active=True,
    )
    db.add(member_mbr)
    db.commit()
    db.close()

    CID = "cmp_test123"
    OWNER_ID = "usr_test456"
    MEMBER_ID = "usr_member999"

    owner_token = create_access_token(OWNER_ID, CID, "owner")
    member_token = create_access_token(MEMBER_ID, CID, "member")

    # Test 1: capabilities sans autorisation
    print("Test 1: GET /integrations/pro/capabilities (sans autorisation)")
    response = client.get(
        "/api/v1/integrations/pro/capabilities",
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert response.status_code == 200, f"Attendu 200, obtenu {response.status_code}: {response.text}"
    data = response.json()
    assert data["pro_connected"] is False, "pro_connected devrait être False"
    assert "projects:read" in data["available_read_scopes"]
    print(f"  OK: pro_connected={data['pro_connected']}, scopes={len(data['available_read_scopes'])}")

    # Test 2: authorize (owner)
    print("\nTest 2: POST /integrations/pro/authorize (owner)")
    response = client.post(
        "/api/v1/integrations/pro/authorize",
        headers={"Authorization": f"Bearer {owner_token}"},
        json={
            "pro_client_id": "batiswift-pro",
            "scopes": ["projects:read", "quotes:read"],
        },
    )
    assert response.status_code == 201, f"Attendu 201, obtenu {response.status_code}: {response.text}"
    data = response.json()
    assert "authorization_code" in data
    assert data["scopes"] == ["projects:read", "quotes:read"]
    auth_code = data["authorization_code"]
    print(f"  OK: code reçu, scopes={data['scopes']}")

    # Test 3: authorize (member refusé)
    print("\nTest 3: POST /integrations/pro/authorize (member refusé)")
    response = client.post(
        "/api/v1/integrations/pro/authorize",
        headers={"Authorization": f"Bearer {member_token}"},
        json={"pro_client_id": "batiswift-pro", "scopes": ["projects:read"]},
    )
    assert response.status_code == 403, f"Attendu 403, obtenu {response.status_code}: {response.text}"
    print(f"  OK: member refusé avec 403")

    # Test 4: token exchange
    print("\nTest 4: POST /integrations/pro/token (échange code)")
    response = client.post(
        "/api/v1/integrations/pro/token",
        json={
            "grant_type": "authorization_code",
            "code": auth_code,
            "client_id": "batiswift-pro",
            "client_secret": TEST_PRO_SECRET,
        },
    )
    assert response.status_code == 200, f"Attendu 200, obtenu {response.status_code}: {response.text}"
    data = response.json()
    assert "access_token" in data
    assert data["company_id"] == CID
    assert data["user_id"] == OWNER_ID
    delegated_token = data["access_token"]
    print(f"  OK: jeton délégué reçu, scopes={data['scopes']}")

    # Test 5: token exchange avec mauvais secret
    print("\nTest 5: POST /integrations/pro/token (mauvais secret refusé)")
    response = client.post(
        "/api/v1/integrations/pro/authorize",
        headers={"Authorization": f"Bearer {owner_token}"},
        json={"pro_client_id": "batiswift-pro", "scopes": ["projects:read"]},
    )
    new_code = response.json()["authorization_code"]
    response = client.post(
        "/api/v1/integrations/pro/token",
        json={
            "grant_type": "authorization_code",
            "code": new_code,
            "client_id": "batiswift-pro",
            "client_secret": "wrong-secret",
        },
    )
    assert response.status_code == 401, f"Attendu 401, obtenu {response.status_code}: {response.text}"
    print(f"  OK: mauvais secret refusé avec 401")

    # Test 6: capabilities avec autorisation active
    print("\nTest 6: GET /integrations/pro/capabilities (avec autorisation)")
    response = client.get(
        "/api/v1/integrations/pro/capabilities",
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["pro_connected"] is True, "pro_connected devrait être True"
    print(f"  OK: pro_connected={data['pro_connected']}")

    # Test 7: status
    print("\nTest 7: GET /integrations/pro/status")
    response = client.get(
        "/api/v1/integrations/pro/status",
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert response.status_code == 200
    data = response.json()
    assert len(data["authorizations"]) >= 1
    print(f"  OK: {len(data['authorizations'])} autorisation(s)")

    # Test 8: revoke
    print("\nTest 8: POST /integrations/pro/revoke (revoke_all)")
    response = client.post(
        "/api/v1/integrations/pro/revoke",
        headers={"Authorization": f"Bearer {owner_token}"},
        json={"revoke_all": True},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["revoke_all"] is True
    print(f"  OK: {data['revoked']} autorisation(s) révoquée(s)")

    # Test 9: capabilities après révocation
    print("\nTest 9: GET /integrations/pro/capabilities (après révocation)")
    response = client.get(
        "/api/v1/integrations/pro/capabilities",
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    data = response.json()
    assert data["pro_connected"] is False, "pro_connected devrait être False après révocation"
    print(f"  OK: pro_connected={data['pro_connected']}")

    print("\n=== Tous les tests unitaires sont passés ===")


if __name__ == "__main__":
    run_tests()
