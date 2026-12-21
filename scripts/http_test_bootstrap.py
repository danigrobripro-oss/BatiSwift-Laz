"""Initialise une base SQLite de test isolée pour les tests HTTP locaux.

Ce script refuse d'écraser une base existante et n'exécute aucune migration Alembic.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = Path(os.environ.get("LAZ_TEST_DB_PATH", str(ROOT / "backend" / "test_laz_http.db"))).resolve()

if DB_PATH.exists():
    raise SystemExit(f"Base de test déjà présente, abandon pour ne pas l'écraser : {DB_PATH}")

os.environ["APP_ENV"] = "test"
os.environ["DATABASE_URL"] = f"sqlite+pysqlite:///{DB_PATH.as_posix()}"
os.environ["DOCUMENT_STORAGE_PATH"] = str(ROOT / "backend" / "storage" / "test-http")
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import create_engine  # noqa: E402

from app import models  # noqa: F401, E402
from app.db.base import Base  # noqa: E402

engine = create_engine(os.environ["DATABASE_URL"])
Base.metadata.create_all(bind=engine)
engine.dispose()
print(f"Base de test initialisée : {DB_PATH}")
