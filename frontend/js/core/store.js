/**
 * BâtiSwift Laz — Store centralisé, moteur de calcul financier & file de sync hors connexion
 *
 * IMPORTANT :
 * - En l'absence de connexion au backend FastAPI, l'espace démarre vide.
 *   Les données fictives de démonstration ne sont chargées que sur action explicite
 *   et restent étiquetées comme local, jamais comme des données PostgreSQL.
 * - Les mutations en ligne utilisent les endpoints REST dédiés. Les mutations hors ligne
 *   sont conservées dans `syncQueue` ; `/sync/push` n'est plus utilisé pour les créations.
 * - Les formules financières (marge prévisionnelle/réelle, anti-double comptage achats/dépenses,
 *   main-d'œuvre issue des heures) sont identiques à `backend/app/services/profitability.py`.
 */

import { uid, roundMoney, toNumber } from './security.js';
import { setLocalePrefs } from './i18n.js';
import { api, getApiStatus, setAccessToken } from './api.js';
import {
  applyRemoteMutation,
  fetchRemoteEntity,
  fetchRemoteWorkspace,
  isRemoteMutationSupported,
  mapRemoteEntity,
} from './remote.js';
import {
  confirmedIdMap,
  nextQueuePosition,
  normalizeSyncQueue,
  resultEntityForMutation,
  rewriteQueueReferences,
} from './sync.js';

const IDB_NAME = 'batiswift_laz_offline';
const IDB_VERSION = 1;
const IDB_STORE_STATE = 'workspace_state';
const IDB_STORE_QUEUE = 'sync_queue';
// Ancienne clé unique (avant isolation par session) — conservée uniquement pour la migration.
const STATE_KEY = 'current';
// Pointeur vers la clé de workspace_state de la session courante (non sensible).
const SESSION_POINTER_KEY = 'session_current';
// Clé unique réservée à l'aperçu local non authentifié (mode dev / local-preview).
const LOCAL_PREVIEW_SESSION_KEY = 'local-preview';

// ---------- RBAC Matrix (miroir de backend/app/core/permissions.py) ----------
export const ROLE_LABELS = {
  owner: 'Propriétaire',
  admin: 'Administrateur',
  manager: 'Responsable chantier',
  member: 'Collaborateur',
};

export const PERMISSION_MODULES = [
  'dashboard',
  'contacts',
  'quotes',
  'invoices',
  'payments',
  'projects',
  'profitability',
  'finance',
  'purchases',
  'planning',
  'documents',
  'collaboration',
  'settings',
];

export const DEFAULT_ROLE_PERMISSIONS = {
  owner: Object.fromEntries(PERMISSION_MODULES.map((m) => [m, ['view', 'create', 'edit', 'delete', 'admin']])),
  admin: Object.fromEntries(PERMISSION_MODULES.map((m) => [m, ['view', 'create', 'edit', 'delete', m === 'settings' ? 'admin' : 'edit']])),
  manager: {
    dashboard: ['view'],
    contacts: ['view', 'create', 'edit'],
    quotes: ['view', 'create', 'edit'],
    invoices: ['view'],
    payments: ['view'],
    projects: ['view', 'create', 'edit'],
    profitability: ['view'],
    finance: ['view', 'create'],
    purchases: ['view', 'create', 'edit'],
    planning: ['view', 'create', 'edit', 'delete'],
    documents: ['view', 'create', 'edit'],
    collaboration: ['view', 'create', 'edit'],
    settings: ['view'],
  },
  member: {
    dashboard: ['view'],
    contacts: ['view'],
    quotes: [],
    invoices: [],
    payments: [],
    projects: ['view'],
    profitability: [],
    finance: [],
    purchases: ['view', 'create'],
    planning: ['view', 'create', 'edit'],
    documents: ['view', 'create'],
    collaboration: ['view', 'create'],
    settings: [],
  },
};

const LAZ_PAID_MODULES = new Set([
  'contacts',
  'quotes',
  'invoices',
  'payments',
  'projects',
  'profitability',
  'finance',
  'purchases',
  'planning',
  'documents',
  'collaboration',
]);

export function canAccess(state, moduleName, action = 'view') {
  const role = state?.session?.role || 'owner';
  const matrix = state?.rolePermissions?.[role] || DEFAULT_ROLE_PERMISSIONS[role] || {};
  const allowed = matrix[moduleName] || [];
  const roleAllows = allowed.includes(action) || allowed.includes('admin');
  const subscription = state?.session?.subscription;
  if (
    roleAllows &&
    action !== 'view' &&
    LAZ_PAID_MODULES.has(moduleName) &&
    state?.session?.authenticated === true &&
    subscription?.registryStatus === 'available' &&
    subscription.lazActive !== true
  ) {
    return false;
  }
  return roleAllows;
}

export function visibleProjects(state) {
  const role = state?.session?.role || 'owner';
  const userId = state?.session?.userId;
  if (role === 'owner' || role === 'admin') return state.projects;
  if (role === 'manager') {
    return state.projects.filter(
      (p) => p.managerId === userId || (p.assignedMemberIds || []).includes(userId) || !p.restrictAccess
    );
  }
  return state.projects.filter((p) => (p.assignedMemberIds || []).includes(userId));
}

// ---------- Initial empty or demo workspace ----------
export function createEmptyState() {
  return {
    meta: {
      isDemoData: false,
      version: 2,
      updatedAt: new Date().toISOString(),
    },
    session: {
      userId: 'usr_owner',
      name: 'Compte entreprise',
      email: '',
      role: 'owner',
      authenticated: false,
    },
    company: {
      id: 'cmp_default',
      name: 'Mon entreprise',
      trade: '',
      address: '',
      email: '',
      phone: '',
      website: '',
      registration: '',
      prefs: {
        language: 'fr',
        currency: 'EUR',
        dateFormat: 'fr-FR',
        numberFormat: 'fr-FR',
        timezone: 'Europe/Paris',
        unitSystem: 'metric',
      },
      docTemplate: {
        accentColor: '#2C1B38',
        headerNote: '',
        footerNote: 'Validité du devis : 30 jours. Conditions générales applicables.',
        paymentTerms: '30 % à la commande, solde à réception.',
        showLogoMonogram: true,
      },
    },
    rolePermissions: structuredClone(DEFAULT_ROLE_PERMISSIONS),
    members: [
      { id: 'usr_owner', name: 'Compte entreprise', email: '', role: 'owner', hourlyRate: 0, status: 'active' },
    ],
    contacts: [],
    projects: [],
    quotes: [],
    invoices: [],
    payments: [],
    milestones: [],
    expenses: [],
    purchases: [],
    tasks: [],
    timeEntries: [],
    documents: [],
    comments: [],
    notifications: [],
    auditLogs: [],
    syncConflicts: [],
  };
}

