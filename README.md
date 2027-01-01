# BâtiSwift Laz

Logiciel international de gestion opérationnelle pour les entreprises du BTP — architecture **Option A** :

- **Frontend (`frontend/`)** : application web modulaire HTML/CSS/JS (ES modules natifs), mobile-first, responsive, **PWA installable** avec stockage hors connexion **IndexedDB** et file de synchronisation avec détection de conflits.
- **Backend métier cible (`backend/`)** : **Python 3.11+ / FastAPI / SQLAlchemy 2.0 / PostgreSQL / Alembic / Pytest**, totalement autonome et exécutable depuis VS Code ou Docker Compose.
- **Serveur de prévisualisation (`server.js`)** : serveur Node.js/Express servant uniquement les fichiers statiques de `frontend/` (il ne remplace pas FastAPI et ne contient aucune route métier concurrente).

> **Note de transparence** : aucune donnée de démonstration n'est imposée dans les parcours de production, aucun faux SSO n'est simulé, aucun moteur fiscal/comptable réglementaire ni aucune dépendance IA n'est intégrée. Laz réutilise l'identité BâtiSwift et lit les droits Laz/Pro depuis le registre central Agent BTP ; il ne possède ni page tarifaire ni facturation indépendante. La passerelle Pro (`/api/v1/integrations/pro`) reste limitée aux comptes ayant un droit Pro actif.

---

## Structure du dépôt

```text
.
├── server.js                      # Prévisualisation statique de frontend/ (port 3000)
├── package.json                   # Scripts dev / build / lint (vérification syntaxique JS)
├── frontend/                      # Frontend BâtiSwift Laz (PWA + ES modules)
│   ├── index.html
│   ├── manifest.webmanifest
│   ├── sw.js                      # Service Worker (cache shell + bypass strict /api/)
│   ├── assets/                    # SVG officiel BâtiSwift + icônes PWA
│   ├── css/
│   │   ├── laz.css                # Structure et composants DM Sans
│   │   ├── laz-modules.css        # Modules métier
│   │   ├── brand.css              # Identité BâtiSwift (violet officiel / gris)
│   │   └── loading.css            # Animations officielles de marque
│   └── js/
│       ├── app.js                 # Routeur SPA, recherche Ctrl/Cmd+K, barre mobile
│       ├── core/                  # security, i18n, icons, api, store, ui, loading, pwa
│       └── views/                 # 14 vues métier connectées (dashboard, commercial, chantiers, etc.)
├── backend/                       # Backend FastAPI + SQLAlchemy 2.0 + PostgreSQL + Alembic
│   ├── Dockerfile
│   ├── docker-compose.yml         # PostgreSQL 16 + API FastAPI
│   ├── pyproject.toml
│   ├── requirements.txt
│   ├── .env.example               # Modèle sans secrets
│   ├── alembic.ini
│   ├── alembic/                   # env.py + migration initiale 0001_initial_schema.py
│   ├── app/
│   │   ├── core/                  # config, security (Argon2/scrypt + JWT), permissions RBAC, errors
│   │   ├── db/                    # Base SQLAlchemy 2.0 + sessions
│   │   ├── models/                # 26 tables multi-entreprise isolées par company_id
│   │   ├── schemas/               # Contrats Pydantic v2
│   │   ├── services/              # rentabilité Decimal, commercial, achats, audit, stockage sûr, sync
│   │   └── api/v1/                # 17 routeurs REST documentés sous /api/v1
│   └── tests/
│       ├── test_profitability.py  # Tests unitaires purs (stdlib unittest + pytest)
│       └── test_api_contracts.py  # Tests d'intégration FastAPI bout en bout (pytest)
├── docs/                          # Documentation historique des lots 01 à 08
└── reference/                     # Feuille de style de référence historique (non chargée)
```

---

## Démarrer la prévisualisation frontend (Node.js)

```bash
npm install
npm run dev
```

Ouvrir `http://localhost:3000`. En l'absence d'API FastAPI joignable, l'interface affiche un bandeau transparent indiquant le mode **prévisualisation locale** (IndexedDB dans le navigateur). L'espace démarre vide ; les données fictives de démonstration ne sont chargées que sur action explicite depuis **Paramètres → Backend & Sécurité**.

### Connexion aux données FastAPI

