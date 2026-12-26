# Control-plane d'administration Laz

Le control-plane Laz (`/api/v1/admin/ecosystem`) est une API serveur à serveur
dédiée à BâtiAdmin. Il est authentifié par une clé distincte (`X-Admin-Key`,
paramètre `LAZ_ADMIN_API_KEY`), indépendante des jetons Pro et du registre
central. Il n'expose **aucune donnée métier privée** (clients, devis, factures,
chantiers, documents) : uniquement des identifiants, des rôles, des statuts,
le plan et la santé.

## Endpoints

| Méthode | Chemin | Description |
| --- | --- | --- |
| GET | `/companies` | Liste bornée des entreprises (métadonnées). |
| GET | `/companies/{company_id}/access` | Appartenances d'une entreprise (incl. `membership_id`). |
| GET | `/companies/{company_id}/entitlements` | Projection publique bornée des droits (lecture seule). |
| GET | `/health`, `/integrations` | Santé et état des intégrations Pro. |
| PATCH | `/companies/{company_id}/access/{membership_id}` | **Mutation administrative bornée** d'une appartenance. |

## Mutation PATCH access

Corps JSON : `{ "role"?: "admin"|"manager"|"member", "is_active"?: boolean }`
(au moins un champ requis).

Sécurité et bornes :

- **Authentification** : en-tête `X-Admin-Key` (comparaison à temps constant,
  503 si la clé n'est pas configurée — fail-closed).
- **Rôles autorisés** : `admin`, `manager`, `member`. Le rôle `owner` n'est
  **pas gérable** via le control-plane (`ROLE_NOT_ALLOWED`).
- **Validation membership/entreprise** : l'entreprise et l'appartenance doivent
  exister et être liées ; toute autre combinaison répond 404
  (`COMPANY_NOT_FOUND` / `MEMBERSHIP_NOT_FOUND`), sans fuite d'existence entre
  entreprises (isolation).
- **Confirmation sensible** : toute mutation effective requiert l'en-tête
  `X-Admin-Confirm: confirm` (`CONFIRMATION_REQUIRED`). Côté BâtiAdmin, cet
  en-tête est précédé d'une réauthentification WebAuthn récente
  (`X-Reauth-Token`). Une requête no-op (valeurs identiques à l'existant) est
  renvoyée sans confirmation ni audit.
- **Garde-fou du dernier propriétaire** : le dernier propriétaire actif d'une
  entreprise ne peut pas être rétrogradé ou désactivé (409
  `LAST_OWNER_REQUIRED`).
- **Audit** : chaque mutation effective écrit une entrée `AuditLog`
  (`admin.membership.update`) avec les rôles/statuts avant/après.
- **Réponse** : `company_id`, `membership_id`, `user_id`, `role`, `is_active`
  uniquement.

## Entitlements : pas de mutation (choix documenté)

Aucune mutation d'entitlements n'est exposée sur le control-plane, y compris
via le proxy BâtiAdmin. **Le registre central reste la source de vérité des
droits** (facturation via `app.services.entitlements`) :

- éviter une double source de vérité et des dérives de synchronisation entre
  le control-plane et la facturation ;
- les entitlements du control-plane sont une **projection en lecture seule**,
  bornée aux clés publiques (`pro_active`, `laz_active`, `plan`, `max_users`,
  `current_period_end`, `cancel_at_period_end`) ;
- toute modification de droits doit passer par le registre central.
