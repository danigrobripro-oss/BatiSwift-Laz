/**
 * BâtiSwift Laz — Point d'entrée frontend (ES modules natifs, sans bundler requis)
 */

import { esc, initials } from './core/security.js';
import { t, formatRelativeTime } from './core/i18n.js';
import { icon } from './core/icons.js';
import { api, checkApiHealth, getApiStatus, setAccessToken, setRefreshHandler, subscribeApiStatus } from './core/api.js';
import {
  initStore,
  hydrateRemoteWorkspace,
  syncPendingOperations,
  getState,
  subscribe,
  visibleProjects,
  markAllNotificationsRead,
  markNotificationRead,
  resetInMemoryState,
  switchSession,
  ROLE_LABELS,
  canAccess,
} from './core/store.js';
import { initPWA, triggerInstall } from './core/pwa.js';
import { openModal, closeModal, showToast, contactName, projectName } from './core/ui.js';
import { loader, playWelcome } from './core/loading.js';

import { renderDashboard } from './views/dashboard.js';
import { renderContacts, openContactForm } from './views/contacts.js';
import { renderCommercial, renderQuotes, renderInvoices, renderPayments, renderMilestones, openInvoiceModal } from './views/commercial.js';
import { renderProjects, renderProjectDetail, openProjectForm } from './views/projects.js';
import { renderProfitability } from './views/profitability.js';
import { renderFinance, openExpenseModal } from './views/finance.js';
import { renderPurchases, openPurchaseModal } from './views/purchases.js';
import { renderPlanning, openTaskModal } from './views/planning.js';
import { renderDocuments } from './views/documents.js';
import { renderNotifications } from './views/notifications.js';
import { renderSettings } from './views/settings.js';
import { renderHelp } from './views/help.js';
import { consumeSsoRedirect, openAuthModal } from './views/auth.js';

const PAGE_LABELS = {
  dashboard: "Vue d'ensemble",
  commercial: 'Vue commerciale',
  quotes: 'Devis',
  invoices: 'Factures',
  payments: 'Paiements',
  milestones: 'Acomptes & échéances',
  projects: 'Tous les chantiers',
  projectDetail: 'Fiche chantier',
  profitability: 'Budget & rentabilité',
  finance: 'Gestion financière',
  purchases: 'Achats & approvisionnements',
  planning: 'Planning & Équipe',
  documents: 'Documents',
  contacts: 'Contacts',
  notifications: 'Notifications',
  help: 'Aide & tutoriels',
  settings: 'Paramètres',
};

let currentPage = 'dashboard';
let currentParams = {};
let navigationSeq = 0;

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

