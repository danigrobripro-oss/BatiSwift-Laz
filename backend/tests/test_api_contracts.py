"""Tests d'intégration bout en bout de l'API REST FastAPI BâtiSwift Laz.

À exécuter dans un environnement équipé de pytest, fastapi, sqlalchemy et psycopg :
    cd backend && pytest -v
"""
from __future__ import annotations


def _register_company(client, email: str, company_name: str, full_name: str = "Dirigeant Test") -> dict:
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": full_name,
            "email": email,
            "password": "StrongPassword!2026",
            "company_name": company_name,
            "trade": "Maçonnerie générale",
            "language": "fr",
            "currency": "EUR",
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_health_and_sso_honesty(client):
    assert client.get("/health").status_code == 200
    sso = client.get("/api/v1/auth/sso-status").json()
    assert sso["enabled"] is False


def test_tenant_isolation_between_two_companies(client):
    auth_a = _register_company(client, "a@gmail.com", "Alpha BTP")
    auth_b = _register_company(client, "b@gmail.com", "Beta Rénovation")
    headers_a = {"Authorization": f"Bearer {auth_a['access_token']}"}
    headers_b = {"Authorization": f"Bearer {auth_b['access_token']}"}

    created = client.post(
        "/api/v1/contacts",
        headers=headers_a,
        json={"name": "Client Confidentiel Alpha", "contact_type": "client"},
    )
    assert created.status_code == 201
    contact_id = created.json()["id"]

    # L'entreprise B ne voit ni la liste ni la fiche d'Alpha
    list_b = client.get("/api/v1/contacts", headers=headers_b)
    assert list_b.status_code == 200
    assert list_b.json() == []
    assert client.get(f"/api/v1/contacts/{contact_id}", headers=headers_b).status_code == 404


def test_end_to_end_quote_project_invoice_payment_and_purchase_idempotency(client):
    auth = _register_company(client, "owner@gmail.com", "Laz E2E SARL")
    headers = {"Authorization": f"Bearer {auth['access_token']}"}

    # 1. Contact client & fournisseur
    client_c = client.post(
        "/api/v1/contacts",
        headers=headers,
        json={"name": "Jean Dupont", "contact_type": "client"},
    ).json()
    supplier_c = client.post(
        "/api/v1/contacts",
        headers=headers,
        json={"name": "Matériaux Central", "contact_type": "supplier"},
    ).json()

    # 2. Devis -> conversion en chantier et facture
    quote = client.post(
        "/api/v1/quotes",
        headers=headers,
        json={
            "client_id": client_c["id"],
            "object": "Rénovation cuisine",
            "lines": [
                {"line_type": "material", "description": "Carrelage", "qty": "20", "unit": "m2", "unit_price": "45"},
                {"line_type": "service", "description": "Pose", "qty": "1", "unit": "forfait", "unit_price": "1600"},
            ],
        },
    ).json()
    assert quote["total"] == "2500.00"

    project = client.post(f"/api/v1/quotes/{quote['id']}/convert-to-project", headers=headers).json()
    assert project["source_quote_id"] == quote["id"]

    invoice = client.post(f"/api/v1/quotes/{quote['id']}/convert-to-invoice", headers=headers).json()
    assert invoice["quote_id"] == quote["id"]

    # 3. Paiement partiel -> statut Partielle puis Payée
    pay1 = client.post(
        "/api/v1/payments",
        headers=headers,
        json={"invoice_id": invoice["id"], "paid_date": "2026-12-20", "amount": "1000.00"},
    )
    assert pay1.status_code == 201
    assert client.get(f"/api/v1/invoices/{invoice['id']}", headers=headers).json()["status"] == "Partielle"

    client.post(
        "/api/v1/payments",
        headers=headers,
        json={"invoice_id": invoice["id"], "paid_date": "2026-12-21", "amount": "1500.00"},
    )
    assert client.get(f"/api/v1/invoices/{invoice['id']}", headers=headers).json()["status"] == "Payée"

    # 4. Achat -> comptabilisation en dépense strictement idempotente
    purchase = client.post(
        "/api/v1/purchases",
        headers=headers,
        json={
            "supplier_id": supplier_c["id"],
            "project_id": project["id"],
            "description": "Colle & joints",
            "amount": "200.00",
        },
    ).json()
    exp1 = client.post(f"/api/v1/purchases/{purchase['id']}/record-expense", headers=headers).json()
    exp2 = client.post(f"/api/v1/purchases/{purchase['id']}/record-expense", headers=headers).json()
    assert exp1["id"] == exp2["id"]

    # 5. Heures -> coût MO dans la rentabilité
    client.post(
        "/api/v1/time-entries",
        headers=headers,
        json={"project_id": project["id"], "work_date": "2026-12-20", "hours": "10", "hourly_rate": "50"},
    )
    prof = client.get(f"/api/v1/projects/{project['id']}/profitability", headers=headers).json()
    assert prof["actual_materials"] == "200.00"
    assert prof["actual_labor"] == "500.00"
    assert prof["actual_total_cost"] == "700.00"
    assert prof["pending_purchase_commitments"] == "0.00"

    # 6. Synchronisation hors connexion : idempotence & détection de conflit optimiste
    push1 = client.post(
        "/api/v1/sync/push",
        headers=headers,
        json={
            "operations": [
                {
                    "client_op_id": "op_001",
                    "entity_type": "project",
                    "entity_id": project["id"],
                    "action": "update",
                    "base_version": project["version"],
                    "payload": {"status": "En cours"},
                }
            ]
        },
    ).json()
    assert push1["results"][0]["status"] == "accepted"

    push_dup = client.post(
        "/api/v1/sync/push",
        headers=headers,
        json={
            "operations": [
                {
                    "client_op_id": "op_001",
                    "entity_type": "project",
                    "entity_id": project["id"],
                    "action": "update",
                    "base_version": project["version"],
                    "payload": {"status": "En cours"},
                }
            ]
        },
    ).json()
    assert push_dup["results"][0]["status"] == "duplicate"

    push_conflict = client.post(
        "/api/v1/sync/push",
        headers=headers,
        json={
            "operations": [
                {
                    "client_op_id": "op_002",
                    "entity_type": "project",
                    "entity_id": project["id"],
                    "action": "update",
                    "base_version": project["version"],  # version périmée
                    "payload": {"status": "Terminé"},
                }
            ]
        },
    ).json()
    assert push_conflict["results"][0]["status"] == "conflict"


