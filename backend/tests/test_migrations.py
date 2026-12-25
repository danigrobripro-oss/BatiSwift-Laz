"""Tests du graphe Alembic et de son inclusion dans l'image Docker.

Ces tests vérifient localement, sans base PostgreSQL :
- l'unicité des revisions et la cohérence du graphe (une seule tête) ;
- la découverte effective des migrations par la commande Alembic ;
- la présence des migrations dans le contexte de build Docker ;
- l'exclusion des secrets du contexte Docker.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
VERSIONS_DIR = BACKEND_DIR / "alembic" / "versions"

REVISION_RE = re.compile(r"^revision:\s*str\s*=\s*[\"']([^\"']+)[\"']", re.M)
DOWN_REVISION_RE = re.compile(
    r"^down_revision:\s*Union\[str,\s*None\]\s*=\s*[\"']?([^\"'\n]+)[\"']?", re.M
)


def _load_revisions() -> dict[str, str | None]:
    revisions: dict[str, str | None] = {}
    for path in sorted(VERSIONS_DIR.glob("*.py")):
        content = path.read_text(encoding="utf-8")
        revision_match = REVISION_RE.search(content)
        assert revision_match, f"Revision introuvable dans {path.name}"
        revision = revision_match.group(1)
        assert revision not in revisions, f"Revision dupliquée : {revision}"
        down_match = DOWN_REVISION_RE.search(content)
        down_revision = None
        if down_match:
            raw = down_match.group(1).strip()
            down_revision = None if raw.lower() == "none" else raw
        revisions[revision] = down_revision
    return revisions


def test_graphe_migrations_coherent_une_seule_tete() -> None:
    revisions = _load_revisions()
    assert revisions, "Aucune migration trouvée"
    for revision, down_revision in revisions.items():
        if down_revision is not None:
            assert down_revision in revisions, (
                f"{revision} référence down_revision inconnu : {down_revision}"
            )
    referenced = {down for down in revisions.values() if down is not None}
    heads = [revision for revision in revisions if revision not in referenced]
    assert len(heads) == 1, f"Graphe avec plusieurs têtes : {heads}"
    assert heads[0] == "0004_server_auth_rate_limit", (
        f"Tête inattendue : {heads[0]} (0004_server_auth_rate_limit attendu)"
    )


def test_discovery_alembic_heads() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "heads"],
        cwd=BACKEND_DIR,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "0004_server_auth_rate_limit (head)" in result.stdout


def test_dockerfile_inclut_et_valide_les_migrations() -> None:
    dockerfile = (BACKEND_DIR / "Dockerfile").read_text(encoding="utf-8")
    # COPY . . embarque alembic/versions dans l'image (contexte backend/).
    assert "COPY . ." in dockerfile
    # Le graphe est validé à la construction de l'image, avec le bon ini.
    assert "RUN alembic -c /app/alembic.ini heads" in dockerfile
    # Le démarrage utilise le chemin absolu de l'ini et du package app,
    # indépendamment du répertoire de travail effectif du conteneur.
    assert "alembic -c /app/alembic.ini upgrade head" in dockerfile
    assert "uvicorn --app-dir /app app.main:app" in dockerfile


def test_script_location_independant_du_repertoire_de_travail() -> None:
    ini = (BACKEND_DIR / "alembic.ini").read_text(encoding="utf-8")
    # %(here)s rend le chemin des migrations absolu, relatif à alembic.ini.
    assert "script_location = %(here)s/alembic" in ini
    # Découverte effective depuis la RACINE du dépôt (autre cwd que backend/) :
    # alembic doit quand même trouver 0004_server_auth_rate_limit.
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "backend/alembic.ini", "heads"],
        cwd=BACKEND_DIR.parent,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "0004_server_auth_rate_limit (head)" in result.stdout


def test_dockerignore_exclut_secrets_mais_pas_migrations() -> None:
    dockerignore = (BACKEND_DIR / ".dockerignore").read_text(encoding="utf-8")
    # Ignore les commentaires et lignes vides : seules les directives comptent.
    directives = [
        line.strip()
        for line in dockerignore.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert ".env" in directives
    assert not any("alembic" in line for line in directives)
