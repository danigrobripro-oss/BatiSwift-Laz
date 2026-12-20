/**
 * Vue : Aide & tutoriels (avec guides pratiques réels et statut d'intégration BâtiSwift Pro)
 */

import { esc } from '../core/security.js';
import { icon } from '../core/icons.js';
import { pageShell, panel, openModal } from '../core/ui.js';

const GUIDES = [
  {
    id: 'start',
    title: 'Bien démarrer',
    summary: 'Configurer votre entreprise, vos préférences régionales et votre premier chantier.',
    steps: [
      'Renseignez le nom, la devise, le fuseau horaire et le modèle de document dans Paramètres.',
      'Ajoutez vos premiers clients et fournisseurs dans Contacts (une fiche peut avoir les deux rôles).',
      'Créez un chantier ou transformez un devis accepté en chantier.',
    ],
  },
  {
    id: 'quotes',
    title: 'Créer un devis et le convertir',
    summary: 'Éditeur ligne par ligne avec aperçu en direct, impression et conversion.',
    steps: [
      'Ouvrez Devis → Nouveau devis pour accéder à l’éditeur en écran partagé.',
      'Ajoutez prestations ou matériaux avec quantités, unités et prix unitaires.',
      'Passez le statut à « Accepté », puis cliquez sur « Créer un chantier » ou « Facturer ».',
    ],
  },
  {
    id: 'profitability',
    title: 'Suivre la rentabilité chantier',
    summary: 'Comprendre la marge avant frais généraux et éviter le double comptage.',
    steps: [
      'Renseignez le budget prévisionnel (revenus, matériaux, main-d’œuvre, heures, sous-traitance).',
      'Convertissez un achat reçu en dépense via le bouton dédié : le lien idempotent empêche tout doublon.',
      'Enregistrez vos heures d’équipe dans la fiche chantier ou le planning pour alimenter le coût main-d’œuvre.',
    ],
  },
  {
    id: 'offline',
    title: 'PWA & mode hors connexion',
    summary: 'Installer Laz sur mobile et comprendre la file de synchronisation.',
    steps: [
      'Utilisez le bouton « Installer Laz » (ou Partager → Sur l’écran d’accueil sur iOS Safari).',
      'Les saisies locales sont sauvegardées dans IndexedDB et mises en file d’attente.',
      'Une fois connecté au backend FastAPI, les opérations sont synchronisées avec détection des conflits.',
    ],
  },
  {
    id: 'backend',
    title: 'Connecter le backend FastAPI',
    summary: 'Raccorder cette interface au serveur Python / PostgreSQL du dépôt.',
    steps: [
      'Démarrez backend/ avec Docker Compose (PostgreSQL 16 + Alembic + FastAPI).',
      'Renseignez l’URL (ex. http://localhost:8000) dans Paramètres → Backend & Sécurité.',
      'Connectez-vous via l’écran d’authentification pour charger les données isolées de votre entreprise.',
    ],
  },
  {
    id: 'pro',
    title: 'Indépendance vis-à-vis de l’IA',
    summary: 'BâtiSwift Laz fonctionne intégralement sans IA ni clé API externe.',
    steps: [
      'Toutes les fonctions de gestion (devis, factures, chantiers, rentabilité, planning) sont natives.',
      'L’agent BâtiSwift Pro pourra ultérieurement consommer les endpoints /api/v1/integrations/pro/*.',
      'Aucune action sensible ne sera automatisée sans permission explicite et confirmation.',
    ],
  },
];

export function renderHelp(container) {
  container.innerHTML = `
    ${pageShell('ACCOMPAGNEMENT', 'Aide & tutoriels', 'Guides pratiques pour prendre en main BâtiSwift Laz sans jargon.')}
    <div class="settings-grid">
      ${GUIDES.map(
        (g) => `
        <section class="panel setting-card">
          <span class="setting-symbol">${icon('help', 16)}</span>
          <h2>${esc(g.title)}</h2>
          <p>${esc(g.summary)}</p>
          <button type="button" class="text-button" data-open-guide="${esc(g.id)}">Lire le guide ${icon('arrowRight', 13)}</button>
        </section>`
      ).join('')}
    </div>
    ${panel(
      'Raccourcis clavier utiles',
      'Gagnez du temps sur ordinateur.',
      `<ul class="module-list">
        <li><strong>Ctrl / Cmd + K</strong> : ouvrir ou focaliser la recherche globale.</li>
        <li><strong>Échap</strong> : fermer la modale active, le menu mobile ou les notifications.</li>
      </ul>`
    )}
  `;

  container.querySelectorAll('[data-open-guide]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const g = GUIDES.find((x) => x.id === btn.dataset.openGuide);
      if (!g) return;
      openModal({
        eyebrow: 'GUIDE PRATIQUE',
        title: g.title,
        size: 'md',
        bodyHtml: `<p class="modal-copy">${esc(g.summary)}</p><ol class="module-list">${g.steps.map((s) => `<li>${esc(s)}</li>`).join('')}</ol>`,
        footerHtml: `<div class="form-actions"><button type="button" class="button button-primary" data-modal-close>Fermer</button></div>`,
      });
    });
  });
}
