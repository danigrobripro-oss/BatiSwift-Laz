# Intégration du lot 01 dans le dépôt BâtiSwift Laz

## Ce qui est livré

- Coque responsive desktop/tablette/mobile.
- Navigation latérale et groupes repliables.
- Header, recherche visuelle, cloche et panneau de notifications.
- Tableau de bord avec chantiers, priorités, activité et prochaines interventions.
- Panneau d'actions rapides.

## Ce qui est réellement interactif

- Ouverture/fermeture du menu mobile.
- Repli des rubriques de navigation.
- Ouverture/fermeture du panneau notifications.
- Marquage visuel des notifications comme lues (état local à la page).
- Ouverture/fermeture du panneau d'actions rapides.
- Raccourci Ctrl/Cmd + K pour focaliser la recherche.

## Ce qui n'est pas encore connecté

Les chiffres, chantiers, noms, activités et notifications affichés sont des données de démonstration. Les actions rapides affichent un retour d'information mais ne créent pas encore de données. Les liens vers les futurs modules indiquent leur destination mais les pages correspondantes seront livrées dans les lots suivants.

## Consignes pour l'intégrateur

1. Comparer ce lot à l'arborescence et au routeur réellement présents dans le dépôt avant copie.
2. Ne pas écraser `frontend/index.html`, le routeur, les styles ou le bootstrap existants sans les lire et établir un plan de fusion.
3. Réutiliser la coque et les composants déjà présents s'ils remplissent le même rôle.
4. Remplacer les données de présentation par les réponses des endpoints existants, sans inventer de routes API.
5. Respecter les contrôles d'accès côté backend ; masquer un bouton côté frontend ne constitue pas une permission.
6. Vérifier le chemin des SVG officiels et les intégrer lorsqu'ils seront fournis. Le monogramme provisoire « B » ne remplace pas le logo officiel.
7. Charger les styles Laz dans l'ordre contrôlé par le point d'entrée, et vérifier les collisions CSS avant fusion.

## Contrats backend à raccorder ultérieurement

Le tableau de bord aura besoin, selon les routes réellement existantes, d'agrégats ou de listes paginées pour : chantiers en cours, devis à suivre, factures à encaisser, dépenses, tâches prioritaires, activité récente et planning à venir. Aucun endpoint n'est présumé dans ce lot.
