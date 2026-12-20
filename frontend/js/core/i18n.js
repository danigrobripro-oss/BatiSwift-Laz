/**
 * BâtiSwift Laz — Internationalisation (i18n) et formats régionaux
 * Conçu dès le départ pour plusieurs langues, devises, formats de date,
 * formats numériques, fuseaux horaires et unités de mesure.
 */

const TRANSLATIONS = {
  fr: {
    brand_tagline: 'Votre activité, clairement organisée.',
    nav_workspace: 'ESPACE DE TRAVAIL',
    nav_dashboard: "Vue d'ensemble",
    nav_commercial_group: 'Gestion commerciale',
    nav_commercial: 'Vue commerciale',
    nav_quotes: 'Devis',
    nav_invoices: 'Factures',
    nav_payments: 'Paiements',
    nav_milestones: 'Acomptes & échéances',
    nav_projects_group: 'Gestion des chantiers',
    nav_projects: 'Tous les chantiers',
    nav_profitability: 'Budget & rentabilité',
    nav_finance: 'Gestion financière',
    nav_purchases: 'Achats & approvisionnements',
    nav_planning: 'Planning & Équipe',
    nav_documents: 'Documents',
    nav_contacts: 'Contacts',
    nav_help: 'Aide & tutoriels',
    nav_settings: 'Paramètres',
    quick_action: 'Nouvelle action',
    search_placeholder: 'Rechercher dans Laz…',
    notifications: 'Notifications',
    mark_all_read: 'Tout marquer comme lu',
    install_app: 'Installer Laz',
    offline_banner: 'Mode hors connexion — les modifications autorisées sont mises en file d’attente.',
    preview_banner_api_off: 'Mode aperçu local (API FastAPI non connectée) — les données sont stockées localement dans votre navigateur.',
    preview_banner_api_on: 'Connecté à l’API FastAPI',
    configure_api: 'Configurer',
    save: 'Enregistrer',
    cancel: 'Annuler',
    delete: 'Supprimer',
    edit: 'Modifier',
    close: 'Fermer',
    back: 'Retour',
    empty_default: 'Aucun élément pour le moment.',
    margin_disclaimer: 'Marge chantier avant frais généraux, fiscalité et charges non affectées. Ne constitue pas un bénéfice net.',
  },
  en: {
    brand_tagline: 'Your construction operations, clearly organized.',
    nav_workspace: 'WORKSPACE',
    nav_dashboard: 'Overview',
    nav_commercial_group: 'Commercial',
    nav_commercial: 'Commercial view',
    nav_quotes: 'Quotes',
    nav_invoices: 'Invoices',
    nav_payments: 'Payments',
    nav_milestones: 'Deposits & milestones',
    nav_projects_group: 'Projects',
    nav_projects: 'All projects',
    nav_profitability: 'Budget & margin',
    nav_finance: 'Financial overview',
    nav_purchases: 'Purchases & supply',
    nav_planning: 'Planning & Team',
    nav_documents: 'Documents',
    nav_contacts: 'Contacts',
    nav_help: 'Help & tutorials',
    nav_settings: 'Settings',
    quick_action: 'New action',
    search_placeholder: 'Search in Laz…',
    notifications: 'Notifications',
    mark_all_read: 'Mark all as read',
    install_app: 'Install Laz',
    offline_banner: 'Offline mode — allowed changes are queued for sync.',
    preview_banner_api_off: 'Local preview mode (FastAPI backend not connected) — data is stored locally in your browser.',
    preview_banner_api_on: 'Connected to FastAPI backend',
    configure_api: 'Configure',
    save: 'Save',
    cancel: 'Cancel',
    delete: 'Delete',
    edit: 'Edit',
    close: 'Close',
    back: 'Back',
    empty_default: 'No records yet.',
    margin_disclaimer: 'Project margin before company overhead, taxes, and unallocated expenses. Not net profit.',
  },
};