function updateChrome() {
  const state = getState();
  const apiStatus = getApiStatus();

  const wsName = $('#workspaceName');
  const wsAvatar = $('#workspaceAvatar');
  if (wsName) wsName.textContent = state.company.name;
  if (wsAvatar) wsAvatar.textContent = initials(state.company.name);

  const role = state.session?.role || 'owner';
  const userName = $('#sidebarUserName');
  const userRole = $('#sidebarUserRole');
  const userAvatar = $('#sidebarUserAvatar');
  const topAvatar = $('#topbarUserAvatar');
  if (userName) userName.textContent = state.session?.name || 'Compte';
  if (userRole) userRole.textContent = ROLE_LABELS[role] || role;
  if (userAvatar) userAvatar.textContent = initials(state.session?.name);
  if (topAvatar) topAvatar.textContent = initials(state.session?.name);

  // Mode badge honnête (FastAPI, cache local et erreurs partielles)
  const modeBanner = $('#apiModeBanner');
  if (modeBanner) {
    const remoteErrorCount = Object.keys(state.meta?.remoteErrors || {}).length;
    const subscription = state.session?.subscription;
    const entitlementNote = state.session?.authenticated && subscription?.registryStatus === 'unavailable'
      ? ' · Vérification des droits indisponible : les écritures payantes sont temporairement bloquées'
      : state.session?.authenticated && subscription?.registryStatus === 'available' && !subscription.lazActive
        ? ' · Accès Laz en consultation seule (aucun abonnement Laz actif)'
        : '';
    const pendingNote = state.meta?.dataSource === 'local-pending'
      ? ' · Modifications locales en attente de synchronisation'
      : '';
    if (apiStatus.mode === 'fastapi') {
      modeBanner.className = `mode-banner ${remoteErrorCount > 0 ? 'mode-local' : 'mode-live'}`;
      const remoteNote = remoteErrorCount > 0
        ? ` · ${remoteErrorCount} module(s) en erreur ou utilisant le cache local`
        : '';
      modeBanner.innerHTML = `${icon(remoteErrorCount > 0 || Boolean(entitlementNote) ? 'alert' : 'check', 13)} <span>${esc(t('preview_banner_api_on'))} (${esc(apiStatus.baseUrl)})${esc(remoteNote)}${esc(entitlementNote)}${esc(pendingNote)}</span>`;
    } else {
      modeBanner.className = 'mode-banner mode-local';
      const demoNote = state.meta?.isDemoData ? ' · Données fictives de démonstration, non enregistrées dans PostgreSQL' : '';
      modeBanner.innerHTML = `${icon('alert', 13)} <span>${esc(t('preview_banner_api_off'))}${esc(demoNote)}${esc(pendingNote)}</span> <button type="button" class="text-button" data-page="settings">${esc(t('configure_api'))}</button>`;
    }
  }

  // Notifications popover & dot
  const unread = state.notifications.filter((n) => !n.read);
  const dot = $('#notificationDot');
  if (dot) dot.hidden = unread.length === 0;
  const popList = $('#notificationPopoverList');
  if (popList) {
    popList.innerHTML = state.notifications.length
      ? state.notifications
          .slice(0, 5)
          .map(
            (n) => `
          <button type="button" class="notification-item notif-pop-btn ${n.read ? 'is-read' : ''}" data-pop-notif="${esc(n.id)}">
            <span class="notification-symbol ${n.kind === 'alert' ? 'warning' : 'purple'}">${icon(n.kind === 'alert' ? 'alert' : 'bell', 13)}</span>
            <div><strong>${esc(n.title)}</strong><p>${esc(n.body)}</p><small>${esc(formatRelativeTime(n.createdAt))}</small></div>
          </button>`
          )
          .join('')
      : `<div class="notif-empty">Aucune notification.</div>`;

    popList.querySelectorAll('[data-pop-notif]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const n = state.notifications.find((x) => x.id === btn.dataset.popNotif);
        if (!n) return;
        await markNotificationRead(n.id);
        $('#notificationPopover').hidden = true;
        navigate(n.targetPage || 'dashboard', n.targetId ? { id: n.targetId } : {});
      });
    });
  }
}