def test_cross_tenant_fk_references_rejected(client):
    auth_a = _register_company(client, "fk-a@gmail.com", "Alpha FK")
    auth_b = _register_company(client, "fk-b@gmail.com", "Beta FK")
    headers_a = {"Authorization": f"Bearer {auth_a['access_token']}"}
    headers_b = {"Authorization": f"Bearer {auth_b['access_token']}"}

    client_b = client.post(
        "/api/v1/contacts",
        headers=headers_b,
        json={"name": "Client Privé Beta", "contact_type": "client"},
    ).json()
    project_b = client.post(
        "/api/v1/projects",
        headers=headers_b,
        json={"name": "Chantier Privé Beta", "client_id": client_b["id"]},
    ).json()

    # L'entreprise A ne peut pas rattacher un objet à un client/chantier de B
    r_quote = client.post(
        "/api/v1/quotes",
        headers=headers_a,
        json={"client_id": client_b["id"], "object": "Tentative IDOR", "lines": []},
    )
    assert r_quote.status_code == 400

    r_project = client.post(
        "/api/v1/projects",
        headers=headers_a,
        json={"name": "Chantier IDOR", "client_id": client_b["id"]},
    )
    assert r_project.status_code == 400

    r_expense = client.post(
        "/api/v1/expenses",
        headers=headers_a,
        json={
            "project_id": project_b["id"],
            "label": "Dépense IDOR",
            "category": "materials",
            "amount": "100.00",
            "expense_date": "2026-12-20",
        },
    )
    assert r_expense.status_code == 400


def test_contracts_overview_quote_status_deposit_payment_delete_and_comment_task(client):
    auth = _register_company(client, "contracts@gmail.com", "Laz Contrats")
    headers = {"Authorization": f"Bearer {auth['access_token']}"}

    c = client.post(
        "/api/v1/contacts",
        headers=headers,
        json={"name": "Client Contrats", "contact_type": "client"},
    ).json()

    quote = client.post(
        "/api/v1/quotes",
        headers=headers,
        json={
            "client_id": c["id"],
            "object": "Extension garage",
            "lines": [
                {"line_type": "material", "description": "Parpaings", "qty": "10", "unit": "u", "unit_price": "100"},
            ],
        },
    ).json()

    # PATCH /quotes/{id}/status
    status_resp = client.patch(
        f"/api/v1/quotes/{quote['id']}/status",
        headers=headers,
        json={"status": "Accepté"},
    )
    assert status_resp.status_code == 200
    assert status_resp.json()["status"] == "Accepté"

    # POST /quotes/{id}/convert-to-invoice?invoice_type=deposit -> lignes bien chargées
    inv_resp = client.post(
        f"/api/v1/quotes/{quote['id']}/convert-to-invoice?invoice_type=deposit",
        headers=headers,
    )
    assert inv_resp.status_code == 201, inv_resp.text
    inv = inv_resp.json()
    assert len(inv["lines"]) == 1

    # Paiement complet puis suppression -> statut recalculé
    pay = client.post(
        "/api/v1/payments",
        headers=headers,
        json={"invoice_id": inv["id"], "paid_date": "2026-12-20", "amount": inv["total"]},
    ).json()
    assert client.get(f"/api/v1/invoices/{inv['id']}", headers=headers).json()["status"] == "Payée"

    del_resp = client.delete(f"/api/v1/payments/{pay['id']}", headers=headers)
    assert del_resp.status_code == 200
    assert client.get(f"/api/v1/invoices/{inv['id']}", headers=headers).json()["status"] != "Payée"

    # GET /projects/{id}/overview
    proj = client.post(f"/api/v1/quotes/{quote['id']}/convert-to-project", headers=headers).json()
    ov = client.get(f"/api/v1/projects/{proj['id']}/overview", headers=headers)
    assert ov.status_code == 200
    assert ov.json()["project"]["id"] == proj["id"]
    assert "counts" in ov.json()

    # POST /comments/{id}/convert-to-task avec corps JSON vide
    comment = client.post(
        "/api/v1/comments",
        headers=headers,
        json={"entity_type": "project", "entity_id": proj["id"], "body": "Vérifier linteau"},
    ).json()
    task_resp = client.post(f"/api/v1/comments/{comment['id']}/convert-to-task", headers=headers, json={})
    assert task_resp.status_code == 201, task_resp.text