export const SUPPORTED_LOCALES = [
  { code: 'fr', label: 'Français', intl: 'fr-FR' },
  { code: 'en', label: 'English', intl: 'en-US' },
];

export const SUPPORTED_CURRENCIES = ['EUR', 'USD', 'GBP', 'CHF', 'CAD', 'MAD', 'XOF', 'AED'];

export const SUPPORTED_UNITS = [
  { code: 'metric', label: 'Métrique (m, m², m³, kg)' },
  { code: 'imperial', label: 'Impérial (ft, sq ft, cu yd, lb)' },
];

export const SUPPORTED_TIMEZONES = [
  'Europe/Paris',
  'Europe/Brussels',
  'Europe/Zurich',
  'Europe/London',
  'Africa/Casablanca',
  'Africa/Abidjan',
  'America/Montreal',
  'America/New_York',
  'Asia/Dubai',
];

let currentPrefs = {
  language: 'fr',
  currency: 'EUR',
  dateFormat: 'fr-FR',
  numberFormat: 'fr-FR',
  timezone: 'Europe/Paris',
  unitSystem: 'metric',
};

export function setLocalePrefs(prefs) {
  currentPrefs = { ...currentPrefs, ...(prefs || {}) };
}

export function getLocalePrefs() {
  return { ...currentPrefs };
}

export function t(key) {
  const dict = TRANSLATIONS[currentPrefs.language] || TRANSLATIONS.fr;
  return dict[key] || TRANSLATIONS.fr[key] || key;
}

export function formatMoney(amount, currencyOverride) {
  const num = Number(amount);
  const safeNum = Number.isFinite(num) ? num : 0;
  try {
    return new Intl.NumberFormat(currentPrefs.numberFormat || 'fr-FR', {
      style: 'currency',
      currency: currencyOverride || currentPrefs.currency || 'EUR',
      maximumFractionDigits: 2,
    }).format(safeNum);
  } catch {
    return `${safeNum.toFixed(2)} ${currencyOverride || currentPrefs.currency || 'EUR'}`;
  }
}

export function formatNumber(value, decimals = 1) {
  const num = Number(value);
  const safeNum = Number.isFinite(num) ? num : 0;
  try {
    return new Intl.NumberFormat(currentPrefs.numberFormat || 'fr-FR', {
      maximumFractionDigits: decimals,
    }).format(safeNum);
  } catch {
    return String(safeNum);
  }
}

export function formatDate(value) {
  if (!value) return '—';
  const date = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  try {
    return new Intl.DateTimeFormat(currentPrefs.dateFormat || 'fr-FR', {
      day: '2-digit',
      month: '2-digit',
      year: 'numeric',
      timeZone: currentPrefs.timezone || 'UTC',
    }).format(date);
  } catch {
    return date.toISOString().slice(0, 10);
  }
}

export function formatDateLong(value = new Date()) {
  const date = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  try {
    return new Intl.DateTimeFormat(currentPrefs.dateFormat || 'fr-FR', {
      weekday: 'long',
      day: 'numeric',
      month: 'long',
      year: 'numeric',
      timeZone: currentPrefs.timezone || 'UTC',
    }).format(date);
  } catch {
    return date.toISOString().slice(0, 10);
  }
}

export function formatRelativeTime(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const diffMin = Math.round((Date.now() - d.getTime()) / 60000);
  const isEn = currentPrefs.language === 'en';
  if (diffMin < 1) return isEn ? 'Just now' : "À l'instant";
  if (diffMin < 60) return isEn ? `${diffMin}m ago` : `Il y a ${diffMin} min`;
  const diffH = Math.round(diffMin / 60);
  if (diffH < 24) return isEn ? `${diffH}h ago` : `Il y a ${diffH} h`;
  const diffD = Math.round(diffH / 24);
  if (diffD === 1) return isEn ? 'Yesterday' : 'Hier';
  return formatDate(d);
}