export function createPreviewSampleState() {
  const now = new Date();
  const iso = (daysOffset = 0) => new Date(now.getTime() + daysOffset * 86400000).toISOString();
  const dStr = (daysOffset = 0) => new Date(now.getTime() + daysOffset * 86400000).toISOString().slice(0, 10);

  return {
    meta: {
      isDemoData: true,
      version: 2,
      updatedAt: now.toISOString(),
    },
    session: {
      userId: 'usr_owner',
      name: 'Direction Générale',
      email: 'direction@batiswift-demo.local',
      role: 'owner',
      authenticated: false,
    },
    company: {
      id: 'cmp_preview',
      name: 'Bâtiment & Travaux (Aperçu)',
      trade: 'Rénovation & Électricité',
      address: '14 Rue de l’Industrie, 44000 Nantes',
      email: 'contact@entreprise-demo.local',
      phone: '02 40 00 00 00',
      website: '',
      registration: 'Exemple local',
      prefs: {
        language: 'fr',
        currency: 'EUR',
        dateFormat: 'fr-FR',
        numberFormat: 'fr-FR',
        timezone: 'Europe/Paris',
        unitSystem: 'metric',
      },
      docTemplate: {
        accentColor: '#2C1B38',
        headerNote: 'BâtiSwift Laz — Modèle commercial personnalisable',
        footerNote: 'Devis valable 30 jours. Acompte de 30 % à la commande. Aucun moteur fiscal intégré.',
        paymentTerms: 'Virement bancaire à 30 jours fin de mois.',
        showLogoMonogram: true,
      },
    },
    rolePermissions: structuredClone(DEFAULT_ROLE_PERMISSIONS),
    members: [
      { id: 'usr_owner', name: 'Direction Générale', email: 'direction@entreprise-demo.local', role: 'owner', hourlyRate: 58, status: 'active' },
      { id: 'usr_marie', name: 'Marie Laurent', email: 'marie@entreprise-demo.local', role: 'manager', hourlyRate: 48, status: 'active' },
      { id: 'usr_thomas', name: 'Thomas Bernard', email: 'thomas@entreprise-demo.local', role: 'member', hourlyRate: 38, status: 'active' },
    ],
    contacts: [
      { id: 'cnt_1', name: 'SCI Horizon', company: 'SCI Horizon', type: 'client', email: 'gestion@sci-horizon.local', phone: '02 40 00 00 03', address: '8 Quai de la Fosse, Nantes', notes: 'Client récurrent rénovation bureaux.' },
      { id: 'cnt_2', name: 'Atelier Martin', company: 'Atelier Martin', type: 'client', email: 'contact@atelier-martin.local', phone: '02 40 00 00 01', address: '22 Rue Pasteur, Rezé', notes: 'Travaux électriques et conformité.' },
      { id: 'cnt_3', name: 'Maison Vallet', company: 'Particulier', type: 'client', email: 'vallet@demo.local', phone: '06 11 22 33 44', address: '5 Allée des Chênes, Vertou', notes: 'Rénovation complète rez-de-chaussée.' },
      { id: 'cnt_4', name: 'Négoce Atlantique', company: 'Négoce Atlantique', type: 'supplier', email: 'ventes@negoce-atlantique.local', phone: '02 40 00 00 02', address: 'ZI La Chapelle, Nantes', notes: 'Fournisseur gros œuvre et matériaux.' },
      { id: 'cnt_5', name: 'Elec Pro Ouest', company: 'Elec Pro Ouest', type: 'both', email: 'commandes@elecpro.local', phone: '02 40 00 00 05', address: '11 Bd Jules Verne, Nantes', notes: 'Fournisseur principal matériel électrique (également client maintenance).' },
    ],
    projects: [
      {
        id: 'prj_1',
        name: 'Résidence des Pins',
        type: 'Rénovation',
        clientId: 'cnt_1',
        address: '12 Avenue des Pins, Nantes',
        startDate: dStr(-35),
        endDate: dStr(20),
        status: 'En cours',
        progress: 72,
        managerId: 'usr_marie',
        assignedMemberIds: ['usr_owner', 'usr_marie', 'usr_thomas'],
        restrictAccess: true,
        description: 'Rénovation complète des parties communes et remise à neuf éclairage.',
        sourceQuoteId: null,
        budget: {
          plannedRevenue: 48000,
          materials: 15000,
          labor: 13500,
          plannedHours: 290,
          subcontract: 6000,
          other: 2000,
        },
        statusHistory: [
          { status: 'À préparer', at: iso(-42), by: 'Direction Générale' },
          { status: 'Planifié', at: iso(-38), by: 'Marie Laurent' },
          { status: 'En cours', at: iso(-35), by: 'Marie Laurent' },
        ],
        version: 3,
      },
      {
        id: 'prj_2',
        name: 'Bureaux Métropole',
        type: 'Électricité',
        clientId: 'cnt_2',
        address: '40 Route de Pornic, Rezé',
        startDate: dStr(-20),
        endDate: dStr(18),
        status: 'En cours',
        progress: 48,
        managerId: 'usr_marie',
        assignedMemberIds: ['usr_owner', 'usr_marie', 'usr_thomas'],
        restrictAccess: true,
        description: 'Tableau électrique principal, câblage RJ45 et éclairage LED.',
        sourceQuoteId: 'quo_2',
        budget: {
          plannedRevenue: 32500,
          materials: 10500,
          labor: 9200,
          plannedHours: 210,
          subcontract: 3000,
          other: 1200,
        },
        statusHistory: [
          { status: 'Planifié', at: iso(-25), by: 'Direction Générale' },
          { status: 'En cours', at: iso(-20), by: 'Marie Laurent' },
        ],
        version: 2,
      },
      {
        id: 'prj_3',
        name: 'Maison Vallet',
        type: 'Rénovation complète',
        clientId: 'cnt_3',
        address: '5 Allée des Chênes, Vertou',
        startDate: dStr(5),
        endDate: dStr(60),
        status: 'À préparer',
        progress: 10,
        managerId: 'usr_owner',
        assignedMemberIds: ['usr_owner'],
        restrictAccess: true,
        description: 'Démolition cloisons, isolation, électricité et finitions.',
        sourceQuoteId: null,
        budget: {
          plannedRevenue: 18500,
          materials: 6000,
          labor: 5800,
          plannedHours: 130,
          subcontract: 1200,
          other: 500,
        },
        statusHistory: [
          { status: 'À préparer', at: iso(-3), by: 'Direction Générale' },
        ],
        version: 1,
      },
    ],
    quotes: [
      {
        id: 'quo_1',
        reference: 'DEV-2026-024',
        clientId: 'cnt_3',
        projectId: 'prj_3',
        object: 'Extension & cuisine ouverte',
        status: 'À envoyer',
        createdAt: dStr(-2),
        validUntil: dStr(28),
        notes: 'Sous réserve de validation du planning de livraison.',
        lines: [
          { id: 'ql_1', type: 'service', description: 'Démolition cloison non porteuse et évacuation', qty: 1, unit: 'forfait', unitPrice: 2400 },
          { id: 'ql_2', type: 'material', description: 'Isolation laine minérale & plaques de plâtre', qty: 65, unit: 'm²', unitPrice: 48 },
          { id: 'ql_3', type: 'service', description: 'Installation électrique cuisine & spots LED', qty: 1, unit: 'forfait', unitPrice: 4850 },
        ],
        version: 1,
      },
      {
        id: 'quo_2',
        reference: 'DEV-2026-018',
        clientId: 'cnt_2',
        projectId: 'prj_2',
        object: 'Installation électrique bureaux',
        status: 'Accepté',
        createdAt: dStr(-28),
        validUntil: dStr(2),
        notes: 'Devis accepté et converti en chantier Bureaux Métropole.',
        lines: [
          { id: 'ql_4', type: 'material', description: 'Coffret TGBT & appareillage modulaire', qty: 1, unit: 'lot', unitPrice: 6800 },
          { id: 'ql_5', type: 'service', description: 'Tirage câbles et pose luminaires LED', qty: 1, unit: 'forfait', unitPrice: 5800 },
        ],
        version: 2,
      },
      {
        id: 'quo_3',
        reference: 'DEV-2026-015',
        clientId: 'cnt_1',
        projectId: 'prj_1',
        object: 'Remise aux normes éclairage',
        status: 'Envoyé',
        createdAt: dStr(-8),
        validUntil: dStr(22),
        notes: 'En attente de retour du syndic.',
        lines: [
          { id: 'ql_6', type: 'service', description: 'Remplacement blocs secours et détecteurs', qty: 14, unit: 'u', unitPrice: 320 },
          { id: 'ql_7', type: 'material', description: 'Luminaires étanches IP65', qty: 18, unit: 'u', unitPrice: 235 },
        ],
        version: 1,
      },
    ],
    invoices: [
      {
        id: 'inv_1',
        reference: 'FAC-2026-031',
        clientId: 'cnt_2',
        projectId: 'prj_2',
        quoteId: 'quo_2',
        type: 'intermediate',
        object: 'Situation n°1 — Bureaux Métropole',
        status: 'En retard',
        issuedAt: dStr(-40),
        dueDate: dStr(-10),
        lines: [
          { id: 'il_1', description: 'Avancement matériel & tableau TGBT', qty: 1, unit: 'lot', unitPrice: 12600 },
        ],
        version: 1,
      },
      {
        id: 'inv_2',
        reference: 'FAC-2026-030',
        clientId: 'cnt_1',
        projectId: 'prj_1',
        quoteId: null,
        type: 'deposit',
        object: 'Acompte travaux — Résidence des Pins',
        status: 'Partiellement payée',
        issuedAt: dStr(-22),
        dueDate: dStr(8),
        lines: [
          { id: 'il_2', description: 'Acompte démarrage chantier 30 %', qty: 1, unit: 'forfait', unitPrice: 14400 },
        ],
        version: 1,
      },
      {
        id: 'inv_3',
        reference: 'FAC-2026-029',
        clientId: 'cnt_3',
        projectId: 'prj_3',
        quoteId: null,
        type: 'deposit',
        object: 'Acompte étude & préparation',
        status: 'Payée',
        issuedAt: dStr(-15),
        dueDate: dStr(-2),
        lines: [
          { id: 'il_3', description: 'Préparation et plans d’exécution', qty: 1, unit: 'forfait', unitPrice: 4200 },
        ],
        version: 1,
      },
    ],
    payments: [
      { id: 'pay_1', invoiceId: 'inv_2', date: dStr(-12), amount: 9150, method: 'Virement', reference: 'VIR-2026-881', note: 'Premier règlement acompte' },
      { id: 'pay_2', invoiceId: 'inv_3', date: dStr(-5), amount: 4200, method: 'Carte', reference: 'CB-4091', note: 'Soldé' },
    ],
    milestones: [
      { id: 'mls_1', clientId: 'cnt_3', projectId: 'prj_3', invoiceId: null, label: 'Acompte démarrage travaux', type: 'Acompte', amount: 5550, dueDate: dStr(5), status: 'À venir' },
      { id: 'mls_2', clientId: 'cnt_1', projectId: 'prj_1', invoiceId: 'inv_2', label: 'Solde situation intermédiaire', type: 'Intermédiaire', amount: 5250, dueDate: dStr(8), status: 'À venir' },
      { id: 'mls_3', clientId: 'cnt_2', projectId: 'prj_2', invoiceId: 'inv_1', label: 'Règlement FAC-2026-031', type: 'Intermédiaire', amount: 12600, dueDate: dStr(-10), status: 'En retard' },
    ],
    purchases: [
      { id: 'pur_1', reference: 'ACH-026', supplierId: 'cnt_4', projectId: 'prj_1', description: 'Matériaux plâtrerie & isolation', qty: 1, unit: 'lot', amount: 4280, status: 'Commandé', date: dStr(-3), expenseId: null },
      { id: 'pur_2', reference: 'ACH-025', supplierId: 'cnt_5', projectId: 'prj_2', description: 'Câbles R2V & goulottes', qty: 1, unit: 'lot', amount: 3650, status: 'Reçu', date: dStr(-10), expenseId: 'exp_1' },
      { id: 'pur_3', reference: 'ACH-024', supplierId: 'cnt_4', projectId: null, description: 'Consommables atelier (non affecté)', qty: 1, unit: 'lot', amount: 320, status: 'Reçu', date: dStr(-14), expenseId: 'exp_2' },
    ],
    expenses: [
      { id: 'exp_1', projectId: 'prj_2', supplierId: 'cnt_5', category: 'materials', label: 'Câbles R2V & goulottes (ACH-025)', amount: 3650, date: dStr(-10), sourcePurchaseId: 'pur_2', note: 'Converti depuis l’achat ACH-025' },
      { id: 'exp_2', projectId: null, supplierId: 'cnt_4', category: 'overhead', label: 'Consommables atelier (ACH-024)', amount: 320, date: dStr(-14), sourcePurchaseId: 'pur_3', note: 'Frais généraux non affectés' },
      { id: 'exp_3', projectId: 'prj_1', supplierId: 'cnt_4', category: 'materials', label: 'Enduits, peintures et profilés', amount: 11800, date: dStr(-18), sourcePurchaseId: null, note: '' },
      { id: 'exp_4', projectId: 'prj_1', supplierId: null, category: 'subcontract', label: 'Pose menuiseries intérieures', amount: 4600, date: dStr(-12), sourcePurchaseId: null, note: '' },
      { id: 'exp_5', projectId: 'prj_1', supplierId: 'cnt_5', category: 'materials', label: 'Appareillage complémentaire (imprévu)', amount: 4250, date: dStr(-4), sourcePurchaseId: null, note: 'Supplément tableau' },
      { id: 'exp_6', projectId: 'prj_2', supplierId: null, category: 'other', label: 'Location échafaudage roulant', amount: 890, date: dStr(-9), sourcePurchaseId: null, note: '' },
    ],
    tasks: [
      { id: 'tsk_1', title: 'Réception matériaux isolation', projectId: 'prj_1', assigneeId: 'usr_thomas', date: dStr(1), type: 'Livraison', priority: 'high', status: 'À faire', notes: 'Contrôler quantités avant signature du bon.' },
      { id: 'tsk_2', title: 'Visite client validation plans', projectId: 'prj_3', assigneeId: 'usr_owner', date: dStr(2), type: 'Rendez-vous', priority: 'medium', status: 'Planifiée', notes: 'Apporter échantillons.' },
      { id: 'tsk_3', title: 'Contrôle installation tableau', projectId: 'prj_2', assigneeId: 'usr_marie', date: dStr(3), type: 'Équipe', priority: 'high', status: 'En cours', notes: 'Vérifier repérage circuits.' },
      { id: 'tsk_4', title: 'Relancer devis SCI Horizon', projectId: 'prj_1', assigneeId: 'usr_owner', date: dStr(-1), type: 'Relance', priority: 'high', status: 'À faire', notes: 'DEV-2026-015.' },
    ],
    timeEntries: [
      { id: 'tim_1', projectId: 'prj_1', memberId: 'usr_marie', date: dStr(-5), hours: 42, hourlyRate: 48, note: 'Pilotage et réception lots' },
      { id: 'tim_2', projectId: 'prj_1', memberId: 'usr_thomas', date: dStr(-4), hours: 95, hourlyRate: 38, note: 'Pose plâtrerie & reprise électricité' },
      { id: 'tim_3', projectId: 'prj_2', memberId: 'usr_thomas', date: dStr(-3), hours: 54, hourlyRate: 38, note: 'Tirage câbles bureaux' },
      { id: 'tim_4', projectId: 'prj_2', memberId: 'usr_marie', date: dStr(-2), hours: 18, hourlyRate: 48, note: 'Contrôle sécurité et plans' },
    ],
    documents: [
      {
        id: 'doc_1',
        name: 'Plan électrique niveau 1.pdf',
        type: 'Plan',
        source: 'external',
        externalUrl: 'https://example.com/plan-electrique-n1.pdf',
        sizeLabel: 'Lien externe',
        uploadedAt: iso(-5),
        uploadedBy: 'Marie Laurent',
        links: [
          { entityType: 'project', entityId: 'prj_2' },
          { entityType: 'contact', entityId: 'cnt_2' },
        ],
      },
      {
        id: 'doc_2',
        name: 'Bon de livraison Négoce 026.pdf',
        type: 'Justificatif',
        source: 'local',
        externalUrl: '',
        sizeLabel: 'Aperçu métadonnée',
        uploadedAt: iso(-2),
        uploadedBy: 'Thomas Bernard',
        links: [
          { entityType: 'project', entityId: 'prj_1' },
          { entityType: 'purchase', entityId: 'pur_1' },
        ],
      },
    ],
    comments: [
      {
        id: 'com_1',
        entityType: 'project',
        entityId: 'prj_1',
        parentId: null,
        authorId: 'usr_marie',
        authorName: 'Marie Laurent',
        body: 'Écart détecté sur le budget matériaux suite à l’appareillage complémentaire. @Direction merci de valider l’avenant.',
        reactions: { '👍': 1 },
        createdAt: iso(-1),
      },
      {
        id: 'com_2',
        entityType: 'project',
        entityId: 'prj_1',
        parentId: 'com_1',
        authorId: 'usr_owner',
        authorName: 'Direction Générale',
        body: 'Bien vu, je prépare le chiffrage des travaux supplémentaires.',
        reactions: {},
        createdAt: iso(0),
      },
    ],
    notifications: [
      { id: 'ntf_1', kind: 'alert', title: 'Budget matériaux dépassé', body: 'Résidence des Pins : dépenses matériaux supérieures au prévisionnel.', targetPage: 'projectDetail', targetId: 'prj_1', read: false, createdAt: iso(0) },
      { id: 'ntf_2', kind: 'quote', title: 'Devis à envoyer', body: 'DEV-2026-024 · Maison Vallet', targetPage: 'quotes', targetId: 'quo_1', read: false, createdAt: iso(-1) },
      { id: 'ntf_3', kind: 'invoice', title: 'Facture en retard', body: 'FAC-2026-031 · Atelier Martin', targetPage: 'invoices', targetId: 'inv_1', read: false, createdAt: iso(-3) },
    ],
    auditLogs: [
      { id: 'aud_1', action: 'quote.created', summary: 'Création du devis DEV-2026-024 (Maison Vallet)', actor: 'Direction Générale', createdAt: iso(-2) },
      { id: 'aud_2', action: 'time.logged', summary: '95 h enregistrées sur Résidence des Pins', actor: 'Thomas Bernard', createdAt: iso(-4) },
      { id: 'aud_3', action: 'purchase.converted', summary: 'Achat ACH-025 converti en dépense sans doublon', actor: 'Marie Laurent', createdAt: iso(-10) },
    ],
    syncConflicts: [],
  };
}