Après authentification, les modules hydratent les données depuis `/api/v1` et adaptent les réponses `snake_case` vers le store `camelCase`. Les créations, modifications et suppressions prises en charge utilisent les endpoints REST dédiés (`contacts`, `projects`, `quotes`, `invoices`, `payments`, `milestones`, `expenses`, `purchases`, `tasks`, `time-entries`, documents externes, commentaires et paramètres entreprise), puis réconcilient les identifiants retour du serveur.

`GET /api/v1/auth/me` expose l'offre et les droits Laz/Pro résolus côté serveur auprès d'Agent BTP. Les offres `pro_independant` et `pro_equipe` incluent les droits Pro lorsqu'ils sont actifs ; `laz_solo` et `laz_equipe` n'incluent pas Pro. Les membres d'une offre Équipe active héritent des droits couverts par celle-ci ; les invités d'une offre Solo doivent disposer de leur propre abonnement pour écrire. Sans droit Laz actif, la consultation et les données restent accessibles selon le rôle, tandis que les écritures métier sont refusées côté API. Une indisponibilité du registre est affichée comme un état inconnu (et non comme une expiration) et les écritures sont temporairement refusées.

Le endpoint `/sync/push` n'est plus utilisé par le store pour les créations. Les opérations hors ligne restent dans la file IndexedDB avec le bandeau `local-pending`, puis sont rejouées dans leur ordre via les endpoints REST dédiés. Les identifiants locaux sont réécrits vers les identifiants serveur dans les objets et les opérations dépendantes. Les mutations envoient un en-tête `Idempotency-Key` stable ; FastAPI réutilise la table existante `idempotency_keys` pour éviter les doublons lorsqu'une réponse réseau est perdue. Les conflits de version sont conservés pour résolution explicite. Hors ligne, les fichiers restent dans `remotePayload` et sont téléversés via `/documents/upload` lors de la reprise.

---

## Démarrer le backend FastAPI + PostgreSQL

### Option 1 — Docker Compose (recommandé)

**Linux / macOS :**

```bash
cd backend
cp .env.example .env
# Renseignez JWT_SECRET_KEY (>= 32 caractères) et POSTGRES_PASSWORD dans backend/.env
docker compose up --build
```

**Windows (PowerShell) :**

```powershell
cd backend
Copy-Item .env.example .env
# Ouvrez .env (notepad .env) et renseignez JWT_SECRET_KEY (>= 32 caractères) et POSTGRES_PASSWORD
docker compose up --build
```

L'API est disponible sur `http://localhost:8000` (documentation OpenAPI : `http://localhost:8000/docs`, santé : `http://localhost:8000/health`).

### Option 2 — Environnement local Python (VS Code)

**Linux / macOS :**

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Configurez DATABASE_URL et JWT_SECRET_KEY dans backend/.env
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

**Windows (PowerShell) :**

```powershell
cd backend
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
# Configurez DATABASE_URL (PostgreSQL local ou Docker) et JWT_SECRET_KEY dans backend\.env
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

> Si PowerShell bloque l'activation du venv : `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

Pour connecter le frontend à votre backend FastAPI, lancez `npm run dev` à la racine du dépôt dans un second terminal, ouvrez `http://localhost:3000`, rendez-vous dans **Paramètres → Backend & Sécurité** et saisissez l'URL de l'API (ex. `http://localhost:8000`).

---

## Variables d'environnement principales (`backend/.env`)

| Variable | Rôle |
| --- | --- |
| `APP_ENV` | `development`, `test` ou `production` (en `production`, un `JWT_SECRET_KEY` vide ou < 32 caractères provoque un arrêt immédiat) |
| `DATABASE_URL` | Chaîne de connexion PostgreSQL (`postgresql+psycopg://...`) |
| `JWT_SECRET_KEY` | Clé secrète JWT (obligatoire ≥ 32 caractères en production, jamais commitée) |
| `ALLOWED_ORIGINS` | Liste CORS explicite (ex. `http://localhost:3000`) |
| `DOCUMENT_STORAGE_PATH` | Dossier local de stockage des pièces jointes (confiné anti-traversée, limite 25 Mo par défaut) |
| `COOKIE_SECURE` | `true` en production HTTPS pour le cookie HttpOnly de refresh |

---

## API REST `/api/v1` (17 routeurs — 86 points d'entrée)

