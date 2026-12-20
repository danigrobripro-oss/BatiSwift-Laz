/**
 * Vue : Achats & approvisionnements (distinct des dépenses, conversion idempotente anti-double comptage)
 */

import { esc } from '../core/security.js';
import { formatMoney, formatDate } from '../core/i18n.js';
import { icon } from '../core/icons.js';
import {
  getState,
  savePurchase,
  recordPurchaseAsExpense,
  deletePurchase,
  canAccess,
} from '../core/store.js';
import {
  pageShell,
  panel,
  dataTable,
  statusBadge,
  openModal,
  closeModal,
  confirmDialog,
  showToast,
  bindTableFilter,
  contactName,
  projectName,
  accessDeniedState,
} from '../core/ui.js';

export function renderPurchases(container) {
  const state = getState();
  if (!canAccess(state, 'purchases', 'view')) {
    container.innerHTML = accessDeniedState('Achats & approvisionnements');
    return;
  }

  const draw = () => {
    const rows = state.purchases.map(
      (p) => `
      <tr>
        <td><strong>${esc(p.reference)}</strong></td>
        <td>${esc(contactName(state, p.supplierId))}</td>
        <td>${esc(p.description)}</td>
        <td>${esc(projectName(state, p.projectId))}</td>
        <td>${esc(formatDate(p.date))}</td>
        <td><strong>${esc(formatMoney(p.amount))}</strong></td>
        <td>${statusBadge(p.status)}</td>
        <td class="cell-actions">
          ${
            p.expenseId
              ? statusBadge('Dépense créée')
              : `<button type="button" class="text-button" data-to-expense="${esc(p.id)}">→ Dépense</button>`
          }
          <button type="button" class="icon-button" data-del-pur="${esc(p.id)}">${icon('trash', 14)}</button>
        </td>
      </tr>`
    );

    container.innerHTML = `
      ${pageShell(
        'APPROVISIONNEMENTS',
        'Achats & approvisionnements',
        'Distinction claire entre commande d’achat et dépense comptabilisée (sans double comptage).',
        canAccess(state, 'purchases', 'create')
          ? `<button type="button" class="button button-primary" id="newPurchaseBtn">${icon('plus', 15)} Nouvel achat</button>`
          : ''
      )}
      <div class="module-toolbar">
        <label class="module-search">${icon('search', 15)}<input data-filter-input placeholder="Rechercher un achat, fournisseur, chantier…"></label>
      </div>
      ${panel(
        'Suivi des commandes',
        'Utilisez « → Dépense » à réception pour alimenter les coûts chantier une seule fois.',
        dataTable(['Référence', 'Fournisseur', 'Nature', 'Chantier', 'Date', 'Montant', 'Statut', 'Finance'], rows, 'Aucun achat enregistré.')
      )}
    `;

    bindTableFilter(container);
    container.querySelector('#newPurchaseBtn')?.addEventListener('click', () => openPurchaseModal(draw));
    container.querySelectorAll('[data-to-expense]').forEach((b) => {
      b.addEventListener('click', async () => {
        const res = await recordPurchaseAsExpense(b.dataset.toExpense);
        showToast(res.created ? 'Achat converti en dépense unique.' : 'Déjà lié à une dépense (aucun doublon créé).');
        draw();
      });
    });
    container.querySelectorAll('[data-del-pur]').forEach((b) => {
      b.addEventListener('click', () => {
        confirmDialog({
          title: 'Supprimer cet achat ?',
          message: 'Cette commande sera retirée du suivi.',
          confirmLabel: 'Supprimer',
          danger: true,
          onConfirm: async () => {
            await deletePurchase(b.dataset.delPur);
            showToast('Achat supprimé.');
            draw();
          },
        });
      });
    });
  };

  draw();
}

export function openPurchaseModal(onSaved) {
  const state = getState();
  const suppliers = state.contacts.filter((c) => c.type === 'supplier' || c.type === 'both');
  openModal({
    eyebrow: 'NOUVEL ACHAT',
    title: 'Enregistrer un achat',
    bodyHtml: `
      <form id="purchaseForm" class="laz-form-grid">
        <label class="laz-field"><span>Fournisseur</span>
          <select name="supplierId"><option value="">— Sélectionner —</option>${suppliers.map((s) => `<option value="${esc(s.id)}">${esc(s.name)}</option>`).join('')}</select>
        </label>
        <label class="laz-field"><span>Chantier</span>
          <select name="projectId"><option value="">Hors chantier</option>${state.projects.map((p) => `<option value="${esc(p.id)}">${esc(p.name)}</option>`).join('')}</select>
        </label>
        <label class="laz-field laz-field-full"><span>Matériaux / prestation *</span><input name="description" required></label>
        <label class="laz-field"><span>Montant *</span><input name="amount" type="number" step="0.01" min="0" required></label>
        <label class="laz-field"><span>Statut</span>
          <select name="status"><option>À commander</option><option>Commandé</option><option>Reçu</option><option>Annulé</option></select>
        </label>
        <label class="laz-field"><span>Date</span><input name="date" type="date" value="${new Date().toISOString().slice(0, 10)}"></label>
        <div class="form-actions laz-field-full">
          <button type="button" class="button button-secondary" data-modal-close>Annuler</button>
          <button type="submit" class="button button-primary">Enregistrer</button>
        </div>
      </form>
    `,
    onMount: (modal) => {
      modal.querySelector('#purchaseForm')?.addEventListener('submit', async (e) => {
        e.preventDefault();
        const d = Object.fromEntries(new FormData(e.currentTarget));
        d.supplierId = d.supplierId || null;
        d.projectId = d.projectId || null;
        await savePurchase(d);
        closeModal();
        showToast('Achat enregistré.');
        onSaved?.();
      });
    },
  });
}