def test_rbac_sync_rejection_and_dashboard_financial_scoping(client, db_session):
    from app.core.security import create_access_token, hash_password
    from app.models.tenant import Membership, User

    owner = _register_company(client, "owner-rbac@gmail.com", "Laz RBAC")
    company_id = owner["active_membership"]["company_id"]

    # Créer un collaborateur "member" (sans droit sur quotes/invoices/finance)
    member_user = User(
        email="member-rbac@gmail.com",
        full_name="Ouvrier Terrain",
        password_hash=hash_password("StrongPassword!2026"),
        is_active=True,
    )
    db_session.add(member_user)
    db_session.flush()
    db_session.add(
        Membership(
            company_id=company_id,
            user_id=member_user.id,
            role="member",
            hourly_rate=30,
            is_active=True,
        )
    )
    db_session.commit()

    member_token = create_access_token(member_user.id, company_id, "member")
    member_headers = {"Authorization": f"Bearer {member_token}"}

    # Dashboard : les KPI financiers doivent être masqués (None)
    dash = client.get("/api/v1/dashboard/summary", headers=member_headers)
    assert dash.status_code == 200
    data = dash.json()
    assert data["invoiced_total"] is None
    assert data["collected_total"] is None
    assert data["expenses_total"] is None

    # Sync push : un "member" ne peut pas modifier un chantier
    owner_headers = {"Authorization": f"Bearer {owner['access_token']}"}
    proj = client.post(
        "/api/v1/projects",
        headers=owner_headers,
        json={"name": "Chantier RBAC"},
    ).json()
    push = client.post(
        "/api/v1/sync/push",
        headers=member_headers,
        json={
            "operations": [
                {
                    "client_op_id": "op_forbidden_001",
                    "entity_type": "project",
                    "entity_id": proj["id"],
                    "action": "update",
                    "base_version": proj["version"],
                    "payload": {"status": "Terminé"},
                }
            ]
        },
    ).json()
    assert push["results"][0]["status"] == "rejected"


def test_idempotency_key_replays_mutation_without_duplicate(client, db_session):
    auth = _register_company(client, "idempotency@gmail.com", "Laz Idempotence")
    headers = {
        "Authorization": f"Bearer {auth['access_token']}",
        "Idempotency-Key": "op-contact-idempotent:1",
    }
    payload = {"name": "Client rejoué", "contact_type": "client"}

    first = client.post("/api/v1/contacts", headers=headers, json=payload)
    assert first.status_code == 201, first.text
    replay = client.post("/api/v1/contacts", headers=headers, json=payload)
    assert replay.status_code == 201, replay.text
    assert replay.json()["id"] == first.json()["id"]
    assert len(client.get("/api/v1/contacts", headers=headers).json()) == 1

    changed = client.post(
        "/api/v1/contacts",
        headers=headers,
        json={**payload, "name": "Charge différente"},
    )
    assert changed.status_code == 409
    assert len(client.get("/api/v1/contacts", headers=headers).json()) == 1

    # Une file hors ligne peut reprendre après l'expiration de 24 h sans recréer l'objet.
    from datetime import datetime, timedelta, timezone
    from app.models.pro_integration import IdempotencyKey

    entry = db_session.query(IdempotencyKey).filter_by(user_id=auth["user"]["id"]).one()
    entry.expires_at = datetime.now(timezone.utc) - timedelta(days=1)
    db_session.commit()
    expired_replay = client.post("/api/v1/contacts", headers=headers, json=payload)
    assert expired_replay.status_code == 201, expired_replay.text
    assert expired_replay.json()["id"] == first.json()["id"]
    assert len(client.get("/api/v1/contacts", headers=headers).json()) == 1

    other_auth = _register_company(client, "idempotency-other@gmail.com", "Autre Entreprise")
    other_headers = {
        "Authorization": f"Bearer {other_auth['access_token']}",
        "Idempotency-Key": "op-contact-idempotent:1",
    }
    other = client.post("/api/v1/contacts", headers=other_headers, json=payload)
    assert other.status_code == 201, other.text
    assert other.json()["id"] != first.json()["id"]
    assert len(client.get("/api/v1/contacts", headers=other_headers).json()) == 1
    assert len(client.get("/api/v1/contacts", headers=headers).json()) == 1


def test_production_rejects_empty_jwt_secret():
    import pytest
    from app.core.config import Settings

    with pytest.raises(ValueError):
        Settings(app_env="production", jwt_secret_key="")