// ---------- IndexedDB helper ----------
function openDb() {
  return new Promise((resolve, reject) => {
    if (typeof indexedDB === 'undefined') {
      reject(new Error('IndexedDB indisponible'));
      return;
    }
    const req = indexedDB.open(IDB_NAME, IDB_VERSION);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(IDB_STORE_STATE)) db.createObjectStore(IDB_STORE_STATE);
      if (!db.objectStoreNames.contains(IDB_STORE_QUEUE)) db.createObjectStore(IDB_STORE_QUEUE, { keyPath: 'id' });
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function idbGet(storeName, key) {
  try {
    const db = await openDb();
    return await new Promise((resolve, reject) => {
      const tx = db.transaction(storeName, 'readonly');
      const req = tx.objectStore(storeName).get(key);
      req.onsuccess = () => resolve(req.result ?? null);
      req.onerror = () => reject(req.error);
    });
  } catch {
    return null;
  }
}

async function idbSet(storeName, value, key) {
  try {
    const db = await openDb();
    await new Promise((resolve, reject) => {
      const tx = db.transaction(storeName, 'readwrite');
      const store = tx.objectStore(storeName);
      const req = key !== undefined ? store.put(value, key) : store.put(value);
      req.onsuccess = () => resolve();
      req.onerror = () => reject(req.error);
    });
  } catch {
    // Fallback silent in environments without IDB
  }
}

async function idbGetAll(storeName) {
  try {
    const db = await openDb();
    return await new Promise((resolve, reject) => {
      const tx = db.transaction(storeName, 'readonly');
      const req = tx.objectStore(storeName).getAll();
      req.onsuccess = () => resolve(req.result || []);
      req.onerror = () => reject(req.error);
    });
  } catch {
    return [];
  }
}

async function idbDelete(storeName, key) {
  try {
    const db = await openDb();
    await new Promise((resolve, reject) => {
      const tx = db.transaction(storeName, 'readwrite');
      const req = tx.objectStore(storeName).delete(key);
      req.onsuccess = () => resolve();
      req.onerror = () => reject(req.error);
    });
  } catch {
    // ignore
  }
}

// ---------- Store singleton ----------
let state = createEmptyState();
let syncQueue = [];
const listeners = new Set();

// Clé de session courante : l'état persisté et la file de sync ne sont accessibles
// que pour cette session (isolation par entreprise:utilisateur, voir ci-dessous).
let currentSessionKey = LOCAL_PREVIEW_SESSION_KEY;

export function getSessionKey() {
  return currentSessionKey;
}

function deriveSessionKey(session) {
  // Seule une session authentifiée (jeton en mémoire) est isolée par entreprise:utilisateur.
  // L'aperçu local non authentifié reste sous une clé unique dédiée.
  if (session?.authenticated && session?.companyId && session?.userId) {
    return `${session.companyId}:${session.userId}`;
  }
  return LOCAL_PREVIEW_SESSION_KEY;
}

async function loadSessionQueue(key) {
  const allOps = await idbGetAll(IDB_STORE_QUEUE);
  // Les opérations sans sessionKey (avant isolation) sont rattachées à l'aperçu local.
  return normalizeSyncQueue(allOps.filter((op) => (op.sessionKey || LOCAL_PREVIEW_SESSION_KEY) === key));
}

async function setSessionPointer(key, extra = {}) {
  await idbSet(IDB_STORE_STATE, { key, ...extra }, SESSION_POINTER_KEY);
}

export async function initStore() {
  const pointer = await idbGet(IDB_STORE_STATE, SESSION_POINTER_KEY);
  let saved = null;
  if (pointer?.key) {
    currentSessionKey = pointer.key;
    saved = await idbGet(IDB_STORE_STATE, currentSessionKey);
  } else {
    // Migration depuis l'ancienne clé unique « current » (avant isolation par session) :
    // les données sont déplacées sous la clé dérivée de leur propre session, mais une
    // session authentifiée n'est JAMAIS rechargée sans jeton en mémoire : le pointeur
    // reste sur l'aperçu local et l'utilisateur se reconnecte pour retrouver ses données.
    const legacy = await idbGet(IDB_STORE_STATE, STATE_KEY);
    if (legacy?.session) {
      const legacyKey = deriveSessionKey(legacy.session);
      await idbSet(IDB_STORE_STATE, legacy, legacyKey);
      const legacyOps = await idbGetAll(IDB_STORE_QUEUE);
      await Promise.all(
        legacyOps.map((op) => idbSet(IDB_STORE_QUEUE, { ...op, sessionKey: op.sessionKey || legacyKey }))
      );
      await idbDelete(IDB_STORE_STATE, STATE_KEY);
      if (legacyKey === LOCAL_PREVIEW_SESSION_KEY) {
        currentSessionKey = legacyKey;
        saved = legacy;
        await setSessionPointer(legacyKey);
      }
    }
    if (!saved) {
      currentSessionKey = LOCAL_PREVIEW_SESSION_KEY;
      await setSessionPointer(currentSessionKey);
    }
  }
  if (saved?.meta?.isDemoData) {
    // Les anciennes previews fictives ne sont plus chargées automatiquement.
    // Elles restent dans IndexedDB jusqu'à une action utilisateur explicite.
    state = createEmptyState();
  } else if (saved && saved.company && Array.isArray(saved.projects)) {
    state = saved;
    // Le jeton d'accès n'existe qu'en mémoire (toujours absent au démarrage) : l'indicateur
    // « authentifié » persisté est rétrospectivement faux et ne doit pas être affiché tel quel.
    if (state.session?.authenticated) {
      state.session = { ...state.session, authenticated: false };
    }
  } else {
    state = createEmptyState();
  }
  syncQueue = await loadSessionQueue(currentSessionKey);
  await Promise.all(syncQueue.map((operation) => idbSet(IDB_STORE_QUEUE, operation)));
  setLocalePrefs(state.company?.prefs);
  emit();
  return state;
}

const REMOTE_COLLECTIONS = [
  'contacts', 'projects', 'quotes', 'invoices', 'payments', 'milestones',
  'expenses', 'purchases', 'tasks', 'timeEntries', 'documents', 'notifications', 'comments', 'auditLogs',
];
let remoteHydrationPromise = null;

export function hydrateRemoteWorkspace() {
  const status = getApiStatus();
  if (!status.configured || !status.reachable || !status.authenticated) {
    return Promise.resolve({ skipped: true, reason: 'Backend FastAPI non connecté ou session non authentifiée.' });
  }
  if (remoteHydrationPromise) return remoteHydrationPromise;

  remoteHydrationPromise = (async () => {
    const pendingOperations = syncQueue
      .filter((op) => op.status !== 'confirmed')
      .map((op) => ({ op, entity: findMutableEntity(op.entityType, op.entityId) }));
    try {
      const { data, errors } = await fetchRemoteWorkspace();
      if (!getApiStatus().authenticated) {
        return { skipped: true, reason: 'Session FastAPI terminée pendant l’hydratation.' };
      }
      const hasData = Object.keys(data).length > 0;
      const next = {
        ...state,
        meta: {
          ...state.meta,
          isDemoData: false,
          dataSource: syncQueue.length
            ? 'local-pending'
            : !hasData ? 'fastapi-error' : Object.keys(errors).length ? 'fastapi-partial' : 'fastapi',
          remoteErrors: errors,
          remoteSyncedAt: new Date().toISOString(),
        },
      };
      if (data.session) next.session = data.session;
      if (data.company) {
        next.company = {
          ...state.company,
          ...data.company,
          prefs: { ...state.company.prefs, ...(data.company.prefs || {}) },
          docTemplate: { ...state.company.docTemplate, ...(data.company.docTemplate || {}) },
        };
      }
      if (data.members) next.members = data.members;
      if (data.rolePermissions) next.rolePermissions = data.rolePermissions;
      for (const key of REMOTE_COLLECTIONS) {
        if (Object.hasOwn(data, key)) next[key] = data[key];
      }
      state = next;
      restorePendingLocalOperations(pendingOperations);
      await idbSet(IDB_STORE_STATE, state, currentSessionKey);
      setLocalePrefs(state.company?.prefs);
      emit();
      return { data, errors };
    } catch (error) {
      const errors = { workspace: error?.message || 'Hydratation FastAPI impossible.' };
      state = {
        ...state,
        meta: { ...state.meta, dataSource: 'fastapi-error', remoteErrors: errors },
      };
      emit();
      return { data: {}, errors };
    }
  })().finally(() => {
    remoteHydrationPromise = null;
  });
  return remoteHydrationPromise;
}

export function getState() {
  return state;
}

export function getSyncQueue() {
  return [...syncQueue];
}

export function subscribe(cb) {
  listeners.add(cb);
  return () => listeners.delete(cb);
}

function emit() {
  listeners.forEach((cb) => cb(state));
}

const MUTATION_COLLECTIONS = {
  contact: 'contacts',
  project: 'projects',
  quote: 'quotes',
  invoice: 'invoices',
  payment: 'payments',
  milestone: 'milestones',
  expense: 'expenses',
  purchase: 'purchases',
  task: 'tasks',
  time_entry: 'timeEntries',
  document: 'documents',
  comment: 'comments',
  notification: 'notifications',
  member: 'members',
};

function findMutableEntity(entityType, entityId) {
  const key = MUTATION_COLLECTIONS[entityType];
  if (!key || !Array.isArray(state[key])) return null;
  return state[key].find((item) => item.id === entityId) || null;
}

function restorePendingLocalOperations(pendingOperations) {
  // L'hydratation remplace les collections par la version serveur. On rejoue ensuite
  // uniquement les opérations locales non confirmées, dans leur ordre de file, afin
  // de ne pas faire disparaître une création, une modification ou une suppression.
  const applyProjectConversion = (project) => {
    const quoteId = project?.sourceQuoteId;
    const quote = state.quotes.find((item) => item.id === quoteId);
    if (!quote || !project) return;
    quote.projectId = project.id;
    if (['Brouillon', 'Envoyé'].includes(quote.status)) quote.status = 'Accepté';
  };

  for (const { op, entity } of pendingOperations) {
    if (op.entityType === 'company' && op.action === 'update') {
      const patch = op.payload || {};
      state.company = {
        ...state.company,
        ...patch,
        prefs: { ...state.company.prefs, ...(patch.prefs || {}) },
        docTemplate: { ...state.company.docTemplate, ...(patch.docTemplate || {}) },
      };
      continue;
    }
    if (op.entityType === 'rbac' && op.action === 'update') {
      const { role, permissions } = op.payload || {};
      if (role) state.rolePermissions = { ...state.rolePermissions, [role]: permissions || {} };
      continue;
    }
    if (op.entityType === 'notification' && op.action === 'read_all') {
      state.notifications.forEach((notification) => { notification.read = true; });
      continue;
    }

    const key = MUTATION_COLLECTIONS[op.entityType];
    if (!key || !Array.isArray(state[key])) continue;
    const localId = op.localEntityId || op.entityId;
    const serverId = op.serverEntityId || op.entityId;
    const index = state[key].findIndex((item) => item.id === localId || item.id === serverId);

    if (op.action === 'delete') {
      if (index >= 0) state[key].splice(index, 1);
      continue;
    }

    if (op.entityType === 'document' && op.action === 'link') {
      const document = index >= 0 ? state[key][index] : entity;
      const link = op.payload || {};
      if (document && link.entityType && link.entityId) {
        document.links = [...(document.links || [])];
        if (!document.links.some((item) => item.entityType === link.entityType && item.entityId === link.entityId)) {
          document.links.push({ entityType: link.entityType, entityId: link.entityId });
        }
        if (index < 0) state[key].unshift(document);
      }
      continue;
    }

    const localPatch = op.payload || entity || null;
    if (!localPatch) continue;
    if (index >= 0) {
      state[key][index] = { ...state[key][index], ...localPatch, id: state[key][index].id };
      if (op.entityType === 'project' && op.action === 'create') applyProjectConversion(state[key][index]);
    } else if (entity || ['create', 'invite'].includes(op.action)) {
      const restored = { ...localPatch, id: entity?.id || localId };
      state[key].unshift(restored);
      if (op.entityType === 'project' && op.action === 'create') applyProjectConversion(restored);
    }
  }
}

function remapLocalReferences(localId, serverId) {
  if (!localId || !serverId || localId === serverId) return;
  const remap = (value) => {
    if (typeof value === 'string') return value === localId ? serverId : value;
    if (Array.isArray(value)) return value.map(remap);
    if (value && typeof value === 'object') {
      for (const [key, child] of Object.entries(value)) value[key] = remap(child);
    }
    return value;
  };
  for (const key of new Set(Object.values(MUTATION_COLLECTIONS))) {
    if (Array.isArray(state[key])) remap(state[key]);
  }
}

function replaceMutableEntity(entityType, localEntity, remoteEntity) {
  const key = MUTATION_COLLECTIONS[entityType];
  if (!key || !remoteEntity || !Array.isArray(state[key])) return;
  const collection = state[key];
  const previousId = localEntity?.id;
  const index = collection.findIndex(
    (item) => item.id === previousId || item.id === remoteEntity.id,
  );
  if (localEntity) {
    for (const property of Object.keys(localEntity)) delete localEntity[property];
    Object.assign(localEntity, remoteEntity);
    if (index >= 0) collection[index] = localEntity;
    else collection.unshift(localEntity);
  } else if (index >= 0) {
    collection[index] = remoteEntity;
  } else {
    collection.unshift(remoteEntity);
  }
  if (localEntity) remapLocalReferences(previousId, remoteEntity.id);
}

function removeMutableEntity(entityType, entityId) {
  const key = MUTATION_COLLECTIONS[entityType];
  if (!key || !Array.isArray(state[key])) return;
  state[key] = state[key].filter((item) => item.id !== entityId);
}

function applyRemoteResult(mutation, localEntity, result) {
  if (result.discardLocal) {
    removeMutableEntity(mutation.entityType, localEntity?.id || mutation.entityId);
    return;
  }
  if (result.company) {
    const { subscriptionPlan, ...company } = result.company;
    state.company = {
      ...state.company,
      ...company,
      prefs: { ...state.company.prefs, ...(company.prefs || {}) },
      docTemplate: { ...state.company.docTemplate, ...(company.docTemplate || {}) },
    };
    setLocalePrefs(state.company.prefs);
  }
  if (result.role) state.rolePermissions[result.role] = result.permissions;
  if (result.invoice) {
    replaceMutableEntity('invoice', findMutableEntity('invoice', result.invoice.id), result.invoice);
  }
  if (result.purchase) {
    replaceMutableEntity('purchase', findMutableEntity('purchase', result.purchase.id), result.purchase);
  }
  if (result.expense) {
    replaceMutableEntity('expense', findMutableEntity('expense', result.expense.id), result.expense);
  }
  if (result.entity) replaceMutableEntity(mutation.entityType, localEntity, result.entity);

  // La conversion FastAPI d'un devis met aussi à jour le devis propriétaire.
  if (mutation.entityType === 'project' && mutation.action === 'create' && result.entity) {
    const quoteId = mutation.payload?.sourceQuoteId;
    const quote = state.quotes.find((item) => item.id === quoteId);
    if (quote) {
      quote.projectId = result.entity.id;
      if (['Brouillon', 'Envoyé'].includes(quote.status)) quote.status = 'Accepté';
      quote.version = (quote.version || 1) + 1;
    }
  }
}

async function discardQueuedMutation(mutation, localEntity, result) {
  const localId = localEntity?.id || mutation.entityId;
  const candidates = syncQueue.filter((operation) => (
    operation.status !== 'confirmed'
    && operation.entityType === mutation.entityType
    && operation.action === mutation.action
    && (operation.entityId === localId || operation.localEntityId === localId)
  ));
  const removed = candidates.length ? [candidates[candidates.length - 1]] : [];
  if (removed.length > 0) {
    const removedIds = new Set(removed.map((operation) => operation.id));
    syncQueue = syncQueue.filter((operation) => !removedIds.has(operation.id));
  }

  const serverEntity = resultEntityForMutation(mutation, result || {});
  if (serverEntity?.id && localId && serverEntity.id !== localId) {
    remapLocalReferences(localId, serverEntity.id);
    rewriteQueueReferences(syncQueue, new Map([[localId, serverEntity.id]]));
  }
  await Promise.all(removed.map((operation) => idbDelete(IDB_STORE_QUEUE, operation.id)));
  if (removed.length > 0 || serverEntity?.id) {
    await Promise.all(syncQueue.map((operation) => idbSet(IDB_STORE_QUEUE, operation)));
  }
}

async function queueMutation(mutation) {
  if (!mutation) return;
  if (getApiStatus().configured) state.meta.dataSource = 'local-pending';
  const localEntity = findMutableEntity(mutation.entityType, mutation.entityId);
  const baseEntity = localEntity || (mutation.action === 'delete' ? mutation.payload : null);
  const op = {
    id: mutation.id || uid('op'),
    // Rattache l'opération à la session courante pour l'isolation IndexedDB.
    sessionKey: currentSessionKey,
    position: nextQueuePosition(syncQueue),
    localEntityId: mutation.entityId,
    entityType: mutation.entityType,
    entityId: mutation.entityId,
    action: mutation.action,
    payload: mutation.payload ?? null,
    remotePayload: mutation.remotePayload || null,
    baseVersion: mutation.action === 'create'
      ? null
      : mutation.baseVersion ?? baseEntity?.version ?? null,
    baseUpdatedAt: mutation.baseUpdatedAt ?? baseEntity?.updatedAt ?? null,
    createdAt: new Date().toISOString(),
    status: 'pending',
  };
  syncQueue.push(op);
  await idbSet(IDB_STORE_QUEUE, op);
}

async function persist(mutation) {
  if (mutation && !mutation.id) mutation = { ...mutation, id: uid('op') };
  state.meta.updatedAt = new Date().toISOString();
  const status = getApiStatus();
  const localEntity = mutation ? findMutableEntity(mutation.entityType, mutation.entityId) : null;
  const canUseRest = mutation
    && isRemoteMutationSupported(mutation)
    && status.configured
    && status.reachable
    && status.authenticated;

  if (canUseRest) {
    try {
      const result = await applyRemoteMutation(mutation, state.members);
      await discardQueuedMutation(mutation, localEntity, result);
      if (result.refresh) await hydrateRemoteWorkspace();
      else applyRemoteResult(mutation, localEntity, result);
      state.meta.remoteErrors = { ...(state.meta.remoteErrors || {}) };
      delete state.meta.remoteErrors.mutation;
      if (syncQueue.length === 0 && Object.keys(state.meta.remoteErrors).length === 0) {
        state.meta.dataSource = 'fastapi';
      }
      await idbSet(IDB_STORE_STATE, state, currentSessionKey);
      emit();
      return { remote: true };
    } catch (error) {
      if (error?.status === 0) {
        // Hors ligne : conserver la modification locale et ne pas la prétendre synchronisée.
        state.meta.remoteErrors = { ...(state.meta.remoteErrors || {}), mutation: error.message };
        await queueMutation(mutation);
        await idbSet(IDB_STORE_STATE, state, currentSessionKey);
        emit();
        return { remote: false, queued: true, error };
      }

      // Erreur HTTP : recharger l'état serveur pour ne pas laisser une modification locale fantôme.
      state.meta.remoteErrors = { ...(state.meta.remoteErrors || {}), mutation: error.message };
      state.meta.dataSource = 'fastapi-error';
      if (getApiStatus().authenticated) await hydrateRemoteWorkspace();
      state.meta.remoteErrors = { ...(state.meta.remoteErrors || {}), mutation: error.message };
      state.meta.dataSource = 'fastapi-error';
      await idbSet(IDB_STORE_STATE, state, currentSessionKey);
      emit();
      throw error;
    }
  }

  await queueMutation(mutation);
  await idbSet(IDB_STORE_STATE, state, currentSessionKey);
  emit();
  return { remote: false, queued: Boolean(mutation) };
}

export function addAudit(action, summary) {
  const actor = state.session?.name || 'Utilisateur';
  state.auditLogs.unshift({
    id: uid('aud'),
    action,
    summary,
    actor,
    createdAt: new Date().toISOString(),
  });
  if (state.auditLogs.length > 200) state.auditLogs.length = 200;
}

export function pushNotification({ kind = 'info', title, body, targetPage = 'dashboard', targetId = null }) {
  state.notifications.unshift({
    id: uid('ntf'),
    kind,
    title,
    body,
    targetPage,
    targetId,
    read: false,
    server: false,
    createdAt: new Date().toISOString(),
  });
}

// ---------- Financial & Profitability Engine (exact, zero double-counting) ----------
export function computeDocumentTotal(lines = []) {
  return roundMoney(
    lines.reduce((sum, l) => sum + roundMoney(toNumber(l.qty, 0) * toNumber(l.unitPrice, 0)), 0)
  );
}

export function computeInvoicePaymentSummary(invoiceId) {
  const inv = state.invoices.find((i) => i.id === invoiceId);
  if (!inv) return { total: 0, paid: 0, remaining: 0 };
  const total = computeDocumentTotal(inv.lines);
  const paid = roundMoney(
    state.payments.filter((p) => p.invoiceId === invoiceId).reduce((s, p) => s + toNumber(p.amount), 0)
  );
  const remaining = roundMoney(Math.max(0, total - paid));
  return { total, paid, remaining };
}

export function computeProjectProfitability(projectId) {
  const project = state.projects.find((p) => p.id === projectId);
  if (!project) return null;

  const budget = project.budget || {
    plannedRevenue: 0,
    materials: 0,
    labor: 0,
    plannedHours: 0,
    subcontract: 0,
    other: 0,
  };

  const plannedRevenue = roundMoney(budget.plannedRevenue);
  const forecastMaterials = roundMoney(budget.materials);
  const forecastLabor = roundMoney(budget.labor);
  const forecastSubcontract = roundMoney(budget.subcontract);
  const forecastOther = roundMoney(budget.other);
  const forecastHours = roundMoney(budget.plannedHours);
  const forecastCost = roundMoney(forecastMaterials + forecastLabor + forecastSubcontract + forecastOther);
  const forecastMargin = roundMoney(plannedRevenue - forecastCost);
  const forecastMarginRate = plannedRevenue > 0 ? roundMoney((forecastMargin / plannedRevenue) * 100) : 0;

  // Dépenses réelles affectées au chantier (les achats convertis ont sourcePurchaseId -> pas de double comptage)
  const projectExpenses = state.expenses.filter((e) => e.projectId === projectId);
  const actualMaterials = roundMoney(projectExpenses.filter((e) => e.category === 'materials').reduce((s, e) => s + toNumber(e.amount), 0));
  const actualSubcontract = roundMoney(projectExpenses.filter((e) => e.category === 'subcontract').reduce((s, e) => s + toNumber(e.amount), 0));
  const actualOther = roundMoney(
    projectExpenses
      .filter((e) => !['materials', 'subcontract', 'labor', 'overhead'].includes(e.category))
      .reduce((s, e) => s + toNumber(e.amount), 0)
  );
  const directLaborExpenses = roundMoney(projectExpenses.filter((e) => e.category === 'labor').reduce((s, e) => s + toNumber(e.amount), 0));

  // Coût main-d'œuvre issu des heures enregistrées
  const projectTimes = state.timeEntries.filter((t) => t.projectId === projectId);
  const actualHours = roundMoney(projectTimes.reduce((s, t) => s + toNumber(t.hours), 0));
  const timeLaborCost = roundMoney(projectTimes.reduce((s, t) => s + toNumber(t.hours) * toNumber(t.hourlyRate), 0));
  const actualLabor = roundMoney(timeLaborCost + directLaborExpenses);

  // Achats NON encore convertis en dépense (affichés à titre informatif pour éviter tout double compte)
  const pendingPurchases = state.purchases.filter(
    (p) => p.projectId === projectId && !p.expenseId && p.status !== 'Annulé'
  );
  const pendingPurchasesTotal = roundMoney(pendingPurchases.reduce((s, p) => s + toNumber(p.amount), 0));

  const actualCost = roundMoney(actualMaterials + actualLabor + actualSubcontract + actualOther);
  const variance = roundMoney(actualCost - forecastCost); // positif = dépassement
  const remainingBudget = roundMoney(forecastCost - actualCost);

  // Revenus facturés & encaissements (clairement séparés de la marge !)
  const projectInvoices = state.invoices.filter((i) => i.projectId === projectId && i.status !== 'Annulée');
  const invoicedTotal = roundMoney(projectInvoices.reduce((s, i) => s + computeDocumentTotal(i.lines), 0));
  const invoiceIds = new Set(projectInvoices.map((i) => i.id));
  const collectedTotal = roundMoney(
    state.payments.filter((p) => invoiceIds.has(p.invoiceId)).reduce((s, p) => s + toNumber(p.amount), 0)
  );

  // Marge chantier actuelle sur base facturée si > 0 sinon prévue (alignée avec backend/app/services/profitability.py) — avant frais généraux et fiscalité
  const revenueBasis = invoicedTotal > 0 ? invoicedTotal : plannedRevenue;
  const actualMargin = roundMoney(revenueBasis - actualCost);
  const actualMarginRate = revenueBasis > 0 ? roundMoney((actualMargin / revenueBasis) * 100) : 0;

  // Alertes expliquées (sans jamais modifier les montants)
  const alerts = [];
  if (forecastMaterials > 0 && actualMaterials > forecastMaterials) {
    alerts.push({
      level: 'bad',
      title: 'Dépassement du budget matériaux',
      reason: `Matériaux réels (${actualMaterials}) supérieurs au prévisionnel (${forecastMaterials}), soit +${roundMoney(actualMaterials - forecastMaterials)}.`,
    });
  }
  if (forecastHours > 0 && actualHours > forecastHours) {
    alerts.push({
      level: 'bad',
      title: 'Dépassement des heures prévues',
      reason: `${actualHours} h enregistrées contre ${forecastHours} h prévues.`,
    });
  }
  if (plannedRevenue > 0 && forecastMarginRate - actualMarginRate > 5 && actualCost > 0) {
    alerts.push({
      level: 'warning',
      title: 'Diminution de la marge prévisionnelle',
      reason: `Écart de marge de ${roundMoney(forecastMarginRate - actualMarginRate)} pts (${actualMarginRate} % contre ${forecastMarginRate} % prévus) avant frais généraux.`,
    });
  }
  if (forecastCost > 0) {
    const unusual = projectExpenses.find((e) => toNumber(e.amount) > forecastCost * 0.35);
    if (unusual) {
      alerts.push({
        level: 'warning',
        title: 'Dépense importante détectée',
        reason: `« ${unusual.label} » représente plus de 35 % du budget de coûts prévu.`,
      });
    }
  }
  if (pendingPurchases.length > 0) {
    alerts.push({
      level: 'info',
      title: `${pendingPurchases.length} achat(s) non encore converti(s) en dépense`,
      reason: `Montant engagé hors coûts réels : ${pendingPurchasesTotal}. Convertissez-les à réception pour éviter toute omission ou double saisie.`,
    });
  }

  return {
    plannedRevenue,
    invoicedTotal,
    collectedTotal,
    forecast: { materials: forecastMaterials, labor: forecastLabor, subcontract: forecastSubcontract, other: forecastOther, total: forecastCost, hours: forecastHours },
    actual: { materials: actualMaterials, labor: actualLabor, subcontract: actualSubcontract, other: actualOther, total: actualCost, hours: actualHours },
    pendingPurchasesTotal,
    variance,
    remainingBudget,
    forecastMargin,
    forecastMarginRate,
    actualMargin,
    actualMarginRate,
    alerts,
  };
}

export function recalcInvoiceStatus(invoiceId) {
  const inv = state.invoices.find((i) => i.id === invoiceId);
  if (!inv || inv.status === 'Annulée') return;
  const { total, paid } = computeInvoicePaymentSummary(invoiceId);
  const today = new Date().toISOString().slice(0, 10);
  if (total > 0 && paid >= total) {
    inv.status = 'Payée';
  } else if (paid > 0) {
    inv.status = inv.dueDate && inv.dueDate < today ? 'En retard' : 'Partiellement payée';
  } else if (inv.status !== 'Brouillon') {
    inv.status = inv.dueDate && inv.dueDate < today ? 'En retard' : 'Envoyée';
  }
}

// ---------- High-level mutations ----------
export async function resetWorkspace(mode = 'empty') {
  state = mode === 'demo' ? createPreviewSampleState() : createEmptyState();
  // Ne purge que la session courante : les files en attente d'autres sessions restent
  // isolées dans IndexedDB et ne sont jamais supprimées par une réinitialisation locale.
  const removedOps = syncQueue.filter((op) => (op.sessionKey || LOCAL_PREVIEW_SESSION_KEY) === currentSessionKey);
  syncQueue = [];
  await idbSet(IDB_STORE_STATE, state, currentSessionKey);
  await Promise.all(removedOps.map((operation) => idbDelete(IDB_STORE_QUEUE, operation.id)));
  setLocalePrefs(state.company.prefs);
  emit();
}

export async function switchPreviewRole(role) {
  if (!ROLE_LABELS[role]) return;
  const member = state.members.find((m) => m.role === role) || state.members[0];
  state.session = {
    ...state.session,
    userId: member?.id || 'usr_owner',
    name: member?.name || ROLE_LABELS[role],
    role,
  };
  await persist();
}

export async function saveContact(data) {
  if (data.id) {
    const idx = state.contacts.findIndex((c) => c.id === data.id);
    if (idx === -1) return null;
    state.contacts[idx] = { ...state.contacts[idx], ...data };
    addAudit('contact.updated', `Contact modifié : ${data.name}`);
    await persist({ entityType: 'contact', entityId: data.id, action: 'update', payload: data });
    return state.contacts[idx];
  }
  const contact = { ...data, id: uid('cnt') };
  state.contacts.unshift(contact);
  addAudit('contact.created', `Nouveau contact : ${contact.name}`);
  await persist({ entityType: 'contact', entityId: contact.id, action: 'create', payload: contact });
  return contact;
}

export async function deleteContact(id) {
  const target = state.contacts.find((c) => c.id === id);
  if (!target) return;
  state.contacts = state.contacts.filter((c) => c.id !== id);
  addAudit('contact.deleted', `Contact supprimé : ${target.name}`);
  await persist({ entityType: 'contact', entityId: id, action: 'delete', payload: { ...target } });
}

export async function saveQuote(data) {
  const lines = (data.lines || []).map((l) => ({
    id: l.id || uid('ql'),
    type: l.type || 'service',
    description: l.description || '',
    qty: toNumber(l.qty, 1),
    unit: l.unit || 'u',
    unitPrice: toNumber(l.unitPrice, 0),
  }));
  if (data.id) {
    const idx = state.quotes.findIndex((q) => q.id === data.id);
    if (idx === -1) return null;
    const prev = state.quotes[idx];
    state.quotes[idx] = { ...prev, ...data, lines, version: (prev.version || 1) + 1 };
    addAudit('quote.updated', `Devis mis à jour : ${state.quotes[idx].reference}`);
    await persist({ entityType: 'quote', entityId: data.id, action: 'update', payload: state.quotes[idx], baseVersion: prev.version || 1 });
    return state.quotes[idx];
  }
  const nextNum = String(state.quotes.length + 25).padStart(3, '0');
  const quote = {
    id: uid('quo'),
    reference: data.reference || `DEV-${new Date().getFullYear()}-${nextNum}`,
    clientId: data.clientId || null,
    projectId: data.projectId || null,
    object: data.object || 'Nouveau devis',
    status: data.status || 'Brouillon',
    createdAt: new Date().toISOString().slice(0, 10),
    validUntil: data.validUntil || '',
    notes: data.notes || '',
    lines,
    version: 1,
  };
  state.quotes.unshift(quote);
  addAudit('quote.created', `Devis créé : ${quote.reference}`);
  pushNotification({ kind: 'quote', title: 'Nouveau devis créé', body: `${quote.reference} · ${quote.object}`, targetPage: 'quotes', targetId: quote.id });
  await persist({ entityType: 'quote', entityId: quote.id, action: 'create', payload: quote });
  return quote;
}

export async function deleteQuote(id) {
  const q = state.quotes.find((x) => x.id === id);
  if (!q) return;
  state.quotes = state.quotes.filter((x) => x.id !== id);
  addAudit('quote.deleted', `Devis supprimé : ${q.reference}`);
  await persist({ entityType: 'quote', entityId: id, action: 'delete', payload: { ...q } });
}

export async function convertQuoteToProject(quoteId) {
  const quote = state.quotes.find((q) => q.id === quoteId);
  if (!quote) return null;
  if (quote.projectId) {
    return state.projects.find((p) => p.id === quote.projectId) || null;
  }
  const total = computeDocumentTotal(quote.lines);
  const project = {
    id: uid('prj'),
    name: quote.object || quote.reference,
    type: 'Chantier issu de devis',
    clientId: quote.clientId,
    address: state.contacts.find((c) => c.id === quote.clientId)?.address || '',
    startDate: new Date().toISOString().slice(0, 10),
    endDate: '',
    status: 'À préparer',
    progress: 0,
    managerId: state.session.userId,
    assignedMemberIds: [state.session.userId],
    restrictAccess: false,
    description: `Généré depuis le devis ${quote.reference}.`,
    sourceQuoteId: quote.id,
    budget: {
      plannedRevenue: total,
      materials: roundMoney(total * 0.35),
      labor: roundMoney(total * 0.3),
      plannedHours: 0,
      subcontract: 0,
      other: 0,
    },
    statusHistory: [{ status: 'À préparer', at: new Date().toISOString(), by: state.session.name }],
    version: 1,
  };
  quote.status = 'Accepté';
  quote.projectId = project.id;
  state.projects.unshift(project);
  addAudit('quote.converted_project', `Devis ${quote.reference} transformé en chantier : ${project.name}`);
  pushNotification({ kind: 'project', title: 'Chantier créé depuis devis', body: `${project.name} (${quote.reference})`, targetPage: 'projectDetail', targetId: project.id });
  await persist({ entityType: 'project', entityId: project.id, action: 'create', payload: { ...project, remoteConversion: true } });
  return project;
}

export async function convertQuoteToInvoice(quoteId, type = 'final') {
  const quote = state.quotes.find((q) => q.id === quoteId);
  if (!quote) return null;
  const nextNum = String(state.invoices.length + 32).padStart(3, '0');
  const invoice = {
    id: uid('inv'),
    reference: `FAC-${new Date().getFullYear()}-${nextNum}`,
    clientId: quote.clientId,
    projectId: quote.projectId || null,
    quoteId: quote.id,
    type,
    object: `${type === 'deposit' ? 'Acompte — ' : ''}${quote.object}`,
    status: 'Brouillon',
    issuedAt: new Date().toISOString().slice(0, 10),
    dueDate: new Date(Date.now() + 30 * 86400000).toISOString().slice(0, 10),
    lines: quote.lines.map((l) => ({ ...l, id: uid('il') })),
    version: 1,
  };
  state.invoices.unshift(invoice);
  addAudit('invoice.from_quote', `Facture ${invoice.reference} créée depuis ${quote.reference}`);
  await persist({ entityType: 'invoice', entityId: invoice.id, action: 'create', payload: { ...invoice, remoteConversion: true } });
  return invoice;
}

export async function saveInvoice(data) {
  const lines = (data.lines || []).map((l) => ({
    id: l.id || uid('il'),
    description: l.description || '',
    qty: toNumber(l.qty, 1),
    unit: l.unit || 'u',
    unitPrice: toNumber(l.unitPrice, 0),
  }));
  if (data.id) {
    const idx = state.invoices.findIndex((i) => i.id === data.id);
    if (idx === -1) return null;
    const prev = state.invoices[idx];
    state.invoices[idx] = { ...prev, ...data, lines, version: (prev.version || 1) + 1 };
    recalcInvoiceStatus(data.id);
    addAudit('invoice.updated', `Facture mise à jour : ${state.invoices[idx].reference}`);
    await persist({ entityType: 'invoice', entityId: data.id, action: 'update', payload: state.invoices[idx], baseVersion: prev.version || 1 });
    return state.invoices[idx];
  }
  const nextNum = String(state.invoices.length + 32).padStart(3, '0');
  const invoice = {
    id: uid('inv'),
    reference: data.reference || `FAC-${new Date().getFullYear()}-${nextNum}`,
    clientId: data.clientId || null,
    projectId: data.projectId || null,
    quoteId: data.quoteId || null,
    type: data.type || 'standard',
    object: data.object || 'Prestation',
    status: data.status || 'Brouillon',
    issuedAt: data.issuedAt || new Date().toISOString().slice(0, 10),
    dueDate: data.dueDate || '',
    lines,
    version: 1,
  };
  state.invoices.unshift(invoice);
  addAudit('invoice.created', `Facture créée : ${invoice.reference}`);
  await persist({ entityType: 'invoice', entityId: invoice.id, action: 'create', payload: invoice });
  return invoice;
}

export async function deleteInvoice(id) {
  const inv = state.invoices.find((i) => i.id === id);
  if (!inv) return;
  state.invoices = state.invoices.filter((i) => i.id !== id);
  state.payments = state.payments.filter((p) => p.invoiceId !== id);
  addAudit('invoice.deleted', `Facture supprimée : ${inv.reference}`);
  await persist({ entityType: 'invoice', entityId: id, action: 'delete', payload: { ...inv } });
}

export async function savePayment(data) {
  const payment = {
    id: uid('pay'),
    invoiceId: data.invoiceId,
    date: data.date || new Date().toISOString().slice(0, 10),
    amount: roundMoney(data.amount),
    method: data.method || 'Virement',
    reference: data.reference || '',
    note: data.note || '',
  };
  state.payments.unshift(payment);
  recalcInvoiceStatus(payment.invoiceId);
  const inv = state.invoices.find((i) => i.id === payment.invoiceId);
  addAudit('payment.recorded', `Paiement enregistré (${payment.amount}) sur ${inv?.reference || 'facture'}`);
  pushNotification({ kind: 'payment', title: 'Paiement enregistré', body: `${inv?.reference || ''} · ${payment.method}`, targetPage: 'payments', targetId: payment.id });
  await persist({ entityType: 'payment', entityId: payment.id, action: 'create', payload: payment });
  return payment;
}

export async function deletePayment(id) {
  const p = state.payments.find((x) => x.id === id);
  if (!p) return;
  state.payments = state.payments.filter((x) => x.id !== id);
  recalcInvoiceStatus(p.invoiceId);
  await persist({ entityType: 'payment', entityId: id, action: 'delete', payload: { ...p, invoiceId: p.invoiceId } });
}

export async function saveMilestone(data) {
  const m = {
    id: uid('mls'),
    clientId: data.clientId || null,
    projectId: data.projectId || null,
    invoiceId: data.invoiceId || null,
    label: data.label || 'Échéance',
    type: data.type || 'Acompte',
    amount: roundMoney(data.amount),
    dueDate: data.dueDate || '',
    status: data.status || 'À venir',
  };
  state.milestones.unshift(m);
  addAudit('milestone.created', `Échéance ajoutée : ${m.label}`);
  await persist({ entityType: 'milestone', entityId: m.id, action: 'create', payload: m });
  return m;
}

export async function updateMilestoneStatus(id, status) {
  const m = state.milestones.find((x) => x.id === id);
  if (!m) return;
  m.status = status;
  await persist({ entityType: 'milestone', entityId: id, action: 'update', payload: { status } });
}

export async function deleteMilestone(id) {
  const target = state.milestones.find((item) => item.id === id);
  if (!target) return;
  state.milestones = state.milestones.filter((x) => x.id !== id);
  await persist({ entityType: 'milestone', entityId: id, action: 'delete', payload: { ...target } });
}

export async function saveProject(data) {
  if (data.id) {
    const idx = state.projects.findIndex((p) => p.id === data.id);
    if (idx === -1) return null;
    const prev = state.projects[idx];
    const nextStatus = data.status || prev.status;
    const history = [...(prev.statusHistory || [])];
    if (nextStatus !== prev.status) {
      history.push({ status: nextStatus, at: new Date().toISOString(), by: state.session.name });
    }
    state.projects[idx] = {
      ...prev,
      ...data,
      budget: { ...(prev.budget || {}), ...(data.budget || {}) },
      statusHistory: history,
      version: (prev.version || 1) + 1,
    };
    addAudit('project.updated', `Chantier mis à jour : ${state.projects[idx].name}`);
    await persist({ entityType: 'project', entityId: data.id, action: 'update', payload: state.projects[idx], baseVersion: prev.version || 1 });
    return state.projects[idx];
  }
  const project = {
    id: uid('prj'),
    name: data.name,
    type: data.type || 'Chantier',
    clientId: data.clientId || null,
    address: data.address || '',
    startDate: data.startDate || '',
    endDate: data.endDate || '',
    status: data.status || 'À préparer',
    progress: toNumber(data.progress, 0),
    managerId: data.managerId || state.session.userId,
    assignedMemberIds: data.assignedMemberIds || [state.session.userId],
    restrictAccess: Boolean(data.restrictAccess),
    description: data.description || '',
    sourceQuoteId: data.sourceQuoteId || null,
    budget: {
      plannedRevenue: toNumber(data.budget?.plannedRevenue, 0),
      materials: toNumber(data.budget?.materials, 0),
      labor: toNumber(data.budget?.labor, 0),
      plannedHours: toNumber(data.budget?.plannedHours, 0),
      subcontract: toNumber(data.budget?.subcontract, 0),
      other: toNumber(data.budget?.other, 0),
    },
    statusHistory: [{ status: data.status || 'À préparer', at: new Date().toISOString(), by: state.session.name }],
    version: 1,
  };
  state.projects.unshift(project);
  addAudit('project.created', `Chantier créé : ${project.name}`);
  await persist({ entityType: 'project', entityId: project.id, action: 'create', payload: project });
  return project;
}

export async function deleteProject(id) {
  const prj = state.projects.find((p) => p.id === id);
  if (!prj) return;
  state.projects = state.projects.filter((p) => p.id !== id);
  addAudit('project.deleted', `Chantier supprimé : ${prj.name}`);
  await persist({ entityType: 'project', entityId: id, action: 'delete', payload: { ...prj } });
}

export async function saveExpense(data) {
  if (data.id) {
    const idx = state.expenses.findIndex((e) => e.id === data.id);
    if (idx === -1) return null;
    state.expenses[idx] = { ...state.expenses[idx], ...data, amount: roundMoney(data.amount) };
    await persist({ entityType: 'expense', entityId: data.id, action: 'update', payload: state.expenses[idx] });
    return state.expenses[idx];
  }
  const expense = {
    id: uid('exp'),
    projectId: data.projectId || null,
    supplierId: data.supplierId || null,
    category: data.category || 'other',
    label: data.label || 'Dépense',
    amount: roundMoney(data.amount),
    date: data.date || new Date().toISOString().slice(0, 10),
    sourcePurchaseId: data.sourcePurchaseId || null,
    note: data.note || '',
  };
  state.expenses.unshift(expense);
  addAudit('expense.created', `Dépense enregistrée : ${expense.label}`);
  await persist({ entityType: 'expense', entityId: expense.id, action: 'create', payload: expense });
  return expense;
}

export async function deleteExpense(id) {
  const exp = state.expenses.find((e) => e.id === id);
  if (!exp) return;
  if (exp.sourcePurchaseId) {
    const pur = state.purchases.find((p) => p.id === exp.sourcePurchaseId);
    if (pur) pur.expenseId = null;
  }
  state.expenses = state.expenses.filter((e) => e.id !== id);
  await persist({ entityType: 'expense', entityId: id, action: 'delete', payload: { ...exp } });
}

export async function savePurchase(data) {
  if (data.id) {
    const idx = state.purchases.findIndex((p) => p.id === data.id);
    if (idx === -1) return null;
    state.purchases[idx] = { ...state.purchases[idx], ...data, amount: roundMoney(data.amount) };
    await persist({ entityType: 'purchase', entityId: data.id, action: 'update', payload: state.purchases[idx] });
    return state.purchases[idx];
  }
  const nextNum = String(state.purchases.length + 27).padStart(3, '0');
  const purchase = {
    id: uid('pur'),
    reference: `ACH-${nextNum}`,
    supplierId: data.supplierId || null,
    projectId: data.projectId || null,
    description: data.description || '',
    qty: toNumber(data.qty, 1),
    unit: data.unit || 'lot',
    amount: roundMoney(data.amount),
    status: data.status || 'À commander',
    date: data.date || new Date().toISOString().slice(0, 10),
    expenseId: null,
  };
  state.purchases.unshift(purchase);
  addAudit('purchase.created', `Achat créé : ${purchase.reference}`);
  await persist({ entityType: 'purchase', entityId: purchase.id, action: 'create', payload: purchase });
  return purchase;
}

/**
 * Conversion idempotente d'un achat en dépense : empêche strictement la double comptabilisation.
 */
export async function recordPurchaseAsExpense(purchaseId) {
  const purchase = state.purchases.find((p) => p.id === purchaseId);
  if (!purchase) return { created: false, expense: null };
  if (purchase.expenseId) {
    const existing = state.expenses.find((e) => e.id === purchase.expenseId);
    if (existing) return { created: false, expense: existing };
  }
  const existingBySource = state.expenses.find((e) => e.sourcePurchaseId === purchase.id);
  if (existingBySource) {
    purchase.expenseId = existingBySource.id;
    await persist();
    return { created: false, expense: existingBySource };
  }
  const expense = await saveExpense({
    projectId: purchase.projectId,
    supplierId: purchase.supplierId,
    category: purchase.projectId ? 'materials' : 'overhead',
    label: `${purchase.description} (${purchase.reference})`,
    amount: purchase.amount,
    date: purchase.date,
    sourcePurchaseId: purchase.id,
    note: `Converti depuis l’achat ${purchase.reference}`,
  });
  purchase.expenseId = expense.id;
  if (purchase.status === 'Commandé' || purchase.status === 'À commander') {
    purchase.status = 'Reçu';
  }
  addAudit('purchase.converted', `Achat ${purchase.reference} enregistré comme dépense unique`);
  await persist({ entityType: 'purchase', entityId: purchase.id, action: 'update', payload: { expenseId: expense.id, status: purchase.status, remoteRecordExpense: true } });
  return { created: true, expense };
}

export async function deletePurchase(id) {
  const target = state.purchases.find((item) => item.id === id);
  if (!target) return;
  state.purchases = state.purchases.filter((p) => p.id !== id);
  await persist({ entityType: 'purchase', entityId: id, action: 'delete', payload: { ...target } });
}

export async function saveTask(data) {
  if (data.id) {
    const idx = state.tasks.findIndex((t) => t.id === data.id);
    if (idx === -1) return null;
    state.tasks[idx] = { ...state.tasks[idx], ...data };
    await persist({ entityType: 'task', entityId: data.id, action: 'update', payload: state.tasks[idx] });
    return state.tasks[idx];
  }
  const task = {
    id: uid('tsk'),
    title: data.title,
    projectId: data.projectId || null,
    assigneeId: data.assigneeId || state.session.userId,
    date: data.date || new Date().toISOString().slice(0, 10),
    type: data.type || 'Tâche',
    priority: data.priority || 'medium',
    status: data.status || 'À faire',
    notes: data.notes || '',
  };
  state.tasks.unshift(task);
  addAudit('task.created', `Tâche créée : ${task.title}`);
  await persist({ entityType: 'task', entityId: task.id, action: 'create', payload: task });
  return task;
}

export async function deleteTask(id) {
  const target = state.tasks.find((item) => item.id === id);
  if (!target) return;
  state.tasks = state.tasks.filter((t) => t.id !== id);
  await persist({ entityType: 'task', entityId: id, action: 'delete', payload: { ...target } });
}

export async function saveTimeEntry(data) {
  const member = state.members.find((m) => m.id === data.memberId);
  const entry = {
    id: uid('tim'),
    projectId: data.projectId,
    memberId: data.memberId || state.session.userId,
    date: data.date || new Date().toISOString().slice(0, 10),
    hours: roundMoney(data.hours),
    hourlyRate: roundMoney(data.hourlyRate ?? member?.hourlyRate ?? 45),
    note: data.note || '',
  };
  state.timeEntries.unshift(entry);
  addAudit('time.logged', `${entry.hours} h enregistrées (${member?.name || 'Équipe'})`);
  await persist({ entityType: 'time_entry', entityId: entry.id, action: 'create', payload: entry });
  return entry;
}

export async function deleteTimeEntry(id) {
  const target = state.timeEntries.find((item) => item.id === id);
  if (!target) return;
  state.timeEntries = state.timeEntries.filter((t) => t.id !== id);
  await persist({ entityType: 'time_entry', entityId: id, action: 'delete', payload: { ...target } });
}

export async function saveDocument(data) {
  const doc = {
    id: uid('doc'),
    name: data.name,
    type: data.type || 'Document',
    source: data.source || 'local', // 'local' | 'external'
    externalUrl: data.externalUrl || '',
    sizeLabel: data.sizeLabel || (data.source === 'external' ? 'Lien externe' : 'Métadonnée locale'),
    uploadedAt: new Date().toISOString(),
    uploadedBy: state.session.name,
    server: false,
    links: Array.isArray(data.links) ? data.links : [],
  };
  state.documents.unshift(doc);
  addAudit('document.added', `Document ajouté : ${doc.name}`);
  await persist({
    entityType: 'document',
    entityId: doc.id,
    action: 'create',
    payload: doc,
    remotePayload: data.file ? { ...doc, file: data.file } : undefined,
  });
  return doc;
}

export async function addDocumentLink(docId, entityType, entityId) {
  const doc = state.documents.find((d) => d.id === docId);
  if (!doc || !entityType || !entityId) return;
  if (!doc.links.some((l) => l.entityType === entityType && l.entityId === entityId)) {
    doc.links.push({ entityType, entityId });
    await persist({ entityType: 'document', entityId: docId, action: 'link', payload: { entityType, entityId } });
  }
}

export async function deleteDocument(id) {
  const target = state.documents.find((item) => item.id === id);
  if (!target) return;
  state.documents = state.documents.filter((d) => d.id !== id);
  await persist({ entityType: 'document', entityId: id, action: 'delete', payload: { ...target } });
}

export async function addComment({ entityType, entityId, body, parentId = null }) {
  const comment = {
    id: uid('com'),
    entityType,
    entityId,
    parentId,
    authorId: state.session.userId,
    authorName: state.session.name,
    body,
    reactions: {},
    createdAt: new Date().toISOString(),
  };
  state.comments.push(comment);
  if (/@\w+/.test(body)) {
    pushNotification({
      kind: 'mention',
      title: 'Mention dans un commentaire',
      body: `${state.session.name} : ${body.slice(0, 80)}`,
      targetPage: entityType === 'project' ? 'projectDetail' : 'dashboard',
      targetId: entityId,
    });
  }
  await persist({ entityType: 'comment', entityId: comment.id, action: 'create', payload: comment });
  return comment;
}

export async function convertCommentToTask(commentId) {
  const c = state.comments.find((x) => x.id === commentId);
  if (!c) return null;
  return saveTask({
    title: c.body.slice(0, 72),
    projectId: c.entityType === 'project' ? c.entityId : null,
    notes: `Issu d’un commentaire de ${c.authorName} : ${c.body}`,
  });
}

export async function markNotificationRead(id) {
  const n = state.notifications.find((x) => x.id === id);
  if (n) n.read = true;
  if (n?.server === true) await persist({ entityType: 'notification', entityId: id, action: 'read' });
  else await persist();
}

export async function markAllNotificationsRead() {
  state.notifications.forEach((n) => (n.read = true));
  if (state.notifications.some((n) => n.server === true)) {
    await persist({ entityType: 'notification', entityId: 'all', action: 'read_all' });
  } else {
    await persist();
  }
}

export async function updateCompany(patch) {
  state.company = {
    ...state.company,
    ...patch,
    prefs: { ...state.company.prefs, ...(patch.prefs || {}) },
    docTemplate: { ...state.company.docTemplate, ...(patch.docTemplate || {}) },
  };
  setLocalePrefs(state.company.prefs);
  addAudit('company.updated', 'Paramètres de l’entreprise mis à jour');
  await persist({ entityType: 'company', entityId: state.company.id, action: 'update', payload: patch });
}

export async function inviteMember({ name, email, role, hourlyRate }) {
  const member = {
    id: uid('usr'),
    name: name || email,
    email,
    role: role || 'member',
    hourlyRate: toNumber(hourlyRate, 40),
    status: 'invited',
  };
  state.members.push(member);
  addAudit('member.invited', `Invitation enregistrée pour ${email} (${ROLE_LABELS[member.role] || member.role})`);
  await persist({ entityType: 'member', entityId: member.id, action: 'invite', payload: member });
  return member;
}

export async function updateRolePermission(role, moduleName, action, enabled) {
  if (role === 'owner') return; // Le propriétaire conserve le contrôle ultime
  const list = new Set(state.rolePermissions[role]?.[moduleName] || []);
  if (enabled) list.add(action);
  else list.delete(action);
  state.rolePermissions[role] = state.rolePermissions[role] || {};
  state.rolePermissions[role][moduleName] = [...list];
  await persist({ entityType: 'rbac', entityId: `${role}:${moduleName}`, action: 'update', payload: { role, permissions: state.rolePermissions[role] } });
}

export async function toggleProjectMember(projectId, memberId) {
  const prj = state.projects.find((p) => p.id === projectId);
  if (!prj) return;
  const set = new Set(prj.assignedMemberIds || []);
  if (set.has(memberId)) set.delete(memberId);
  else set.add(memberId);
  prj.assignedMemberIds = [...set];
  await persist({ entityType: 'project', entityId: projectId, action: 'assign_members', payload: { assignedMemberIds: prj.assignedMemberIds } });
}

// ---------- Offline Sync : replay REST ordonné et idempotent ----------
// Une opération confirmée conserve son identifiant serveur tant qu'une opération
// dépendante ou en conflit subsiste. Ainsi, une reprise ne recrée pas l'objet.

let syncPendingPromise = null;

function syncConflictError(message, details = {}) {
  const error = new Error(message);
  error.status = 409;
  error.code = 'VERSION_CONFLICT';
  error.details = details;
  return error;
}

const PREFLIGHT_ENTITY_TYPES = new Set([
  'contact', 'project', 'quote', 'invoice', 'payment', 'milestone',
  'expense', 'purchase', 'task', 'time_entry', 'document', 'comment',
]);

async function preflightRemoteMutation(operation) {
  if (!['update', 'delete'].includes(operation.action) || !PREFLIGHT_ENTITY_TYPES.has(operation.entityType)) {
    return { missing: false };
  }
  let current;
  try {
    current = await fetchRemoteEntity(operation.entityType, operation.entityId);
  } catch (error) {
    if (error?.status === 404 && operation.action === 'delete') return { missing: true };
    throw error;
  }
  if (!current) {
    if (operation.action === 'delete') return { missing: true };
    throw syncConflictError('Enregistrement introuvable sur le serveur (supprimé ou non synchronisé).');
  }

  const snapshot = mapRemoteEntity(operation.entityType, current, state.members);
  if (
    operation.baseVersion !== null
    && operation.baseVersion !== undefined
    && current.version !== null
    && current.version !== undefined
    && Number(current.version) !== Number(operation.baseVersion)
  ) {
    throw syncConflictError(
      `Version serveur (${current.version}) différente de la version locale (${operation.baseVersion}).`,
      { serverVersion: current.version, serverSnapshot: snapshot },
    );
  }
  if (operation.baseUpdatedAt && current.updated_at && operation.baseUpdatedAt !== current.updated_at) {
    throw syncConflictError('Une modification distante plus récente a été détectée.', {
      serverSnapshot: snapshot,
    });
  }
  return { missing: false, snapshot };
}

async function makeSyncConflict(operation, error) {
  let serverSnapshot = error?.details?.serverSnapshot || null;
  let serverVersion = error?.details?.serverVersion ?? null;
  if (!serverSnapshot && error?.status === 409) {
    try {
      const current = await fetchRemoteEntity(operation.entityType, operation.entityId);
      if (current) {
        serverSnapshot = mapRemoteEntity(operation.entityType, current, state.members);
        serverVersion = current.version ?? null;
      }
    } catch {
      // Le snapshot reste facultatif ; le conflit et l'opération sont conservés.
    }
  }
  return {
    id: operation.id,
    entityType: operation.entityType,
    entityId: operation.entityId,
    reason: error?.message || 'Opération refusée par le serveur.',
    status: error?.code || 'HTTP_ERROR',
    serverVersion,
    serverSnapshot,
    createdAt: new Date().toISOString(),
  };
}

async function performSyncPendingOperations() {
  const status = getApiStatus();
  if (!status.configured || !status.reachable || !status.authenticated) {
    return { synced: 0, conflicts: 0, reason: 'Backend FastAPI non connecté ou session non authentifiée.', deferred: syncQueue.length };
  }
  if (syncQueue.length === 0) return { synced: 0, conflicts: 0, reason: 'Aucune opération en attente.', deferred: 0 };

  syncQueue = normalizeSyncQueue(syncQueue);
  const firstPending = syncQueue.find((operation) => operation.status !== 'confirmed');
  if (firstPending && ['conflict', 'failed'].includes(firstPending.status)) {
    return {
      synced: 0,
      conflicts: state.syncConflicts.length,
      reason: 'Un conflit doit être résolu avant de poursuivre la file.',
      deferred: syncQueue.filter((operation) => operation.status !== 'confirmed').length,
    };
  }

  let idMap = confirmedIdMap(syncQueue);
  rewriteQueueReferences(syncQueue, idMap);
  const newConflicts = [];
  let syncedCount = 0;
  let networkError = null;
  let deferredReason = null;

  for (const operation of [...syncQueue]) {
    if (operation.status === 'confirmed') continue;
    if (!isRemoteMutationSupported(operation)) {
      deferredReason = `Mutation ${operation.entityType}:${operation.action} non prise en charge par le replay REST.`;
      break;
    }

    const localId = operation.localEntityId || operation.entityId;
    const mappedEntityId = idMap.get(localId) || operation.entityId;
    const operationToApply = { ...operation, entityId: mappedEntityId };

    try {
      const preflight = await preflightRemoteMutation(operationToApply);
      const result = preflight.missing && operation.action === 'delete'
        ? {}
        : await applyRemoteMutation(operationToApply, state.members);
      const serverEntity = resultEntityForMutation(operationToApply, result);
      const serverEntityId = result.discardLocal ? null : serverEntity?.id || mappedEntityId;

      operation.status = 'confirmed';
      operation.serverEntityId = serverEntityId;
      operation.serverVersion = serverEntity?.version ?? null;
      operation.serverSnapshot = serverEntity || null;
      operation.confirmedAt = new Date().toISOString();
      operation.conflictReason = null;
      operation.entityId = serverEntityId || mappedEntityId;
      if (serverEntityId) {
        idMap.set(localId, serverEntityId);
        remapLocalReferences(localId, serverEntityId);
      }
      rewriteQueueReferences(syncQueue, idMap);
      await idbSet(IDB_STORE_QUEUE, operation);
      await idbSet(IDB_STORE_STATE, state, currentSessionKey);
      syncedCount += 1;
    } catch (error) {
      if (error?.status === 0) {
        networkError = error.message;
        operation.status = 'pending';
        await idbSet(IDB_STORE_QUEUE, operation);
        break;
      }
      const conflict = await makeSyncConflict(operationToApply, error);
      operation.status = 'conflict';
      operation.conflictReason = conflict.reason;
      newConflicts.push(conflict);
      await idbSet(IDB_STORE_QUEUE, operation);
      break;
    }
  }

  const confirmedIds = new Set(
    syncQueue.filter((operation) => operation.status === 'confirmed').map((operation) => operation.id),
  );
  const conflictsById = new Map(state.syncConflicts.map((conflict) => [conflict.id, conflict]));
  for (const conflict of newConflicts) conflictsById.set(conflict.id, conflict);
  for (const id of confirmedIds) conflictsById.delete(id);
  state.syncConflicts = [...conflictsById.values()];

  if (syncQueue.every((operation) => operation.status === 'confirmed')) {
    await Promise.all(syncQueue.map((operation) => idbDelete(IDB_STORE_QUEUE, operation.id)));
    syncQueue = [];
    state.meta.remoteErrors = { ...(state.meta.remoteErrors || {}) };
    delete state.meta.remoteErrors.mutation;
    const hydration = await hydrateRemoteWorkspace();
    const hydrationErrors = Object.keys(hydration.errors || {}).length;
    emit();
    return {
      synced: syncedCount,
      conflicts: 0,
      reason: hydrationErrors ? 'Synchronisation terminée avec une hydratation partielle.' : 'ok',
      deferred: 0,
      hydrationErrors,
    };
  }

  state.meta.dataSource = 'local-pending';
  state.meta.remoteErrors = {
    ...(state.meta.remoteErrors || {}),
    mutation: networkError || deferredReason || (newConflicts.length
      ? 'Une opération est en conflit ; la file est conservée.'
      : 'Opérations hors ligne en attente.'),
  };
  await Promise.all(syncQueue.map((operation) => idbSet(IDB_STORE_QUEUE, operation)));
  await idbSet(IDB_STORE_STATE, state, currentSessionKey);
  emit();
  return {
    synced: syncedCount,
    conflicts: newConflicts.length,
    reason: networkError || deferredReason || (newConflicts.length
      ? 'Certaines opérations sont en conflit.'
      : 'Opérations en attente de reprise.'),
    deferred: syncQueue.filter((operation) => operation.status !== 'confirmed').length,
    confirmed: syncQueue.filter((operation) => operation.status === 'confirmed').length,
  };
}

export function syncPendingOperations() {
  if (syncPendingPromise) return syncPendingPromise;
  syncPendingPromise = performSyncPendingOperations().finally(() => {
    syncPendingPromise = null;
  });
  return syncPendingPromise;
}

export async function resolveConflict(conflictId, resolution) {
  const conflict = state.syncConflicts.find((item) => item.id === conflictId);
  const operation = syncQueue.find((item) => item.id === conflictId);
  if (!conflict || !operation) return;
  if (!['server', 'local'].includes(resolution)) throw new Error('Résolution de conflit invalide.');

  if (resolution === 'server') {
    const snapshot = conflict.serverSnapshot;
    if (operation.action === 'create' && !snapshot?.id) {
      throw new Error('Impossible de choisir la version serveur sans identifiant serveur confirmé.');
    }
    if (snapshot) {
      const localEntity = findMutableEntity(operation.entityType, snapshot.id)
        || findMutableEntity(operation.entityType, operation.entityId);
      replaceMutableEntity(operation.entityType, localEntity, snapshot);
    }
    operation.status = 'confirmed';
    operation.serverEntityId = snapshot?.id || operation.serverEntityId || operation.entityId;
    operation.serverVersion = snapshot?.version ?? operation.serverVersion ?? null;
    operation.serverSnapshot = snapshot || operation.serverSnapshot || null;
    operation.confirmedAt = new Date().toISOString();
    operation.conflictReason = null;
  } else {
    operation.status = 'pending';
    operation.conflictReason = null;
    if (conflict.serverSnapshot) {
      operation.baseVersion = conflict.serverSnapshot.version ?? operation.baseVersion;
      operation.baseUpdatedAt = conflict.serverSnapshot.updatedAt ?? operation.baseUpdatedAt;
    }
  }

  state.syncConflicts = state.syncConflicts.filter((item) => item.id !== conflictId);
  addAudit('sync.conflict_resolved', `Conflit résolu (${resolution})`);
  await idbSet(IDB_STORE_QUEUE, operation);
  await idbSet(IDB_STORE_STATE, state, currentSessionKey);

  const status = getApiStatus();
  if (status.configured && status.reachable && status.authenticated) {
    if (resolution === 'server' && !conflict.serverSnapshot) await hydrateRemoteWorkspace();
    return syncPendingOperations();
  }
  state.meta.dataSource = 'local-pending';
  await idbSet(IDB_STORE_STATE, state, currentSessionKey);
  emit();
  return { synced: 0, conflicts: state.syncConflicts.length, deferred: syncQueue.length, reason: 'Conflit résolu localement.' };
}

// ---------- Isolation des sessions hors connexion & déconnexion ----------
// Comportement le plus sûr retenu pour la file hors ligne (syncQueue) avant une
// déconnexion ou un changement de compte/entreprise :
// - on tente D'ABORD de synchroniser les opérations en attente ;
// - si la synchronisation est impossible (hors ligne, conflit), la déconnexion est
//   BLOQUÉE et l'utilisateur doit choisir explicitement entre « rester connecté » et
//   « abandonner en connaissance de cause avec confirmation » ;
// - les opérations ne sont JAMAIS supprimées silencieusement : au changement de compte,
//   elles restent dans IndexedDB sous la clé de leur session d'origine et seront rejouées
//   à la prochaine connexion de cette session ; au logout avec abandon explicite, elles
//   sont purgées avec la session après confirmation de l'utilisateur.

export async function prepareSessionExit() {
  // Tente de synchroniser les opérations en attente de la session courante.
  // Retourne le nombre d'opérations qui restent non synchronisées.
  const pending = syncQueue.filter((op) => op.status !== 'confirmed');
  if (pending.length === 0) return { pending: 0 };
  const status = getApiStatus();
  const authenticatedSession = currentSessionKey !== LOCAL_PREVIEW_SESSION_KEY && status.authenticated;
  if (!authenticatedSession) {
    // Aperçu local non authentifié : les opérations restent isolées dans l'espace
    // local-preview et ne seront jamais poussées vers une entreprise réelle.
    return { pending: 0, isolatedPreviewOps: pending.length };
  }
  if (status.configured && status.reachable) {
    const result = await syncPendingOperations();
    const remaining = syncQueue.filter((op) => op.status !== 'confirmed').length;
    return { pending: remaining, reason: result?.reason };
  }
  return { pending: pending.length, reason: 'Backend injoignable (hors ligne).' };
}

export async function switchSession(identity, { abandonPending = false } = {}) {
  // Bascule vers une session authentifiée réelle (connexion, changement de compte/entreprise).
  // L'état et la file de sync de la session précédente ne sont JAMAIS rechargés ni mélangés :
  // ils restent dans IndexedDB sous leur propre clé et ne sont lus qu'à la prochaine
  // connexion de cette même session. abandonPending n'autorise aucune suppression ici :
  // il documente seulement que l'appelant a obtenu une confirmation explicite si des
  // opérations de l'ancienne session n'ont pas pu être synchronisées.
  const key = `${identity.companyId}:${identity.userId}`;
  if (key === currentSessionKey) {
    // Même session (ex. reconnexion après écran de connexion forcé) : recharger l'état
    // persisté et la file depuis IndexedDB, puis mettre à jour l'identité en mémoire.
    const saved = await idbGet(IDB_STORE_STATE, key);
    if (saved && saved.company && Array.isArray(saved.projects) && !saved.meta?.isDemoData) {
      state = saved;
    }
    state.session = { ...(state.session || {}), ...identity, authenticated: true };
    syncQueue = await loadSessionQueue(key);
    await idbSet(IDB_STORE_STATE, state, currentSessionKey);
    setLocalePrefs(state.company?.prefs);
    emit();
    return { ok: true, pending: 0 };
  }

  currentSessionKey = key;
  const saved = await idbGet(IDB_STORE_STATE, key);
  if (saved && saved.company && Array.isArray(saved.projects) && !saved.meta?.isDemoData) {
    // Retour d'un utilisateur connu sur cet appareil : retrouver son espace hors connexion
    // (les opérations en attente seront rejouées par l'hydratation distante).
    state = saved;
    state.session = { ...state.session, ...identity, authenticated: true };
  } else {
    state = createEmptyState();
    state.session = {
      userId: identity.userId,
      companyId: identity.companyId,
      name: identity.name || 'Compte',
      email: identity.email || '',
      role: identity.role || 'member',
      authenticated: true,
    };
  }
  syncQueue = await loadSessionQueue(key);
  await setSessionPointer(key, {
    companyId: identity.companyId,
    userId: identity.userId,
    authenticated: true,
  });
  setLocalePrefs(state.company?.prefs);
  emit();
  return { ok: true, pending: 0 };
}

export async function logoutCurrentSession({ abandonPending = false } = {}) {
  // Déconnexion complète :
  // 1. Révocation du refresh token côté serveur (POST /auth/logout). Les données métier
  //    déjà synchronisées côté serveur sont CONSERVÉES (aucune suppression distante).
  // 2. Purge du jeton d'accès en mémoire.
  // 3. Purge locale de la session authentifiée : workspace_state sous sa clé et file de
  //    sync de la session. Si des opérations en attente n'ont pas pu être synchronisées,
  //    la déconnexion est bloquée ({ blocked: true }) sauf abandonPending=true, qui ne
  //    doit être passé qu'après confirmation explicite de l'utilisateur.
  const status = getApiStatus();
  const pendingBefore = syncQueue.filter((op) => op.status !== 'confirmed').length;

  if (pendingBefore > 0 && !abandonPending) {
    const check = await prepareSessionExit();
    if (check.pending > 0) {
      return { ok: false, blocked: true, pending: check.pending, reason: check.reason };
    }
  }

  let remoteRevoked = true;
  if (status.configured) {
    try {
      await api.auth.logout();
    } catch {
      // Serveur injoignable : le cookie de refresh httpOnly ne peut pas être effacé en
      // JavaScript. Le purge local est tout de même effectué et l'appelant est prévenu
      // que la session distante restera active jusqu'à une reconnexion en ligne.
      remoteRevoked = false;
    }
  }

  if (currentSessionKey !== LOCAL_PREVIEW_SESSION_KEY) {
    // Purge locale de la session authentifiée uniquement (données non synchronisées).
    await idbDelete(IDB_STORE_STATE, currentSessionKey);
    const sessionOps = (await idbGetAll(IDB_STORE_QUEUE)).filter((op) => op.sessionKey === currentSessionKey);
    await Promise.all(sessionOps.map((operation) => idbDelete(IDB_STORE_QUEUE, operation.id)));
  }

  setAccessToken(null);
  currentSessionKey = LOCAL_PREVIEW_SESSION_KEY;
  const previewSaved = await idbGet(IDB_STORE_STATE, LOCAL_PREVIEW_SESSION_KEY);
  if (previewSaved && !previewSaved.meta?.isDemoData && previewSaved.company && Array.isArray(previewSaved.projects)) {
    state = previewSaved;
    state.session = { ...state.session, authenticated: false };
  } else {
    state = createEmptyState();
  }
  syncQueue = await loadSessionQueue(LOCAL_PREVIEW_SESSION_KEY);
  await setSessionPointer(LOCAL_PREVIEW_SESSION_KEY);
  setLocalePrefs(state.company?.prefs);
  emit();
  return { ok: true, remoteRevoked };
}

export function resetInMemoryState() {
  // Réinitialise l'état affiché SANS toucher à IndexedDB (production, écran de connexion
  // forcé au démarrage) : aucune donnée d'une session précédente n'est affichée, mais les
  // données persistées ne sont pas supprimées.
  state = createEmptyState();
  syncQueue = [];
  emit();
}
