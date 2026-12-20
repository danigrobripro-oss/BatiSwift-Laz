"""Démarre Laz avec une base SQLite de test et des données pré-remplies.

Usage: python run_test_server.py
Laz sera accessible sur http://localhost:8000

Les secrets sont lus depuis les variables d'environnement. Si absents,
il est généré des valeurs aléatoires qui sont AFFICHÉES à l'écran.
Configurez les mêmes valeurs dans les clients de test via les variables
PRO_CLIENT_SECRET et JWT_SECRET_KEY.
"""
import os
import sys
import secrets

# Configuration SQLite avant les imports
TEST_DB = os.path.join(os.path.dirname(__file__), "test_laz.db")
if os.path.exists(TEST_DB):
    os.remove(TEST_DB)

os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB}"
os.environ["APP_ENV"] = "test"

# Secrets : lus depuis l'environnement ou générés dynamiquement (jamais en dur)
_pro_secret = os.environ.get("PRO_CLIENT_SECRET") or secrets.token_urlsafe(32)
_jwt_secret = os.environ.get("JWT_SECRET_KEY") or secrets.token_urlsafe(48)
os.environ["PRO_CLIENT_SECRET"] = _pro_secret
os.environ["JWT_SECRET_KEY"] = _jwt_secret

sys.path.insert(0, os.path.dirname(__file__))

from app.main import app
from app.db.base import Base
from app.db.session import engine, SessionLocal
from app.models.tenant import Company, User, Membership
from app.models.project import Project, ProjectBudget

# Créer les tables
Base.metadata.create_all(bind=engine)


def seed_data():
    """Crée des données de test : 2 entreprises, utilisateurs, projets."""
    db = SessionLocal()

    company_a = Company(
        id="cmp_entreprise_a",
        name="BTP Entreprise A",
        trade="Plomberie",
        email="contact@entreprise-a.fr",
    )
    db.add(company_a)
    db.flush()

    user_a = User(
        id="usr_owner_a",
        email="owner@a.fr",
        full_name="Owner Entreprise A",
        password_hash="hash",
        is_active=True,
    )
    db.add(user_a)
    db.flush()

    mbr_a = Membership(
        id="mbr_owner_a",
        company_id="cmp_entreprise_a",
        user_id="usr_owner_a",
        role="owner",
        hourly_rate=45,
        is_active=True,
    )
    db.add(mbr_a)

    project_a = Project(
        id="prj_chantier_a1",
        company_id="cmp_entreprise_a",
        name="Rénovation cuisine A",
        project_type="rénovation",
        address="12 rue de Paris, Lyon",
        status="en_cours",
        progress=50,
        restrict_access=False,
        description="Rénovation complète de la cuisine",
        version=1,
    )
    db.add(project_a)
    db.flush()

    budget_a = ProjectBudget(
        id="bud_a1",
        company_id="cmp_entreprise_a",
        project_id="prj_chantier_a1",
        planned_revenue=5000.00,
        materials=1500.00,
        labor=2500.00,
        planned_hours=100.00,
        subcontract=0.00,
        other=0.00,
    )
    db.add(budget_a)

    company_b = Company(
        id="cmp_entreprise_b",
        name="BTP Entreprise B",
        trade="Électricité",
        email="contact@entreprise-b.fr",
    )
    db.add(company_b)
    db.flush()

    user_b = User(
        id="usr_owner_b",
        email="owner@b.fr",
        full_name="Owner Entreprise B",
        password_hash="hash",
        is_active=True,
    )
    db.add(user_b)
    db.flush()

    mbr_b = Membership(
        id="mbr_owner_b",
        company_id="cmp_entreprise_b",
        user_id="usr_owner_b",
        role="owner",
        hourly_rate=50,
        is_active=True,
    )
    db.add(mbr_b)

    project_b = Project(
        id="prj_chantier_b1",
        company_id="cmp_entreprise_b",
        name="Installation tableau B",
        project_type="électricité",
        address="45 avenue de Marseille, Paris",
        status="à_preparer",
        progress=0,
        restrict_access=False,
        description="Installation d'un nouveau tableau électrique",
        version=1,
    )
    db.add(project_b)

    db.commit()
    db.close()
    print("Données de test créées :")
    print("  Entreprise A: cmp_entreprise_a (owner: usr_owner_a)")
    print("  Projet A: prj_chantier_a1")
    print("  Entreprise B: cmp_entreprise_b (owner: usr_owner_b)")
    print("  Projet B: prj_chantier_b1")


seed_data()

print("\n=== CONFIGURATION DE TEST ===")
print(f"PRO_CLIENT_SECRET={_pro_secret}")
print(f"JWT_SECRET_KEY={_jwt_secret}")
print("Configurez ces valeurs dans les clients de test via les variables d'environnement.")
print("=====================================\n")

print("Démarrage du serveur Laz sur http://localhost:8000")

import uvicorn
uvicorn.run(app, host="127.0.0.1", port=8000, log_level="info")
