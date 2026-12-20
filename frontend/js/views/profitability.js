/**
 * Vue : Budget & rentabilité consolidée (par chantier, avant frais généraux et fiscalité)
 */

import { esc } from '../core/security.js';
import { formatMoney, t } from '../core/i18n.js';
import { icon } from '../core/icons.js';
import { getState, visibleProjects, computeProjectProfitability, canAccess } from '../core/store.js';
import { pageShell, metricCard, panel, dataTable, statusBadge, accessDeniedState } from '../core/ui.js';

export function renderProfitability(container, { navigate }) {
  const state = getState();
  if (!canAccess(state, 'profitability', 'view')) {
    container.innerHTML = accessDeniedState('Budget & rentabilité');
    return;
  }

  const projects = visibleProjects(state);
  const items = projects.map((p) => ({ p, prof: computeProjectProfitability(p.id) }));

  const totalPlannedRev = items.reduce((s, x) => s + x.prof.plannedRevenue, 0);
  const totalForecastCost = items.reduce((s, x) => s + x.prof.forecast.total, 0);
  const totalActualCost = items.reduce((s, x) => s + x.prof.actual.total, 0);
  const totalMargin = items.reduce((s, x) => s + x.prof.actualMargin, 0);

  const mat = items.reduce((s, x) => s + x.prof.actual.materials, 0);
  const lab = items.reduce((s, x) => s + x.prof.actual.labor, 0);
  const sub = items.reduce((s, x) => s + x.prof.actual.subcontract, 0);
  const oth = items.reduce((s, x) => s + x.prof.actual.other, 0);
  const sumCost = Math.max(1, mat + lab + sub + oth);

  const pct = (v) => Math.round((v / sumCost) * 100);
  const allAlerts = items.flatMap(({ p, prof }) => prof.alerts.map((a) => ({ project: p, ...a })));

  container.innerHTML = `
    ${pageShell(
      'PILOTAGE CHANTIERS',
      'Budget & rentabilité',
      'Comparez le prévisionnel au réel avec des formules transparentes et vérifiables.'
    )}
    <div class="notice-box">
      <strong>Lecture des indicateurs</strong>
      <p>${esc(t('margin_disclaimer'))}</p>
    </div>
    <div class="metric-grid">
      ${metricCard('Revenus prévus', formatMoney(totalPlannedRev), `${projects.length} chantier(s)`, 'commercial', 'violet')}
      ${metricCard('Coûts prévus', formatMoney(totalForecastCost), 'Budget initial cumulé', 'finance')}
      ${metricCard('Coûts réels', formatMoney(totalActualCost), 'Dépenses + heures équipe', 'trendUp')}
      ${metricCard('Marge chantier cumulée', formatMoney(totalMargin), 'Avant frais généraux', 'check', 'violet')}
    </div>
    ${panel(
      'Rentabilité par chantier',
      'Cliquez sur un chantier pour ajuster son budget ou consulter le détail.',
      dataTable(
        ['Chantier', 'Revenus prévus', 'Facturé', 'Coûts prévus', 'Coûts réels', 'Marge estimée', 'État'],
        items.map(({ p, prof }) => {
          const hasBad = prof.alerts.some((a) => a.level === 'bad');
          return `
            <tr>
              <td><button type="button" class="link-cell" data-open-prj="${esc(p.id)}"><strong>${esc(p.name)}</strong></button></td>
              <td>${esc(formatMoney(prof.plannedRevenue))}</td>
              <td>${esc(formatMoney(prof.invoicedTotal))}</td>
              <td>${esc(formatMoney(prof.forecast.total))}</td>
              <td><strong>${esc(formatMoney(prof.actual.total))}</strong></td>
              <td><strong>${esc(formatMoney(prof.actualMargin))}</strong><div class="cell-sub">${prof.actualMarginRate} %</div></td>
              <td>${statusBadge(hasBad ? 'À surveiller' : 'Dans le budget')}</td>
            </tr>
          `;
        }),
        'Aucun chantier disponible.'
      )
    )}
    <div class="dashboard-grid">
      ${panel(
        'Structure réelle des coûts',
        'Calculée sur l’ensemble des dépenses affectées et heures saisies.',
        `<div class="cost-line"><span>Matériaux</span><strong>${pct(mat)} % (${esc(formatMoney(mat))})</strong><i style="width:${pct(mat)}%"></i></div>
         <div class="cost-line"><span>Main-d’œuvre (heures)</span><strong>${pct(lab)} % (${esc(formatMoney(lab))})</strong><i style="width:${pct(lab)}%"></i></div>
         <div class="cost-line"><span>Sous-traitance</span><strong>${pct(sub)} % (${esc(formatMoney(sub))})</strong><i style="width:${pct(sub)}%"></i></div>
         <div class="cost-line"><span>Autres coûts</span><strong>${pct(oth)} % (${esc(formatMoney(oth))})</strong><i style="width:${pct(oth)}%"></i></div>`
      )}
      ${panel(
        'Alertes actives',
        'Raisons détaillées sans modification automatique des données.',
        allAlerts.length
          ? allAlerts
              .slice(0, 6)
              .map(
                (a) => `<div class="alert-card alert-${esc(a.level)}"><strong>${icon('alert', 13)} ${esc(a.project.name)} — ${esc(a.title)}</strong><p>${esc(a.reason)}</p></div>`
              )
              .join('')
          : '<p class="muted-copy">Aucune anomalie budgétaire détectée.</p>'
      )}
    </div>
  `;

  container.querySelectorAll('[data-open-prj]').forEach((b) => {
    b.addEventListener('click', () => navigate('projectDetail', { id: b.dataset.openPrj, tab: 'budget' }));
  });
}