async function navigate(page, params = {}) {
  const target = PAGE_LABELS[page] ? page : 'dashboard';
  currentPage = target;
  currentParams = params || {};

  const container = $('#pageContent');
  if (!container) return;

  const navigationId = ++navigationSeq;
  const pageLoad = loader.show({ delay: 80, min: 160, label: `Chargement : ${PAGE_LABELS[target] || target}` });
  await new Promise((resolve) => requestAnimationFrame(resolve));
  if (navigationId !== navigationSeq) {
    pageLoad.hide();
    return;
  }

  const ctx = {
    navigate,
    params: currentParams,
    openQuickModal,
    onLocaleChanged: () => {
      updateChrome();
      navigate(currentPage, currentParams);
    },
    onRoleChanged: () => {
      updateChrome();
      navigate(currentPage, currentParams);
    },
  };

  try {
    switch (target) {
    case 'dashboard': renderDashboard(container, ctx); break;
    case 'commercial': renderCommercial(container, ctx); break;
    case 'quotes': renderQuotes(container, ctx); break;
    case 'invoices': renderInvoices(container, ctx); break;
    case 'payments': renderPayments(container, ctx); break;
    case 'milestones': renderMilestones(container, ctx); break;
    case 'projects': renderProjects(container, ctx); break;
    case 'projectDetail': renderProjectDetail(container, ctx); break;
    case 'profitability': renderProfitability(container, ctx); break;
    case 'finance': renderFinance(container, ctx); break;
    case 'purchases': renderPurchases(container, ctx); break;
    case 'planning': renderPlanning(container, ctx); break;
    case 'documents': renderDocuments(container, ctx); break;
    case 'contacts': renderContacts(container, ctx); break;
    case 'notifications': renderNotifications(container, ctx); break;
    case 'settings': renderSettings(container, ctx); break;
    case 'help': renderHelp(container, ctx); break;
    default: renderDashboard(container, ctx);
    }
  } finally {
    pageLoad.hide();
  }

  // Active nav highlighting
  const activeKey = target === 'projectDetail' ? 'projects' : target;
  $$('.main-nav [data-page], .sidebar-bottom [data-page], .mobile-bottom-nav [data-page]').forEach((el) => {
    el.classList.toggle('active', el.dataset.page === activeKey);
  });

  const crumb = $('#breadcrumbCurrent');
  if (crumb) crumb.textContent = PAGE_LABELS[target] || target;
  document.title = `BâtiSwift Laz — ${PAGE_LABELS[target] || target}`;

  const hash = params?.id ? `#${target}/${encodeURIComponent(params.id)}` : `#${target}`;
  if (location.hash !== hash) {
    history.replaceState(null, '', hash);
  }

  closeMobileMenu();
  window.scrollTo({ top: 0, behavior: 'auto' });
}

function openMobileMenu() {
  $('#sidebar')?.classList.add('is-open');
  $('#mobileOverlay')?.classList.add('is-visible');
}

function closeMobileMenu() {
  $('#sidebar')?.classList.remove('is-open');
  $('#mobileOverlay')?.classList.remove('is-visible');
}

function openQuickModal() {
  const state = getState();
  openModal({
    eyebrow: 'ACTION RAPIDE',
    title: 'Que souhaitez-vous faire ?',
    size: 'md',
    bodyHtml: `
      <div class="quick-action-grid">
        ${canAccess(state, 'projects', 'create') ? `<button type="button" data-quick="project"><span>${icon('projects', 15)}</span><strong>Créer un chantier</strong></button>` : ''}
        ${canAccess(state, 'quotes', 'create') ? `<button type="button" data-quick="quote"><span>${icon('commercial', 15)}</span><strong>Créer un devis</strong></button>` : ''}
        ${canAccess(state, 'invoices', 'create') ? `<button type="button" data-quick="invoice"><span>${icon('file', 15)}</span><strong>Créer une facture</strong></button>` : ''}
        ${canAccess(state, 'finance', 'create') ? `<button type="button" data-quick="expense"><span>${icon('finance', 15)}</span><strong>Enregistrer une dépense</strong></button>` : ''}
        ${canAccess(state, 'purchases', 'create') ? `<button type="button" data-quick="purchase"><span>${icon('purchases', 15)}</span><strong>Enregistrer un achat</strong></button>` : ''}
        ${canAccess(state, 'planning', 'create') ? `<button type="button" data-quick="task"><span>${icon('planning', 15)}</span><strong>Ajouter une tâche</strong></button>` : ''}
        ${canAccess(state, 'contacts', 'create') ? `<button type="button" data-quick="contact"><span>${icon('contacts', 15)}</span><strong>Ajouter un contact</strong></button>` : ''}
        ${canAccess(state, 'documents', 'create') ? `<button type="button" data-quick="document"><span>${icon('documents', 15)}</span><strong>Ajouter un document</strong></button>` : ''}
      </div>
    `,
    onMount: (modal) => {
      modal.querySelectorAll('[data-quick]').forEach((btn) => {
        btn.addEventListener('click', () => {
          closeModal();
          const a = btn.dataset.quick;
          if (a === 'project') openProjectForm(null, (p) => navigate('projectDetail', { id: p.id }));
          else if (a === 'quote') navigate('quotes', { editor: 'new' });
          else if (a === 'invoice') openInvoiceModal(null, () => navigate('invoices'));
          else if (a === 'expense') openExpenseModal(() => navigate('finance'));
          else if (a === 'purchase') openPurchaseModal(() => navigate('purchases'));
          else if (a === 'task') openTaskModal(() => navigate('planning'));
          else if (a === 'contact') openContactForm(null, () => navigate('contacts'));
          else if (a === 'document') navigate('documents');
        });
      });
    },
  });
}

