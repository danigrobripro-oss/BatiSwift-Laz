# Configuration SSO OIDC — identité centrale BâtiSwift

Laz peut authentifier les utilisateurs via le compte central BâtiSwift d'un
fournisseur **OIDC** (authorization code flow + PKCE S256). Le SSO est
**désactivé par défaut** : sans configuration explicite, `/api/v1/auth/sso-status`
répond `enabled:false` et les routes `/auth/sso/*` répondent `503`.

> **Testé uniquement avec un simulateur OIDC local** (`backend/tests/test_sso_oidc.py`,
> vrai serveur HTTP local + vraie signature RS256). Aucun fournisseur réel n'a été
> testé à ce stade.

## Variables d'environnement côté Laz (Render)

| Variable | Obligatoire | Description |
|---|---|---|
| `SSO_ENABLED` | Oui (pour activer) | `true` pour activer le SSO. |
| `OIDC_ISSUER` | Oui | URL de base de l'émetteur OIDC (ex. `https://issuer.exemple.com`). La découverte se fait sur `{issuer}/.well-known/openid-configuration`. |
| `OIDC_CLIENT_ID` | Oui | Identifiant du client Laz chez le fournisseur. |
| `OIDC_CLIENT_SECRET` | Oui | Secret client (échange de code serveur-à-serveur). |
| `OIDC_REDIRECT_URI` | Oui | URI de callback **exactement** telle qu'enregistrée chez le fournisseur (ex. `https://laz.exemple.com/api/v1/auth/sso/callback`). |
| `OIDC_SCOPES` | Non | Défaut `openid email profile`. L'e-mail est indispensable pour la création de compte. |
| `APP_BASE_URL` | Non | URL publique du frontend Laz (cible des redirections du callback, defaut `http://localhost:3000`). En production : `https://laz.exemple.com`. |

En production (`APP_ENV=production`), le démarrage **échoue** si `SSO_ENABLED=true`
et que la configuration OIDC est incomplète (voir `validate_production_config`).

## À configurer côté fournisseur OIDC

1. Enregistrer un client avec :
   - `client_id` / `client_secret` (reportés dans les variables Laz ci-dessus) ;
   - `redirect_uri` identique à `OIDC_REDIRECT_URI` ;
   - scopes autorisés : `openid`, `email`, `profile`.
2. Publier les endpoints de découverte :
   - `/.well-known/openid-configuration` avec `issuer`, `authorization_endpoint`,
     `token_endpoint`, `jwks_uri` ;
   - un JWKS public avec les clés de signature **RS256** (`kid` stable).
3. Émettre des ID tokens contenant au minimum les claims :
   `iss`, `aud` (= `OIDC_CLIENT_ID`), `sub`, `email`, `name`, `nonce`, `iat`, `exp`.
   Laz refuse systématiquement tout token dont la signature, `iss`, `aud`, `exp`,
   `iat` ou `nonce` est invalide.

## Liaison des comptes (jamais sur le seul e-mail)

- L'e-mail de l'ID token n'est utilisé pour une liaison ou une création que si
  `email_verified` est vrai (cohérent avec le flux BâtiSwift central) ;
  sinon le callback refuse avec `reason=email_not_verified`. La connexion
  directe par `sub` déjà lié ne dépend pas de l'e-mail.
- `sub` OIDC déjà connu (`User.ecosystem_subject`) → connexion directe.
- E-mail correspondant à un compte Laz **existant sans** subject → **aucune
  liaison automatique** : un lien de confirmation est émis (valable 30 min) et la
  liaison n'est effective qu'après `POST /api/v1/auth/sso/link/confirm` avec une
  session Laz authentifiée (Bearer) dont l'e-mail correspond.
- E-mail déjà lié à un **autre** `sub` → refus (`account_conflict`), jamais de
  ré-liaison automatique.
- Sinon → création d'un utilisateur Laz rattaché au `sub`, sans mot de passe
  local utilisable. La création d'entreprise reste à faire (voir limits).

Aucun mot de passe n'est synchronisé entre Laz et le fournisseur, et aucun secret
JWT n'est partagé avec un autre service de l'écosystème.

## Tests

```
cd backend && python -m pytest tests/test_sso_oidc.py -v
```

Couvre : flow complet login → callback → session ; refus si mauvaise signature,
`iss`, `aud`, `exp` ou `nonce` invalides ; absence de liaison automatique sur
e-mail (confirmation requise) ; `ecosystem_subject` renseigné à la création ;
`sso-status` enabled seulement si configuré ; refus de démarrer en production
avec SSO activé mais configuration incomplète.

## Points non terminés

- **Création d'entreprise pour les nouveaux comptes SSO** : un utilisateur créé
  via SSO sans espace entreprise est redirigé vers `?sso=no_workspace` ; le
  parcours de création/rejoindre une entreprise pour ces comptes reste à finaliser.
- **Confirmation par e-mail** : non implémentée (choix retenu : confirmation via
  endpoint protégé avec session Laz authentifiée, plus simple et sûr).
- Seul le **simulateur OIDC local** est testé ; un essai avec le fournisseur
  central réel reste à faire avant mise en production.
