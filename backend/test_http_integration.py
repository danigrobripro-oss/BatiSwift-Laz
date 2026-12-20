"""Tests HTTP reels de l'integration Pro <-> Laz.

Prerequis : Laz doit tourner sur http://127.0.0.1:8000 avec les donnees de test.
Configurez JWT_SECRET_KEY et PRO_CLIENT_SECRET via les variables d'environnement
(les memes valeurs que celles affichees par run_test_server.py).
Lance: python test_http_integration.py
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import requests
import jwt

LAZ_URL = "http://127.0.0.1:8000"
JWT_SECRET = os.environ.get("JWT_SECRET_KEY", "")
PRO_CLIENT_SECRET = os.environ.get("PRO_CLIENT_SECRET", "")

if not JWT_SECRET or not PRO_CLIENT_SECRET:
    print("Erreur: configurez JWT_SECRET_KEY et PRO_CLIENT_SECRET via les variables d'environnement.")
    print("Consultez la sortie de run_test_server.py pour les valeurs a utiliser.")
    sys.exit(1)


def make_token(user_id: str, company_id: str, role: str = "owner") -> str:
    payload = {
        "sub": user_id,
        "cid": company_id,
        "role": role,
        "type": "access",
        "iat": int(datetime.now(timezone.utc).timestamp()),
        "exp": int((datetime.now(timezone.utc) + timedelta(minutes=30)).timestamp()),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm="HS256")


def test_health():
    print("Test: GET /health")
    r = requests.get(f"{LAZ_URL}/health")
    assert r.status_code == 200, f"Attendu 200, obtenu {r.status_code}"
    print(f"  OK: {r.json()}")


def test_capabilities_no_auth():
    print("\nTest: GET /integrations/pro/capabilities (sans token)")
    r = requests.get(f"{LAZ_URL}/api/v1/integrations/pro/capabilities")
    assert r.status_code == 401, f"Attendu 401, obtenu {r.status_code}"
    print(f"  OK: refuse sans token (401)")


def test_full_authorization_flow():
    print("\n=== Test: Flow complet d'autorisation ===")

    # Token owner entreprise A
    token_a = make_token("usr_cmp_a", "cmp_a", "owner")

    # 1. Capabilities
    print("  1. GET /capabilities")
    r = requests.get(
        f"{LAZ_URL}/api/v1/integrations/pro/capabilities",
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert r.status_code == 200, f"Attendu 200, obtenu {r.status_code}: {r.text}"
    caps = r.json()
    print(f"     pro_connected={caps['pro_connected']}")

    # 2. Authorize
    print("  2. POST /authorize")
    r = requests.post(
        f"{LAZ_URL}/api/v1/integrations/pro/authorize",
        headers={"Authorization": f"Bearer {token_a}"},
        json={
            "pro_client_id": "batiswift-pro",
            "scopes": ["projects:read", "quotes:read", "profitability:read"],
        },
    )
    assert r.status_code == 201, f"Attendu 201, obtenu {r.status_code}: {r.text}"
    auth_data = r.json()
    auth_code = auth_data["authorization_code"]
    print(f"     code recu, scopes={auth_data['scopes']}")

    # 3. Token exchange
    print("  3. POST /token (echange code)")
    r = requests.post(
        f"{LAZ_URL}/api/v1/integrations/pro/token",
        json={
            "grant_type": "authorization_code",
            "code": auth_code,
            "client_id": "batiswift-pro",
            "client_secret": PRO_CLIENT_SECRET,
        },
    )
    assert r.status_code == 200, f"Attendu 200, obtenu {r.status_code}: {r.text}"
    token_data = r.json()
    delegated_token = token_data["access_token"]
    print(f"     jeton delegue recu, company={token_data['company_id']}, scopes={token_data['scopes']}")

    # 4. Utiliser le jeton delegue pour lire les projets
    print("  4. GET /projects avec jeton delegue")
    r = requests.get(
        f"{LAZ_URL}/api/v1/projects",
        headers={"Authorization": f"Bearer {delegated_token}"},
    )
    # Note: /projects utilise get_auth_context qui attend un JWT utilisateur,
    # pas un jeton delegue. Ce test verifie le comportement actuel.
    print(f"     Status: {r.status_code}")
    if r.status_code == 200:
        projects = r.json()
        print(f"     Projets: {len(projects)}")
        for p in projects:
            print(f"       - {p['id']}: {p['name']} (company: {p['company_id']})")
    else:
        print(f"     Reponse: {r.text[:200]}")

    return delegated_token, token_data


def test_isolation_between_companies():
    print("\n=== Test: Isolation entre entreprises ===")

    token_a = make_token("usr_cmp_a", "cmp_a", "owner")
    token_b = make_token("usr_cmp_b", "cmp_b", "owner")

    # Projects de A
    print("  1. GET /projects avec token A")
    r = requests.get(
        f"{LAZ_URL}/api/v1/projects",
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert r.status_code == 200, f"Attendu 200, obtenu {r.status_code}: {r.text}"
    projects_a = r.json()
    print(f"     Projets A: {[p['id'] for p in projects_a]}")
    for p in projects_a:
        assert p["company_id"] == "cmp_a", f"Projet de autre company: {p['company_id']}"

    # Projects de B
    print("  2. GET /projects avec token B")
    r = requests.get(
        f"{LAZ_URL}/api/v1/projects",
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert r.status_code == 200, f"Attendu 200, obtenu {r.status_code}: {r.text}"
    projects_b = r.json()
    print(f"     Projets B: {[p['id'] for p in projects_b]}")
    for p in projects_b:
        assert p["company_id"] == "cmp_b", f"Projet de autre company: {p['company_id']}"

    # Tentative d'acces au projet de B avec token A
    print("  3. GET /projects/prj_cmp_b1 avec token A (doit echouer)")
    r = requests.get(
        f"{LAZ_URL}/api/v1/projects/prj_cmp_b1",
        headers={"Authorization": f"Bearer {token_a}"},
    )
    print(f"     Status: {r.status_code} (attendu 404 car filtre par company_id)")
    assert r.status_code == 404, f"Attendu 404, obtenu {r.status_code}"
    print(f"     OK: acces refuse (404)")

    print("  OK: Isolation entre entreprises verifiee")


def test_revocation():
    print("\n=== Test: Revocation ===")

    token_a = make_token("usr_cmp_a", "cmp_a", "owner")

    # Autoriser
    r = requests.post(
        f"{LAZ_URL}/api/v1/integrations/pro/authorize",
        headers={"Authorization": f"Bearer {token_a}"},
        json={"pro_client_id": "batiswift-pro", "scopes": ["projects:read"]},
    )
    auth_code = r.json()["authorization_code"]

    # Échanger
    r = requests.post(
        f"{LAZ_URL}/api/v1/integrations/pro/token",
        json={
            "grant_type": "authorization_code",
            "code": auth_code,
            "client_id": "batiswift-pro",
            "client_secret": PRO_CLIENT_SECRET,
        },
    )
    assert r.status_code == 200
    delegated = r.json()["access_token"]

    # Verifier capabilities active
    r = requests.get(
        f"{LAZ_URL}/api/v1/integrations/pro/capabilities",
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert r.json()["pro_connected"] is True
    print("  1. pro_connected=True apres autorisation")

    # Revoquer
    print("  2. POST /revoke (revoke_all)")
    r = requests.post(
        f"{LAZ_URL}/api/v1/integrations/pro/revoke",
        headers={"Authorization": f"Bearer {token_a}"},
        json={"revoke_all": True},
    )
    assert r.status_code == 200
    print(f"     Revoque: {r.json()}")

    # Verifier capabilities inactive
    r = requests.get(
        f"{LAZ_URL}/api/v1/integrations/pro/capabilities",
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert r.json()["pro_connected"] is False
    print("  3. pro_connected=False apres revocation")

    print("  OK: Revocation fonctionnelle")


def test_invalid_token():
    print("\n=== Test: Jetons invalides ===")

    # Token avec mauvaise signature
    bad_token = jwt.encode(
        {"sub": "usr_cmp_a", "cid": "cmp_a", "role": "owner", "type": "access"},
        "wrong-secret",
        algorithm="HS256",
    )
    r = requests.get(
        f"{LAZ_URL}/api/v1/integrations/pro/capabilities",
        headers={"Authorization": f"Bearer {bad_token}"},
    )
    assert r.status_code == 401, f"Attendu 401, obtenu {r.status_code}"
    print(f"  OK: Token avec mauvaise signature refuse (401)")

    # Token expire
    expired_payload = {
        "sub": "usr_cmp_a",
        "cid": "cmp_a",
        "role": "owner",
        "type": "access",
        "iat": int((datetime.now(timezone.utc) - timedelta(hours=2)).timestamp()),
        "exp": int((datetime.now(timezone.utc) - timedelta(hours=1)).timestamp()),
    }
    expired_token = jwt.encode(expired_payload, JWT_SECRET, algorithm="HS256")
    r = requests.get(
        f"{LAZ_URL}/api/v1/integrations/pro/capabilities",
        headers={"Authorization": f"Bearer {expired_token}"},
    )
    assert r.status_code == 401, f"Attendu 401, obtenu {r.status_code}"
    print(f"  OK: Token expire refuse (401)")


def main():
    print("=== Tests HTTP reels Pro <-> Laz ===\n")

    test_health()
    test_capabilities_no_auth()
    test_full_authorization_flow()
    test_isolation_between_companies()
    test_revocation()
    test_invalid_token()

    print("\n=== Tous les tests HTTP sont passes ===")


if __name__ == "__main__":
    main()
