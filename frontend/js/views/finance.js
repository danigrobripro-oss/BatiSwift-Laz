/**
 * Vue : Gestion financière simple (sans comptabilité réglementaire ni moteur fiscal)
 * CRUD complet sur les dépenses, filtres chantier/catégorie et graphique SVG par catégorie.
 */

import { esc, toNumber } from '../core/security.js';
import { formatMoney, formatDate } from '../core/i18n.js';
import { icon } from '../core/icons.js';
import {
  getState,
  computeDocumentTotal,
  computeInvoicePaymentSummary,
  saveExpense,
  deleteExpense,
  canAccess,
} from '../core/store.js';
import {
  pageShell,
  metricCard,
  panel,
  dataTable,
  statusBadge,
  openModal,
  closeModal,
  confirmDialog,
  showToast,
  projectName,
  accessDeniedState,
} from '../core/ui.js';

const CATEGORY_LABELS = {
  materials: 'Matériaux',
  labor: 'Main-d’œuvre',
  subcontract: 'Sous-traitance',
  overhead: 'Frais généraux',
  other: 'Autres',
};

export function renderFinance(container) {
  const state = getState();
  if (!canAccess(state, 'finance', 'view')) {
    container.innerHTML = accessDeniedState('Gestion financière');
    return;
  }

  let catFilter = 'all';
  let prjFilter = 'all';

  const draw = () => {
    const acceptedQuotesTotal = state.quotes
      .filter((q) => q.status === 'Accepté')
      .reduce((s, q) => s + computeDocumentTotal(q.lines), 0);
    const unpaidTotal = state.invoices
      .filter((i) => i.status !== 'Annulée')
      .reduce((s, i) => s + computeInvoicePaymentSummary(i.id).remaining, 0);
    const paymentsTotal = state.payments.reduce((s, p) => s + toNumber(p.amount), 0);

    const filteredExpenses = state.expenses.filter((e) => {
      if (catFilter !== 'all' && e.category !== catFilter) return false;
      if (prjFilter === 'company' && e.projectId) return false;
      if (prjFilter !== 'all' && prjFilter !== 'company' && e.projectId !== prjFilter) return false;
      return true;
    });
    const expensesTotal = filteredExpenses.reduce((s, e) => s + toNumber(e.amount), 0);

    // Agrégation par catégorie pour le graphique SVG
    const byCat = Object.entries(CATEGORY_LABELS).map(([key, label]) => ({
      key,
      label,
      total: state.expenses.filter((e) => e.category === key).reduce((s, e) => s + toNumber(e.amount), 0),
    }));
    const maxCat = Math.max(1, ...byCat.map((c) => c.total));

    const chartSvg = `
      <div class="svg-bar-chart" role="img" aria-label="Répartition des dépenses par catégorie">
        ${byCat
          .map(
            (c) => `
          <div class="bar-row">
            <span class="bar-label">${esc(c.label)}</span>
            <div class="bar-track"><div class="bar-fill" style="width:${Math.round((c.total / maxCat) * 100)}%"></div></div>
            <strong class="bar-val">${esc(formatMoney(c.total))}</strong>
          </div>`
          )
          .join('')}
      </div>
    `;

    container.innerHTML = `
      ${pageShell(
        'GESTION FINANCIÈRE',
        'Suivi financier simple',
        'Vue claire des encaissements, factures dues et dépenses — ne remplace pas votre comptabilité.',
        canAccess(state, 'finance', 'create')
          ? `<button type="button" class="button button-primary" id="newExpenseBtn">${icon('plus', 15)} Nouvelle dépense</button>`
          : ''
      )}
      <div class="metric-grid">
        ${metricCard('Devis acceptés', formatMoney(acceptedQuotesTotal), 'Volume validé', 'commercial', 'violet')}
        ${metricCard('Factures impayées', formatMoney(unpaidTotal), 'Reste à encaisser', 'alert')}
        ${metricCard('Paiements reçus', formatMoney(paymentsTotal), 'Encaissements saisis', 'check', 'violet')}
        ${metricCard('Dépenses filtrées', formatMoney(expensesTotal), `${filteredExpenses.length} écriture(s)`, 'finance')}
      </div>
      <div class="dashboard-grid">
        ${panel('Répartition par catégorie', 'Dépenses totales de l’entreprise', chartSvg)}
        ${panel(
          'Filtres rapides',
          'Isolez un chantier ou les frais généraux.',
          `<div class="laz-form-stack">
            <label class="laz-field"><span>Catégorie</span>
              <select id="finCatFilter">
                <option value="all">Toutes les catégories</option>
                ${Object.entries(CATEGORY_LABELS).map(([k, l]) => `<option value="${k}" ${catFilter === k ? 'selected' : ''}>${esc(l)}</option>`).join('')}
              </select>
            </label>
            <label class="laz-field"><span>Affectation</span>
              <select id="finPrjFilter">
                <option value="all">Tout</option>
                <option value="company" ${prjFilter === 'company' ? 'selected' : ''}>Frais généraux (hors chantier)</option>
                ${state.projects.map((p) => `<option value="${esc(p.id)}" ${prjFilter === p.id ? 'selected' : ''}>${esc(p.name)}</option>`).join('')}
              </select>
            </label>
          </div>`
        )}
      </div>
      ${panel(
        'Dépenses enregistrées',
        'Les dépenses issues d’un achat portent la mention « Achat lié » (pas de double comptage).',
        dataTable(
          ['Date', 'Libellé', 'Catégorie', 'Chantier', 'Source', 'Montant', ''],
          filteredExpenses.map(
            (e) => `<tr>
              <td>${esc(formatDate(e.date))}</td>
              <td><strong>${esc(e.label)}</strong></td>
              <td>${esc(CATEGORY_LABELS[e.category] || e.category)}</td>
              <td>${esc(projectName(state, e.projectId))}</td>
              <td>${e.sourcePurchaseId ? statusBadge('Achat lié') : statusBadge('Saisie directe')}</td>
              <td><strong>${esc(formatMoney(e.amount))}</strong></td>
              <td class="cell-actions">
                ${canAccess(state, 'finance', 'delete') ? `<button type="button" class="icon-button" data-del-exp="${esc(e.id)}">${icon('trash', 14)}</button>` : ''}
              </td>
            </tr>`
          ),
          'Aucune dépense pour ce filtre.'
        )
      )}
    `;

    container.querySelector('#finCatFilter')?.addEventListener('change', (e) => {
      catFilter = e.target.value;
      draw();
    });
    container.querySelector('#finPrjFilter')?.addEventListener('change', (e) => {
      prjFilter = e.target.value;
      draw();
    });
    container.querySelector('#newExpenseBtn')?.addEventListener('click', () => openExpenseModal(draw));
    container.querySelectorAll('[data-del-exp]').forEach((b) => {
      b.addEventListener('click', () => {
        confirmDialog({
          title: 'Supprimer cette dépense ?',
          message: 'Si elle provient d’un achat, l’achat redeviendra non converti.',
          confirmLabel: 'Supprimer',
          danger: true,
          onConfirm: async () => {
            await deleteExpense(b.dataset.delExp);
            showToast('Dépense supprimée.');
            draw();
          },
        });
      });
    });
  };

  draw();
}

