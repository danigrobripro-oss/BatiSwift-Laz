/**
 * Vue : Tableau de bord (Vue d'ensemble)
 * Tous les indicateurs sont calculés dynamiquement à partir du store (et filtrés selon le rôle).
 * Aucun location.reload() : navigation instantanée avec préservation de l'état.
 */

import { esc, initials } from '../core/security.js';
import { formatMoney, formatDateLong, formatRelativeTime, t } from '../core/i18n.js';
import { icon } from '../core/icons.js';
import {
  getState,
  visibleProjects,
  computeDocumentTotal,
  computeInvoicePaymentSummary,
  computeProjectProfitability,
  canAccess,
  ROLE_LABELS,
} from '../core/store.js';
import { metricCard, panel, statusBadge, contactName, projectName } from '../core/ui.js';

export function renderDashboard(container, { navigate, openQuickModal }) {
  const state = getState();
  const projects = visibleProjects(state);
  const activeProjects = projects.filter((p) => p.status === 'En cours');
  const pendingQuotes = state.quotes.filter((q) => ['Brouillon', 'À envoyer', 'Envoyé'].includes(q.status));
  const pendingQuotesTotal = pendingQuotes.reduce((s, q) => s + computeDocumentTotal(q.lines), 0);
  const acceptedQuotes = state.quotes.filter((q) => q.status === 'Accepté');
  const unpaidInvoices = state.invoices.filter((i) => !['Payée', 'Annulée'].includes(i.status));
  const unpaidTotal = unpaidInvoices.reduce((s, i) => s + computeInvoicePaymentSummary(i.id).remaining, 0);
  const monthExpenses = state.expenses.reduce((s, e) => s + Number(e.amount || 0), 0);
  const overdueTasks = state.tasks.filter((tk) => tk.status !== 'Terminée' && tk.date && tk.date < new Date().toISOString().slice(0, 10));
  const role = state.session?.role || 'owner';

  // Alertes budget issues des vrais calculs
  const budgetAlerts = activeProjects
    .map((p) => ({ p, prof: computeProjectProfitability(p.id) }))
    .filter(({ prof }) => prof && prof.alerts.some((a) => a.level === 'bad'));

  const showOnboarding =
    state.projects.length === 0 && state.contacts.length === 0 && state.quotes.length === 0;

  const attentionItems = [];
  if (budgetAlerts.length > 0 && canAccess(state, 'profitability', 'view')) {
    attentionItems.push({
      page: 'profitability',
      tone: 'red',
      iconName: 'alert',
      title: `${budgetAlerts.length} chantier(s) avec alerte budget`,
      sub: budgetAlerts.map((b) => b.p.name).slice(0, 2).join(', '),
    });
  }
  if (pendingQuotes.length > 0 && canAccess(state, 'quotes', 'view')) {
    attentionItems.push({
      page: 'quotes',
      tone: 'purple',
      iconName: 'commercial',
      title: `Suivre ${pendingQuotes.length} devis en attente`,
      sub: `${formatMoney(pendingQuotesTotal)} à relancer ou envoyer`,
    });
  }
  if (overdueTasks.length > 0) {
    attentionItems.push({
      page: 'planning',
      tone: 'orange',
      iconName: 'clock',
      title: `${overdueTasks.length} tâche(s) en retard`,
      sub: overdueTasks[0].title,
    });
  }
  const lateInvoices = state.invoices.filter((i) => i.status === 'En retard');
  if (lateInvoices.length > 0 && canAccess(state, 'invoices', 'view')) {
    attentionItems.push({
      page: 'invoices',
      tone: 'red',
      iconName: 'finance',
      title: `${lateInvoices.length} facture(s) en retard`,
      sub: lateInvoices.map((i) => i.reference).slice(0, 2).join(', '),
    });
  }
  const pendingPurchases = state.purchases.filter((p) => p.status === 'Commandé' || !p.expenseId);
  if (pendingPurchases.length > 0 && canAccess(state, 'purchases', 'view')) {
    attentionItems.push({
      page: 'purchases',
      tone: 'grey',
      iconName: 'purchases',
      title: `${pendingPurchases.length} achat(s) à suivre`,
      sub: 'Livraison ou enregistrement en dépense',
    });
  }

  const onboardingHtml = showOnboarding
    ? panel(
        'Démarrer votre espace BâtiSwift Laz',
        'Choisissez librement votre première action — aucun parcours imposé.',
        `<div class="onboarding-actions">
          <button type="button" class="button button-primary" data-page="projects">${icon('plus', 15)} Créer un chantier</button>
          <button type="button" class="button button-secondary" data-page="contacts">Ajouter un client</button>
          <button type="button" class="button button-secondary" data-page="quotes">Créer un devis</button>
          <button type="button" class="button button-secondary" data-page="purchases">Enregistrer un achat</button>
        </div>`
      )
    : '';

  const kpisHtml =
    role === 'member'
      ? `
        ${metricCard('Chantiers affectés', String(projects.length).padStart(2, '0'), `${activeProjects.length} en cours`, 'projects', 'violet')}
        ${metricCard('Mes tâches à faire', String(state.tasks.filter((tk) => tk.assigneeId === state.session.userId && tk.status !== 'Terminée').length).padStart(2, '0'), `${overdueTasks.length} en retard`, 'planning')}
        ${metricCard('Heures enregistrées', `${state.timeEntries.filter((te) => te.memberId === state.session.userId).reduce((s, te) => s + Number(te.hours || 0), 0)} h`, 'Sur mes chantiers', 'clock')}
        ${metricCard('Documents accessibles', String(state.documents.length).padStart(2, '0'), 'Bibliothèque partagée', 'documents')}
      `
      : `
        ${metricCard('Chantiers en cours', String(activeProjects.length).padStart(2, '0'), `sur ${projects.length} chantier(s)`, 'projects', 'violet')}
        ${metricCard('Devis à suivre', String(pendingQuotes.length).padStart(2, '0'), `${formatMoney(pendingQuotesTotal)} · ${acceptedQuotes.length} accepté(s)`, 'commercial')}
        ${metricCard('Factures à recevoir', String(unpaidInvoices.length).padStart(2, '0'), `${formatMoney(unpaidTotal)} restant dû`, 'finance')}
        ${metricCard('Dépenses enregistrées', formatMoney(monthExpenses), `${state.expenses.length} écriture(s)`, 'trendUp')}
      `;

  const projectsHtml = projects.length
    ? projects
        .slice(0, 5)
        .map(
          (p) => `
      <button type="button" class="project-row project-row-btn" data-open-project="${esc(p.id)}">
        <div class="project-symbol ${p.status === 'En cours' ? 'symbol-purple' : 'symbol-grey'}">${esc(initials(p.name))}</div>
        <div class="project-info">
          <strong>${esc(p.name)}</strong>
          <span>${esc(contactName(state, p.clientId))} · ${esc(p.type || 'Chantier')}</span>
          <div class="progress-track"><i style="width:${Math.min(100, Math.max(0, Number(p.progress) || 0))}%"></i></div>
        </div>
        <div class="project-progress">
          <strong>${esc(Number(p.progress) || 0)} %</strong>
          <small>${statusBadge(p.status)}</small>
        </div>
      </button>
    `
        )
        .join('')
    : `<p class="muted-copy">Aucun chantier visible pour votre profil.</p>`;

  const activityHtml = state.auditLogs.length
    ? state.auditLogs
        .slice(0, 5)
        .map(
          (a) => `
      <div class="activity-item">
        <span class="activity-avatar avatar-purple">${esc(initials(a.actor))}</span>
        <div>
          <strong>${esc(a.summary)}</strong>
          <p>${esc(a.actor)} · ${esc(a.action)}</p>
          <small>${esc(formatRelativeTime(a.createdAt))}</small>
        </div>
      </div>
    `
        )
        .join('')
    : `<p class="muted-copy">Aucune activité enregistrée.</p>`;

  const upcoming = [...state.tasks]
    .filter((tk) => tk.status !== 'Terminée')
    .sort((a, b) => String(a.date || '9999').localeCompare(String(b.date || '9999')))
    .slice(0, 4);

  const scheduleHtml = upcoming.length
    ? upcoming
        .map((tk) => {
          const d = tk.date ? new Date(tk.date) : null;
          const day = d && !Number.isNaN(d.getTime()) ? String(d.getDate()).padStart(2, '0') : '—';
          const month =
            d && !Number.isNaN(d.getTime())
              ? d.toLocaleDateString(state.company?.prefs?.dateFormat || 'fr-FR', { month: 'short' }).toUpperCase()
              : '';
          return `
        <div class="schedule-item">
          <div class="date-block"><strong>${esc(day)}</strong><small>${esc(month)}</small></div>
          <div>
            <strong>${esc(tk.title)}</strong>
            <p>${esc(projectName(state, tk.projectId))}</p>
          </div>
          <span class="schedule-tag ${tk.priority === 'high' ? 'tag-violet' : ''}">${esc(tk.type || 'Tâche')}</span>
        </div>`;
        })
        .join('')
    : `<p class="muted-copy">Aucune intervention planifiée.</p>`;

  container.innerHTML = `
    <div class="page-heading">
      <div>
        <div class="eyebrow">${esc(formatDateLong().toUpperCase())} · ${esc(ROLE_LABELS[role] || role)}</div>
        <h1>Bonjour, ${esc(state.session?.name || 'bienvenue')}.</h1>
        <p class="page-subtitle">Vue d’ensemble calculée depuis vos données actives.</p>
      </div>
      <div class="page-heading-actions">
        <button type="button" class="button button-primary" id="dashQuickAdd">${icon('plus', 15)} ${esc(t('quick_action'))}</button>
      </div>
    </div>

    ${onboardingHtml}

    <section class="metric-grid" aria-label="Indicateurs clés">${kpisHtml}</section>

    <div class="dashboard-grid">
      ${panel(
        'Chantiers actifs',
        'Suivi en temps réel de l’avancement.',
        `<div class="project-list">${projectsHtml}</div>`,
        `<a class="inline-link" href="#projects" data-page="projects">Tous les chantiers ${icon('arrowRight', 13)}</a>`
      )}

      ${panel(
        'À traiter',
        'Actions prioritaires calculées.',
        `<div class="attention-list">${
          attentionItems.length
            ? attentionItems
                .map(
                  (item) => `
          <a href="#${esc(item.page)}" data-page="${esc(item.page)}" class="attention-item">
            <span class="attention-icon attention-${esc(item.tone)}">${icon(item.iconName, 14)}</span>
            <span><strong>${esc(item.title)}</strong><small>${esc(item.sub)}</small></span>
            <span class="item-arrow">${icon('arrowRight', 14)}</span>
          </a>`
                )
                .join('')
            : `<p class="muted-copy">Tout est à jour.</p>`
        }</div>`,
        `<span class="count-badge">${attentionItems.length}</span>`
      )}

      ${panel(
        'Activité récente',
        'Journal des dernières opérations.',
        `<div class="activity-list">${activityHtml}</div>`,
        `<a class="inline-link" href="#settings" data-page="settings">Journal d’audit</a>`
      )}

      ${panel(
        'Prochainement',
        'Tâches, livraisons et interventions à venir.',
        `<div class="schedule-list">${scheduleHtml}</div>`,
        `<a class="inline-link" href="#planning" data-page="planning">Voir le planning ${icon('arrowRight', 13)}</a>`
      )}
    </div>
  `;

  container.querySelector('#dashQuickAdd')?.addEventListener('click', () => openQuickModal?.());
  container.querySelectorAll('[data-open-project]').forEach((btn) => {
    btn.addEventListener('click', () => navigate('projectDetail', { id: btn.dataset.openProject }));
  });
}