function openGlobalSearch(initialQuery = '') {
  const runLocalSearch = (q) => {
    const query = q.trim().toLowerCase();
    const state = getState();
    const allowedProjects = visibleProjects(state);
    const allowedProjectIds = new Set(allowedProjects.map((p) => p.id));
    const hits = [];
    if (query.length >= 1) {
      allowedProjects
        .filter((p) => p.name.toLowerCase().includes(query) || (p.address || '').toLowerCase().includes(query))
        .forEach((p) => hits.push({ label: p.name, sub: `Chantier · ${contactName(state, p.clientId)}`, page: 'projectDetail', id: p.id }));
      state.contacts.filter((c) => c.name.toLowerCase().includes(query) || (c.email || '').toLowerCase().includes(query))
        .forEach((c) => hits.push({ label: c.name, sub: `Contact · ${c.type}`, page: 'contacts' }));
      state.quotes.filter((x) => x.reference.toLowerCase().includes(query) || x.object.toLowerCase().includes(query))
        .forEach((x) => hits.push({ label: `${x.reference} — ${x.object}`, sub: 'Devis', page: 'quotes' }));
      state.invoices.filter((x) => x.reference.toLowerCase().includes(query) || (x.object || '').toLowerCase().includes(query))
        .forEach((x) => hits.push({ label: `${x.reference} — ${x.object}`, sub: 'Facture', page: 'invoices' }));
      state.documents.filter((x) => x.name.toLowerCase().includes(query))
        .forEach((x) => hits.push({ label: x.name, sub: 'Document', page: 'documents' }));
      state.tasks
        .filter((x) => (!x.projectId || allowedProjectIds.has(x.projectId)) && x.title.toLowerCase().includes(query))
        .forEach((x) => hits.push({ label: x.title, sub: `Tâche · ${projectName(state, x.projectId)}`, page: 'planning' }));
      state.expenses
        .filter((x) => (!x.projectId || allowedProjectIds.has(x.projectId)) && x.label.toLowerCase().includes(query))
        .forEach((x) => hits.push({ label: x.label, sub: 'Dépense', page: 'finance' }));
    }
    return hits.slice(0, 16);
  };

  openModal({
    eyebrow: 'RECHERCHE GLOBALE',
    title: 'Rechercher dans Laz',
    size: 'md',
    bodyHtml: `
      <label class="module-search search-modal-input">${icon('search', 16)}<input id="globalSearchModalInput" placeholder="Client, chantier, devis, facture, document, tâche…" value="${esc(initialQuery)}"></label>
      <div class="search-results" id="globalSearchResults"></div>
    `,
    onMount: (modal) => {
      const input = modal.querySelector('#globalSearchModalInput');
      const results = modal.querySelector('#globalSearchResults');
      let searchSeq = 0;
      const renderHits = (hits) => {
        results.innerHTML = !input.value.trim()
          ? '<p class="muted-copy">Saisissez un mot-clé pour rechercher dans tous vos modules.</p>'
          : hits.length
            ? hits
                .map(
                  (h) => `<button type="button" class="search-hit" data-hit-page="${esc(h.page)}" data-hit-id="${esc(h.id || '')}"><strong>${esc(h.label)}</strong><small>${esc(h.sub)}</small></button>`
                )
                .join('')
            : '<p class="muted-copy">Aucun résultat trouvé.</p>';
        results.querySelectorAll('[data-hit-page]').forEach((b) => {
          b.addEventListener('click', () => {
            closeModal();
            navigate(b.dataset.hitPage, b.dataset.hitId ? { id: b.dataset.hitId } : {});
          });
        });
      };
      const drawHits = async () => {
        const q = input.value.trim();
        const mySeq = ++searchSeq;
        const apiStatus = getApiStatus();
        if (q && apiStatus.mode === 'fastapi' && apiStatus.authenticated) {
          try {
            const remote = await api.search(q);
            if (mySeq !== searchSeq) return;
            const merged = [];
            for (const [group, items] of Object.entries(remote || {})) {
              for (const item of items || []) {
                const page = item.page === 'projects' ? 'projectDetail' : (item.page === 'commercial' ? 'quotes' : item.page);
                merged.push({ label: item.label, sub: `${group} · ${item.meta || ''}`, page, id: page === 'projectDetail' ? item.id : '' });
              }
            }
            renderHits(merged.slice(0, 16));
            return;
          } catch {
            // Fallback local cache if API search fails offline
          }
        }
        renderHits(runLocalSearch(q));
      };
      input.addEventListener('input', drawHits);
      drawHits();
    },
  });
}