| Routeur | Préfixe / Chemins | Nb | Rôle |
| --- | --- | --- | --- |
| `auth.py` | `/auth` (`register`, `login`, `refresh`, `logout`, `me`, `sso-status`) | 6 | Authentification JWT + cookie refresh rotatif |
| `companies.py` | `/companies` (`current`, `members`, `invitations`, `roles`) | 8 | Entreprise, collaborateurs, invitations, matrice RBAC |
| `dashboard.py` | `/dashboard/summary` | 1 | KPI synthétiques filtrés par permissions et chantiers |
| `search.py` | `/search` | 1 | Recherche globale multi-entités isolée par entreprise |
| `contacts.py` | `/contacts` | 5 | Clients, prospects et fournisseurs |
| `projects.py` | `/projects` (incl. `budget`, `profitability`, `overview`, `members`, `history`) | 11 | Chantiers, rentabilité `Decimal`, accès restreint |
| `quotes.py` | `/quotes` (incl. `status`, `convert-to-project`, `convert-to-invoice`) | 8 | Devis, lignes tarifaires, conversions métier |
| `invoices.py` | `/invoices` | 5 | Factures standard / acompte / situation |
| `payments.py` | `/payments` | 3 | Paiements et recalcul automatique du statut facture |
| `milestones.py` | `/milestones` | 4 | Échéancier de facturation / paiement |
| `finance.py` | `/finance/summary`, `/expenses` | 5 | Dépenses, frais généraux et synthèse financière |
| `purchases.py` | `/purchases` (incl. `record-expense`) | 5 | Achats fournisseurs et conversion idempotente en dépense |
| `planning.py` | `/tasks`, `/time-entries` | 8 | Tâches de planning et saisies d'heures MO |
| `documents.py` | `/documents` (upload, liens externes, multi-rattachement, téléchargement) | 6 | Gestion documentaire confinée et anti-traversée |
| `collaboration.py` | `/comments` (incl. `convert-to-task`), `/notifications`, `/audit-logs` | 7 | Commentaires, notifications, journal d'audit |
| `sync.py` | `/sync/push`, `/sync/pull` | 2 | Synchronisation hors connexion idempotente avec conflits optimistes |
| `pro_integration.py` | `/integrations/pro/capabilities` | 1 | Passerelle en lecture seule (aucun couplage actif) |

---

## Logique métier clé

- **Calculs financiers fiables** : `Decimal` arrondi à 2 décimales (`ROUND_HALF_UP`). La marge affichée est explicitement une **marge chantier avant frais généraux et avant impôts** (jamais un bénéfice net réglementaire). Les calculs frontend (`frontend/js/core/store.js`) excluent les `overhead` et alignent `revenueBasis` sur le backend.
- **Anti-double comptabilisation** : la colonne `expenses.source_purchase_id` possède une contrainte `UNIQUE` en base et le service `record_purchase_as_expense` est strictement idempotent (protégé contre les courses concurrentes via rollback + relecture sur `IntegrityError`).
- **Main-d'œuvre réelle** : alimentée par les saisies d'heures (`hours × hourly_rate`) plus d'éventuelles dépenses `labor`.
- **Documents centralisés** : un même document stocké une seule fois peut être rattaché à plusieurs entités (`document_links` avec contrainte d'unicité et contrôle d'appartenance multi-entreprise).
- **Multi-entreprise & sécurité** : isolation stricte par `company_id`, validation des clés étrangères inter-entreprises (anti-IDOR), contrôle d'accès RBAC (y compris sur `/sync` et `/dashboard/summary`), restriction par chantier (`restrict_access` + `project_members`), jeton d'accès Bearer en mémoire JS uniquement, cookie `HttpOnly` rotatif.

---

## Déploiement & dépendances externes

### Déploiement recommandé

1. Provisionner **PostgreSQL 16** managé avec sauvegardes automatiques.
2. Déployer le conteneur `backend/Dockerfile` (utilisateur non-root `appuser`, contrôle de santé `/health`) avec :
   - `APP_ENV=production`
   - `JWT_SECRET_KEY` aléatoire fort (≥ 32 caractères)
   - `COOKIE_SECURE=true` derrière un reverse-proxy **HTTPS**
   - `ALLOWED_ORIGINS` limité à l'origine exacte du frontend déployé
   - un volume persistant pour `DOCUMENT_STORAGE_PATH` (ou un adaptateur objet S3 si multi-instances)
