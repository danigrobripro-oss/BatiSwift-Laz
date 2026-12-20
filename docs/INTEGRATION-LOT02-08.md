# Intégration du pack modules Laz

## Fichiers
- `frontend/index.html` : shell du Lot 01, avec chargement des nouveaux modules.
- `frontend/css/laz-modules.css` : styles complémentaires.
- `frontend/js/laz-modules.js` : vues métier et interactions locales.
- `frontend/js/app.js` : navigation du shell mise à jour.

## Intégration
Remplacer les fichiers `index.html` et `js/app.js` du Lot 01, puis ajouter `css/laz-modules.css` et `js/laz-modules.js`. Ne pas supprimer `css/laz.css`.

## Raccordement backend à faire
Remplacer les jeux de données en mémoire par des appels API authentifiés et scopés par entreprise. Prévoir validation serveur, permissions par action, journal d'audit, gestion des erreurs, pagination et tests E2E. Les montants, dates et statuts de démonstration ne sont pas des données réelles.