function hydrateIcons() {
  $$('[data-icon]').forEach((el) => {
    const name = el.dataset.icon;
    const size = Number(el.dataset.iconSize) || 16;
    el.innerHTML = icon(name, size);
  });
}

async function bootstrap() {
  playWelcome({ once: true });
  hydrateIcons();
  setRefreshHandler(async () => {
    try {
      const refreshed = await api.auth.refresh();
      setAccessToken(refreshed.access_token);
      return true;
    } catch {
      setAccessToken(null);
      return false;
    }
  });
  await initStore();
  subscribe(() => updateChrome());
  subscribeApiStatus(() => updateChrome());

  if (getApiStatus().configured) {
    checkApiHealth()
      .then(async () => {
        const status = getApiStatus();
        if (!status.reachable) return undefined; // Dev local-preview : comportement inchangé.

        // Configuration publique (Tâche 3) : l'aperçu local « local-preview » (session
        // owner par défaut sans authentification) n'est autorisé qu'hors production.
        // En cas d'échec de lecture de la configuration, on refuse le local-preview
        // (fail closed).
        let allowLocalPreview = true;
        try {
          const publicConfig = await api.auth.config();
          allowLocalPreview = publicConfig.allow_local_preview !== false;
        } catch {
          allowLocalPreview = false;
        }

        if (!status.authenticated) {
          // Réouverture silencieuse de session via le cookie de refresh httpOnly.
          // La session réouverte est alignée sur la session persistée (isolation) :
          // si le cookie appartient à un autre compte, on bascule vers SA session.
          try {
            const refreshed = await api.auth.refresh();
            setAccessToken(refreshed.access_token);
            const companyId = refreshed.active_membership?.company_id;
            const userId = refreshed.user?.id;
            if (companyId && userId) {
              await switchSession({
                companyId,
                userId,
                name: refreshed.user?.full_name,
                email: refreshed.user?.email,
                role: refreshed.active_membership?.role,
              });
            }
          } catch {
            setAccessToken(null);
          }
        }

        // Retour du callback SSO OIDC (?sso=...) : la session a été réouverte
        // silencieusement ci-dessus via le cookie de refresh posé par le callback.
        consumeSsoRedirect();

        if (!getApiStatus().authenticated && !allowLocalPreview) {
          // Production sans session authentifiable : pas de session owner par défaut.
          // L'état affiché est réinitialisé en mémoire (IndexedDB intact, aucune donnée
          // supprimée) et l'écran de connexion est forcé.
          resetInMemoryState();
          updateChrome();
          openAuthModal(() => updateChrome(), { required: true });
          return undefined;
        }

        if (getApiStatus().authenticated) {
          await hydrateRemoteWorkspace();
          await syncPendingOperations();
        }
        return undefined;
      })
      .catch(() => {});
  }

  initPWA(() => updateChrome());
  updateChrome();

  // Delegated navigation for all static & dynamic [data-page] elements
  document.addEventListener('click', (event) => {
    const link = event.target.closest('[data-page]');
    if (!link) return;
    event.preventDefault();
    navigate(link.dataset.page);
  });

  // Collapsible nav groups
  $$('.nav-group-toggle').forEach((button) => {
    button.addEventListener('click', () => {
      const group = button.closest('.nav-group');
      const collapsed = group.classList.toggle('is-collapsed');
      button.setAttribute('aria-expanded', String(!collapsed));
    });
  });

  // Sidebar collapse (desktop) & mobile drawer
  $('#sidebarCollapseBtn')?.addEventListener('click', () => {
    $('#appShell')?.classList.toggle('sidebar-collapsed');
  });
  $('#mobileMenu')?.addEventListener('click', openMobileMenu);
  $('#mobileOverlay')?.addEventListener('click', closeMobileMenu);
  $('#mobileQuickAdd')?.addEventListener('click', openQuickModal);

  // Notifications popover
  $('#notificationButton')?.addEventListener('click', (e) => {
    e.stopPropagation();
    $('#notificationPopover').hidden = !$('#notificationPopover').hidden;
  });
  document.addEventListener('click', (e) => {
    if (!e.target.closest('.popover-wrap')) {
      const pop = $('#notificationPopover');
      if (pop) pop.hidden = true;
    }
  });
  $('#markAllRead')?.addEventListener('click', async () => {
    await markAllNotificationsRead();
    showToast('Notifications marquées comme lues.');
  });
  $('#viewAllNotifBtn')?.addEventListener('click', () => {
    $('#notificationPopover').hidden = true;
    navigate('notifications');
  });

  // Auth / profile button
  $('#profileButton')?.addEventListener('click', () => openAuthModal(() => updateChrome()));
  $('#sidebarAccountBtn')?.addEventListener('click', () => openAuthModal(() => updateChrome()));

  // PWA install triggers
  $$('[data-pwa-install]').forEach((btn) => btn.addEventListener('click', triggerInstall));

  // Global search (Enter, Ctrl/Cmd+K, or clicking the icon — lets user type directly in input)
  $('#globalSearch')?.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      openGlobalSearch(e.currentTarget.value);
    }
  });
  $('#globalSearchTrigger')?.addEventListener('click', (e) => {
    if (e.target.closest('input')) return;
    openGlobalSearch($('#globalSearch')?.value || '');
  });

  document.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      openGlobalSearch($('#globalSearch')?.value || '');
    }
    if (e.key === 'Escape') {
      closeModal();
      closeMobileMenu();
      const pop = $('#notificationPopover');
      if (pop) pop.hidden = true;
    }
  });

  window.addEventListener('hashchange', () => {
    const h = location.hash.slice(1);
    if (!h) {
      navigate('dashboard');
      return;
    }
    const [page, id] = h.split('/');
    navigate(page, id ? { id: decodeURIComponent(id) } : {});
  });

  // Initial route from hash
  const rawHash = location.hash.slice(1);
  if (rawHash) {
    const [page, id] = rawHash.split('/');
    navigate(page, id ? { id: decodeURIComponent(id) } : {});
  } else {
    navigate('dashboard');
  }
}

bootstrap();