3. Exécuter `alembic upgrade head` lors de chaque mise en production.
4. Déployer `frontend/` derrière un CDN/reverse-proxy HTTPS (en servant `manifest.webmanifest` et `sw.js` sans mise en cache agressive pour `sw.js`).

### Dépendances externes à prévoir avant ouverture publique

- **PostgreSQL 16+** et hébergement HTTPS pour l'API et le frontend.
- **Python 3.11+ / Docker** pour le backend ; **Node.js 20+** uniquement pour la prévisualisation/lint local du frontend.
- **Serveur SMTP / fournisseur transactionnel** pour envoyer réellement les invitations collaborateurs (actuellement stockées en base sans envoi d'e-mail).
- **Stockage objet S3/compatible** recommandé si l'API est déployée sur plusieurs réplicas (stockage disque local confiné par défaut).
- **Logo officiel BâtiSwift** : `frontend/assets/batiswift-logo.svg`, copié à l’identique depuis le projet BâtiSwift classique.
- **OIDC et Agent BTP** : configurer `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, `OIDC_REDIRECT_URI`, `AGENT_BTP_API_URL` et `ECOSYSTEM_API_KEY` dans l'environnement du backend. Le registre central doit accepter la résolution par `auth0_issuer`/`auth0_sub` pour les comptes liés ; vérifier cette compatibilité dans l'environnement Agent BTP déployé avant d'activer le SSO et les droits en production. Sans registre joignable, la consultation reste disponible, mais les mutations payantes sont refusées.

---

## Logo et animations officiels

`frontend/assets/batiswift-logo.svg` et `frontend/assets/icon.svg` reprennent exactement `BatiSwift/assets/logo.svg`. Les animations d’accueil et de navigation sont reprises de `BatiSwift/loading-references/` via `frontend/js/core/loading.js` et `frontend/css/loading.css`. Les anciennes icônes PNG avec monogramme ne sont plus référencées par le manifeste.

---

## Tests et vérifications

### Vérifications exécutables sans PostgreSQL (Node.js 22 + Python 3.11 stdlib)

```bash
npm run lint
npm run build
npm run test:remote
npm run test:store
npm run test:sync
python3 -m compileall -q backend/app backend/alembic backend/tests
python3 -m unittest discover -s backend/tests -p 'test_profitability.py' -v
```

### Tests d'intégration complets à exécuter sur votre poste ou CI

**Linux / macOS :**

```bash
cd backend
alembic upgrade head
pytest -v
```

**Windows (PowerShell) :**

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
alembic upgrade head
pytest -v
```

Pour tester également les migrations et tests d'intégration directement sur PostgreSQL :

```powershell
$env:TEST_DATABASE_URL="postgresql+psycopg://user:password@localhost:5432/batiswift_test"
pytest -v
```

### Tests HTTP réels sur base isolée

Les tests `test:http:integration` et `test:http:sync` utilisent de vraies requêtes HTTP vers FastAPI, pas un `fetch` simulé. Ils créent leurs propres entreprises et données de test. Le bootstrap refuse d'écraser une base existante et n'exécute aucune migration Alembic.

```powershell
# À la racine du dépôt, une seule fois pour initialiser une nouvelle base de test
py scripts/http_test_bootstrap.py

# Dans un second terminal, depuis backend/ (adapter le chemin si nécessaire)
$env:DATABASE_URL="sqlite:///./test_laz_http.db"
$env:APP_ENV="test"
$env:JWT_SECRET_KEY="<cle-de-test-32-caracteres-minimum>"
$env:DOCUMENT_STORAGE_PATH="./storage/test-http"
py -3 -m uvicorn app.main:app --host 127.0.0.1 --port 8001
```

```powershell
# À la racine, pendant que l'API de test est active
$env:LAZ_TEST_API_URL="http://127.0.0.1:8001"
npm run test:http:integration
npm run test:http:sync
```

Ces scripts couvrent l'authentification et le refresh, les CRUD, les conversions, les documents, les commentaires, les paramètres, l'isolation entre entreprises, les dépendances hors ligne, les conflits et la reprise sans doublon. Ils ne doivent jamais être pointés vers une base de production.

> **Limite de vérification** : le contrôle visuel réel dans un navigateur (ordinateur, tablette, smartphone et installation PWA) reste à effectuer sur un poste équipé d'un navigateur. Les tests HTTP et les tests automatisés ne le remplacent pas.