export function openExpenseModal(onSaved) {
  const state = getState();
  openModal({
    eyebrow: 'NOUVELLE DÉPENSE',
    title: 'Enregistrer une dépense',
    bodyHtml: `
      <form id="expenseForm" class="laz-form-grid">
        <label class="laz-field laz-field-full"><span>Libellé *</span><input name="label" required></label>
        <label class="laz-field"><span>Catégorie</span>
          <select name="category">${Object.entries(CATEGORY_LABELS).map(([k, l]) => `<option value="${k}">${esc(l)}</option>`).join('')}</select>
        </label>
        <label class="laz-field"><span>Montant *</span><input name="amount" type="number" step="0.01" min="0.01" required></label>
        <label class="laz-field"><span>Chantier (optionnel)</span>
          <select name="projectId"><option value="">Frais généraux entreprise</option>${state.projects.map((p) => `<option value="${esc(p.id)}">${esc(p.name)}</option>`).join('')}</select>
        </label>
        <label class="laz-field"><span>Date</span><input name="date" type="date" value="${new Date().toISOString().slice(0, 10)}"></label>
        <label class="laz-field laz-field-full"><span>Note</span><textarea name="note" rows="2"></textarea></label>
        <div class="form-actions laz-field-full">
          <button type="button" class="button button-secondary" data-modal-close>Annuler</button>
          <button type="submit" class="button button-primary">Enregistrer</button>
        </div>
      </form>
    `,
    onMount: (modal) => {
      modal.querySelector('#expenseForm')?.addEventListener('submit', async (e) => {
        e.preventDefault();
        const d = Object.fromEntries(new FormData(e.currentTarget));
        d.projectId = d.projectId || null;
        await saveExpense(d);
        closeModal();
        showToast('Dépense enregistrée.');
        onSaved?.();
      });
    },
  });
}
