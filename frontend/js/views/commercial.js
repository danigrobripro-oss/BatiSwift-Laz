/**
 * Modules Gestion commerciale :
 * - Vue commerciale
 * - Devis + Éditeur en écran partagé avec aperçu temps réel & conversion chantier/facture
 * - Factures (acompte, intermédiaire, finale, standard)
 * - Paiements (imputation sur facture et solde restant dû)
 * - Acomptes & échéances
 *
 * Aucun moteur fiscal ni comptabilité réglementaire.
 */

import { esc, uid, toNumber, roundMoney } from '../core/security.js';
import { formatMoney, formatDate } from '../core/i18n.js';
import { icon } from '../core/icons.js';
import {
  getState,
  computeDocumentTotal,
  computeInvoicePaymentSummary,
  saveQuote,
  deleteQuote,
  convertQuoteToProject,
  convertQuoteToInvoice,
  saveInvoice,
  deleteInvoice,
  savePayment,
  deletePayment,
  saveMilestone,
  updateMilestoneStatus,
  deleteMilestone,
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
  bindTableFilter,
  contactName,
  projectName,
  accessDeniedState,
} from '../core/ui.js';

const INVOICE_TYPE_LABELS = {
  standard: 'Standard',
  deposit: 'Acompte',
  intermediate: 'Intermédiaire',
  final: 'Finale',
};

export function renderCommercial(container, { navigate }) {
  const state = getState();
  if (!canAccess(state, 'quotes', 'view') && !canAccess(state, 'invoices', 'view')) {
    container.innerHTML = accessDeniedState('Gestion commerciale');
    return;
  }

  const pendingQuotes = state.quotes.filter((q) => ['Brouillon', 'À envoyer', 'Envoyé'].includes(q.status));
  const acceptedQuotes = state.quotes.filter((q) => q.status === 'Accepté');
  const unpaidInvoices = state.invoices.filter((i) => !['Payée', 'Annulée'].includes(i.status));
  const unpaidTotal = unpaidInvoices.reduce((s, i) => s + computeInvoicePaymentSummary(i.id).remaining, 0);
  const receivedTotal = state.payments.reduce((s, p) => s + toNumber(p.amount), 0);

  container.innerHTML = `
    ${pageShell(
      'GESTION COMMERCIALE',
      'Vue commerciale',
      'Pilotez vos devis, factures, encaissements et échéances depuis un seul espace.',
      `<button type="button" class="button button-primary" data-open-quote-editor>${icon('plus', 15)} Nouveau devis</button>`
    )}
    <div class="metric-grid">
      ${metricCard('Devis à suivre', String(pendingQuotes.length).padStart(2, '0'), formatMoney(pendingQuotes.reduce((s, q) => s + computeDocumentTotal(q.lines), 0)), 'commercial', 'violet')}
      ${metricCard('Devis acceptés', String(acceptedQuotes.length).padStart(2, '0'), formatMoney(acceptedQuotes.reduce((s, q) => s + computeDocumentTotal(q.lines), 0)), 'check')}
      ${metricCard('Factures à encaisser', String(unpaidInvoices.length).padStart(2, '0'), formatMoney(unpaidTotal), 'finance')}
      ${metricCard('Paiements enregistrés', formatMoney(receivedTotal), `${state.payments.length} règlement(s)`, 'trendUp', 'violet')}
    </div>
    <div class="dashboard-grid">
      ${panel(
        'Derniers devis',
        'Suivi des propositions commerciales',
        dataTable(
          ['Référence', 'Client', 'Objet', 'Montant', 'Statut'],
          state.quotes.slice(0, 5).map(
            (q) => `<tr><td><strong>${esc(q.reference)}</strong></td><td>${esc(contactName(state, q.clientId))}</td><td>${esc(q.object)}</td><td>${esc(formatMoney(computeDocumentTotal(q.lines)))}</td><td>${statusBadge(q.status)}</td></tr>`
          )
        ),
        `<a class="inline-link" href="#quotes" data-page="quotes">Tous les devis ${icon('arrowRight', 13)}</a>`
      )}
      ${panel(
        'Factures récentes',
        'État des factures clients',
        dataTable(
          ['Référence', 'Client', 'Total', 'Reste dû', 'Statut'],
          state.invoices.slice(0, 5).map((i) => {
            const sum = computeInvoicePaymentSummary(i.id);
            return `<tr><td><strong>${esc(i.reference)}</strong></td><td>${esc(contactName(state, i.clientId))}</td><td>${esc(formatMoney(sum.total))}</td><td>${esc(formatMoney(sum.remaining))}</td><td>${statusBadge(i.status)}</td></tr>`;
          })
        ),
        `<a class="inline-link" href="#invoices" data-page="invoices">Toutes les factures ${icon('arrowRight', 13)}</a>`
      )}
    </div>
  `;

  container.querySelector('[data-open-quote-editor]')?.addEventListener('click', () => {
    navigate('quotes', { editor: 'new' });
  });
}

// ---------- DEVIS + ÉDITEUR SPLIT-VIEW ----------
export function renderQuotes(container, { navigate, params }) {
  const state = getState();
  if (!canAccess(state, 'quotes', 'view')) {
    container.innerHTML = accessDeniedState('Devis');
    return;
  }

  let editingQuoteId = params?.editor || null;

  const drawList = () => {
    const rows = state.quotes.map((q) => {
      const total = computeDocumentTotal(q.lines);
      return `
        <tr>
          <td><strong>${esc(q.reference)}</strong></td>
          <td>${esc(contactName(state, q.clientId))}</td>
          <td>${esc(q.object)}</td>
          <td><strong>${esc(formatMoney(total))}</strong></td>
          <td>${statusBadge(q.status)}</td>
          <td>${esc(formatDate(q.createdAt))}</td>
          <td class="cell-actions">
            <button type="button" class="icon-button" data-edit-quote="${esc(q.id)}" title="Ouvrir l’éditeur">${icon('edit', 14)}</button>
            ${
              q.status === 'Accepté' && !q.projectId
                ? `<button type="button" class="text-button" data-quote-to-project="${esc(q.id)}">→ Chantier</button>`
                : q.projectId
                  ? `<button type="button" class="text-button" data-open-project="${esc(q.projectId)}">Chantier</button>`
                  : ''
            }
            ${
              canAccess(state, 'invoices', 'create')
                ? `<button type="button" class="text-button" data-quote-to-invoice="${esc(q.id)}">Facturer</button>`
                : ''
            }
            ${canAccess(state, 'quotes', 'delete') ? `<button type="button" class="icon-button" data-del-quote="${esc(q.id)}" title="Supprimer">${icon('trash', 14)}</button>` : ''}
          </td>
        </tr>
      `;
    });

    container.innerHTML = `
      ${pageShell(
        'GESTION COMMERCIALE',
        'Devis',
        'Éditeur intégré avec aperçu en direct, conversion en chantier et facturation.',
        canAccess(state, 'quotes', 'create')
          ? `<button type="button" class="button button-primary" id="newQuoteBtn">${icon('plus', 15)} Nouveau devis</button>`
          : ''
      )}
      <div class="module-toolbar">
        <label class="module-search">${icon('search', 15)}<input data-filter-input placeholder="Rechercher un devis, un client, un objet…"></label>
      </div>
      ${panel(
        'Tous les devis',
        'Montants calculés à partir des lignes (hors moteur fiscal réglementaire).',
        dataTable(['Référence', 'Client', 'Objet', 'Montant HT', 'Statut', 'Créé le', 'Actions'], rows, 'Aucun devis enregistré.')
      )}
    `;

    bindTableFilter(container);
    container.querySelector('#newQuoteBtn')?.addEventListener('click', () => {
      editingQuoteId = 'new';
      drawEditor();
    });
    container.querySelectorAll('[data-edit-quote]').forEach((b) => {
      b.addEventListener('click', () => {
        editingQuoteId = b.dataset.editQuote;
        drawEditor();
      });
    });
    container.querySelectorAll('[data-quote-to-project]').forEach((b) => {
      b.addEventListener('click', async () => {
        const prj = await convertQuoteToProject(b.dataset.quoteToProject);
        if (prj) {
          showToast(`Chantier « ${prj.name} » créé.`);
          navigate('projectDetail', { id: prj.id });
        }
      });
    });
    container.querySelectorAll('[data-open-project]').forEach((b) => {
      b.addEventListener('click', () => navigate('projectDetail', { id: b.dataset.openProject }));
    });
    container.querySelectorAll('[data-quote-to-invoice]').forEach((b) => {
      b.addEventListener('click', async () => {
        const inv = await convertQuoteToInvoice(b.dataset.quoteToInvoice, 'final');
        if (inv) {
          showToast(`Facture ${inv.reference} générée.`);
          navigate('invoices');
        }
      });
    });
    container.querySelectorAll('[data-del-quote]').forEach((b) => {
      b.addEventListener('click', () => {
        confirmDialog({
          title: 'Supprimer ce devis ?',
          message: 'Cette action retirera définitivement le devis de votre espace.',
          confirmLabel: 'Supprimer',
          danger: true,
          onConfirm: async () => {
            await deleteQuote(b.dataset.delQuote);
            showToast('Devis supprimé.');
            drawList();
          },
        });
      });
    });
  };

  const drawEditor = () => {
    const existing = editingQuoteId && editingQuoteId !== 'new' ? state.quotes.find((q) => q.id === editingQuoteId) : null;
    const draft = existing
      ? structuredClone(existing)
      : {
          reference: `DEV-${new Date().getFullYear()}-${String(state.quotes.length + 25).padStart(3, '0')}`,
          clientId: state.contacts.find((c) => c.type === 'client' || c.type === 'both')?.id || '',
          projectId: '',
          object: '',
          status: 'Brouillon',
          validUntil: new Date(Date.now() + 30 * 86400000).toISOString().slice(0, 10),
          notes: state.company.docTemplate?.footerNote || '',
          lines: [{ id: uid('ql'), type: 'service', description: 'Prestation principale', qty: 1, unit: 'forfait', unitPrice: 0 }],
        };

    const clients = state.contacts.filter((c) => c.type === 'client' || c.type === 'both');
    const accent = state.company.docTemplate?.accentColor || '#2C1B38';

    const renderPreviewHtml = () => {
      const client = state.contacts.find((c) => c.id === draft.clientId);
      const total = computeDocumentTotal(draft.lines);
      return `
        <div class="doc-preview-sheet" style="--doc-accent:${esc(accent)}">
          <div class="doc-preview-head">
            <div>
              <div class="doc-preview-brand"><img class="doc-preview-logo" src="/assets/batiswift-logo.svg" alt="" width="30" height="30"><strong>${esc(state.company.name)}</strong></div>
              <small>${esc(state.company.address || '')}</small>
              <small>${esc(state.company.email || '')} ${state.company.phone ? '· ' + esc(state.company.phone) : ''}</small>
            </div>
            <div class="doc-preview-meta">
              <span class="doc-preview-tag">DEVIS</span>
              <strong>${esc(draft.reference)}</strong>
              <small>Date : ${esc(formatDate(draft.createdAt || new Date()))}</small>
              ${draft.validUntil ? `<small>Valable jusqu’au : ${esc(formatDate(draft.validUntil))}</small>` : ''}
            </div>
          </div>
          <div class="doc-preview-client">
            <small>CLIENT</small>
            <strong>${esc(client?.name || 'À sélectionner')}</strong>
            <span>${esc(client?.address || '')}</span>
          </div>
          <div class="doc-preview-object"><strong>Objet :</strong> ${esc(draft.object || 'Sans objet')}</div>
          <table class="doc-preview-table">
            <thead><tr><th>Description</th><th>Qté</th><th>Unité</th><th>P.U.</th><th>Total</th></tr></thead>
            <tbody>
              ${draft.lines
                .map(
                  (l) => `<tr><td>${esc(l.description || '—')}</td><td>${esc(l.qty)}</td><td>${esc(l.unit)}</td><td>${esc(formatMoney(l.unitPrice))}</td><td><strong>${esc(formatMoney(roundMoney(toNumber(l.qty) * toNumber(l.unitPrice))))}</strong></td></tr>`
                )
                .join('')}
            </tbody>
          </table>
          <div class="doc-preview-total">
            <span>Total (hors moteur fiscal)</span>
            <strong>${esc(formatMoney(total))}</strong>
          </div>
          ${draft.notes ? `<div class="doc-preview-notes">${esc(draft.notes)}</div>` : ''}
          <div class="doc-preview-disclaimer">Modèle BâtiSwift Laz — mentions fiscales à adapter selon votre pays / comptable.</div>
        </div>
      `;
    };

    const renderLinesInputs = () =>
      draft.lines
        .map(
          (l, idx) => `
        <div class="quote-line-row" data-line-idx="${idx}">
          <input class="ql-desc" placeholder="Description prestation ou matériau" value="${esc(l.description)}" data-field="description">
          <select data-field="type">
            <option value="service" ${l.type === 'service' ? 'selected' : ''}>Prestation</option>
            <option value="material" ${l.type === 'material' ? 'selected' : ''}>Matériau</option>
          </select>
          <input type="number" step="0.01" min="0" value="${esc(l.qty)}" data-field="qty" aria-label="Quantité">
          <input value="${esc(l.unit)}" data-field="unit" placeholder="u" aria-label="Unité">
          <input type="number" step="0.01" min="0" value="${esc(l.unitPrice)}" data-field="unitPrice" aria-label="Prix unitaire">
          <button type="button" class="icon-button" data-remove-line="${idx}" title="Retirer la ligne">${icon('trash', 14)}</button>
        </div>`
        )
        .join('');

    container.innerHTML = `
      ${pageShell(
        'ÉDITEUR DE DEVIS',
        existing ? `Modifier ${draft.reference}` : 'Nouveau devis',
        'Aperçu en direct à droite (sur mobile : en dessous du formulaire).',
        `<button type="button" class="button button-secondary" id="backQuotesBtn">${icon('arrowLeft', 14)} Retour aux devis</button>
         <button type="button" class="button button-secondary" id="printQuoteBtn">${icon('printer', 14)} Imprimer / PDF</button>`
      )}
      <div class="quote-editor-grid">
        <section class="panel">
          <form id="quoteEditorForm" class="laz-form-stack">
            <div class="laz-form-grid">
              <label class="laz-field"><span>Référence</span><input name="reference" value="${esc(draft.reference)}" required></label>
              <label class="laz-field"><span>Statut</span>
                <select name="status">
                  ${['Brouillon', 'À envoyer', 'Envoyé', 'Accepté', 'Refusé', 'Expiré']
                    .map((st) => `<option ${draft.status === st ? 'selected' : ''}>${st}</option>`)
                    .join('')}
                </select>
              </label>
              <label class="laz-field"><span>Client</span>
                <select name="clientId">
                  <option value="">— Sélectionner —</option>
                  ${clients.map((c) => `<option value="${esc(c.id)}" ${draft.clientId === c.id ? 'selected' : ''}>${esc(c.name)}</option>`).join('')}
                </select>
              </label>
              <label class="laz-field"><span>Date de validité</span><input name="validUntil" type="date" value="${esc(draft.validUntil || '')}"></label>
              <label class="laz-field laz-field-full"><span>Objet du devis *</span><input name="object" required value="${esc(draft.object)}" placeholder="Ex. Rénovation installation électrique"></label>
            </div>

            <div class="quote-lines-head">
              <h3>Lignes du devis</h3>
              <button type="button" class="button button-secondary" id="addQuoteLineBtn">${icon('plus', 14)} Ajouter une ligne</button>
            </div>
            <div class="quote-lines-list" id="quoteLinesList">${renderLinesInputs()}</div>

            <label class="laz-field"><span>Conditions & notes</span><textarea name="notes" rows="3">${esc(draft.notes || '')}</textarea></label>

            <div class="form-actions">
              ${existing && draft.status === 'Accepté' && !existing.projectId ? `<button type="button" class="button button-secondary" id="convertToProjectBtn">Transformer en chantier</button>` : ''}
              <button type="submit" class="button button-primary">${icon('check', 14)} Enregistrer le devis</button>
            </div>
          </form>
        </section>

        <section class="doc-preview-wrap" id="quotePreviewWrap">${renderPreviewHtml()}</section>
      </div>
    `;

    const refreshPreview = () => {
      const wrap = container.querySelector('#quotePreviewWrap');
      if (wrap) wrap.innerHTML = renderPreviewHtml();
    };

    const form = container.querySelector('#quoteEditorForm');
    form.addEventListener('input', (e) => {
      const row = e.target.closest('[data-line-idx]');
      if (row) {
        const idx = Number(row.dataset.lineIdx);
        const field = e.target.dataset.field;
        if (field) {
          draft.lines[idx][field] = ['qty', 'unitPrice'].includes(field) ? toNumber(e.target.value, 0) : e.target.value;
        }
      } else if (e.target.name) {
        draft[e.target.name] = e.target.value;
      }
      refreshPreview();
    });

    const bindLineRemove = () => {
      container.querySelectorAll('[data-remove-line]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const idx = Number(btn.dataset.removeLine);
          if (draft.lines.length <= 1) {
            showToast('Un devis doit contenir au moins une ligne.');
            return;
          }
          draft.lines.splice(idx, 1);
          container.querySelector('#quoteLinesList').innerHTML = renderLinesInputs();
          bindLineRemove();
          refreshPreview();
        });
      });
    };
    bindLineRemove();

    container.querySelector('#addQuoteLineBtn')?.addEventListener('click', () => {
      draft.lines.push({ id: uid('ql'), type: 'service', description: '', qty: 1, unit: 'u', unitPrice: 0 });
      container.querySelector('#quoteLinesList').innerHTML = renderLinesInputs();
      bindLineRemove();
      refreshPreview();
    });

    container.querySelector('#backQuotesBtn')?.addEventListener('click', () => {
      editingQuoteId = null;
      drawList();
    });
    container.querySelector('#printQuoteBtn')?.addEventListener('click', () => window.print());
    container.querySelector('#convertToProjectBtn')?.addEventListener('click', async () => {
      await saveQuote(draft);
      const prj = await convertQuoteToProject(draft.id);
      if (prj) {
        showToast(`Chantier « ${prj.name} » créé.`);
        navigate('projectDetail', { id: prj.id });
      }
    });

    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      await saveQuote(draft);
      showToast('Devis enregistré.');
      editingQuoteId = null;
      drawList();
    });
  };

  if (editingQuoteId) drawEditor();
  else drawList();
}

// ---------- FACTURES ----------
export function renderInvoices(container, { navigate }) {
  const state = getState();
  if (!canAccess(state, 'invoices', 'view')) {
    container.innerHTML = accessDeniedState('Factures');
    return;
  }

  const draw = () => {
    const rows = state.invoices.map((inv) => {
      const sum = computeInvoicePaymentSummary(inv.id);
      return `
        <tr>
          <td><strong>${esc(inv.reference)}</strong><div class="cell-sub">${esc(INVOICE_TYPE_LABELS[inv.type] || inv.type)}</div></td>
          <td>${esc(contactName(state, inv.clientId))}</td>
          <td>${esc(projectName(state, inv.projectId))}</td>
          <td><strong>${esc(formatMoney(sum.total))}</strong></td>
          <td>${esc(formatMoney(sum.paid))}</td>
          <td>${esc(formatMoney(sum.remaining))}</td>
          <td>${statusBadge(inv.status)}</td>
          <td>${esc(formatDate(inv.dueDate))}</td>
          <td class="cell-actions">
            ${
              sum.remaining > 0 && canAccess(state, 'payments', 'create')
                ? `<button type="button" class="text-button" data-pay-invoice="${esc(inv.id)}">Encaisser</button>`
                : ''
            }
            ${canAccess(state, 'invoices', 'delete') ? `<button type="button" class="icon-button" data-del-inv="${esc(inv.id)}" title="Supprimer">${icon('trash', 14)}</button>` : ''}
          </td>
        </tr>
      `;
    });

    container.innerHTML = `
      ${pageShell(
        'GESTION COMMERCIALE',
        'Factures',
        'Factures standard, d’acompte, intermédiaires et finales avec solde restant dû.',
        canAccess(state, 'invoices', 'create')
          ? `<button type="button" class="button button-primary" id="newInvoiceBtn">${icon('plus', 15)} Nouvelle facture</button>`
          : ''
      )}
      <div class="module-toolbar">
        <label class="module-search">${icon('search', 15)}<input data-filter-input placeholder="Rechercher une facture, un client…"></label>
      </div>
      ${panel(
        'Toutes les factures',
        'Le statut se met à jour automatiquement à l’enregistrement d’un paiement.',
        dataTable(['Référence', 'Client', 'Chantier', 'Total', 'Encaissé', 'Reste dû', 'Statut', 'Échéance', ''], rows, 'Aucune facture.')
      )}
    `;

    bindTableFilter(container);
    container.querySelector('#newInvoiceBtn')?.addEventListener('click', () => openInvoiceModal(null, draw));
    container.querySelectorAll('[data-pay-invoice]').forEach((b) => {
      b.addEventListener('click', () => openPaymentModal(b.dataset.payInvoice, draw));
    });
    container.querySelectorAll('[data-del-inv]').forEach((b) => {
      b.addEventListener('click', () => {
        confirmDialog({
          title: 'Supprimer cette facture ?',
          message: 'Les paiements associés seront également retirés.',
          confirmLabel: 'Supprimer',
          danger: true,
          onConfirm: async () => {
            await deleteInvoice(b.dataset.delInv);
            showToast('Facture supprimée.');
            draw();
          },
        });
      });
    });
  };

  draw();
}

export function openInvoiceModal(presetProjectId = null, onSaved) {
  const state = getState();
  const clients = state.contacts.filter((c) => c.type === 'client' || c.type === 'both');
  openModal({
    eyebrow: 'NOUVELLE FACTURE',
    title: 'Créer une facture',
    bodyHtml: `
      <form id="invoiceForm" class="laz-form-grid">
        <label class="laz-field"><span>Client *</span>
          <select name="clientId" required>
            <option value="">— Sélectionner —</option>
            ${clients.map((c) => `<option value="${esc(c.id)}">${esc(c.name)}</option>`).join('')}
          </select>
        </label>
        <label class="laz-field"><span>Chantier</span>
          <select name="projectId">
            <option value="">— Aucun —</option>
            ${state.projects.map((p) => `<option value="${esc(p.id)}" ${p.id === presetProjectId ? 'selected' : ''}>${esc(p.name)}</option>`).join('')}
          </select>
        </label>
        <label class="laz-field"><span>Type</span>
          <select name="type">
            <option value="standard">Facture standard</option>
            <option value="deposit">Facture d’acompte</option>
            <option value="intermediate">Facture intermédiaire</option>
            <option value="final">Facture finale</option>
          </select>
        </label>
        <label class="laz-field"><span>Échéance</span><input type="date" name="dueDate" value="${esc(new Date(Date.now() + 30 * 86400000).toISOString().slice(0, 10))}"></label>
        <label class="laz-field laz-field-full"><span>Objet / désignation *</span><input name="object" required></label>
        <label class="laz-field"><span>Montant *</span><input name="amount" type="number" step="0.01" min="0" required></label>
        <label class="laz-field"><span>Statut initial</span>
          <select name="status">
            <option>Brouillon</option>
            <option>Envoyée</option>
          </select>
        </label>
        <div class="form-actions laz-field-full">
          <button type="button" class="button button-secondary" data-modal-close>Annuler</button>
          <button type="submit" class="button button-primary">Créer la facture</button>
        </div>
      </form>
    `,
    onMount: (modal) => {
      modal.querySelector('#invoiceForm')?.addEventListener('submit', async (e) => {
        e.preventDefault();
        const d = Object.fromEntries(new FormData(e.currentTarget));
        await saveInvoice({
          clientId: d.clientId || null,
          projectId: d.projectId || null,
          type: d.type,
          object: d.object,
          status: d.status,
          dueDate: d.dueDate,
          lines: [{ description: d.object, qty: 1, unit: 'forfait', unitPrice: toNumber(d.amount, 0) }],
        });
        closeModal();
        showToast('Facture créée.');
        onSaved?.();
      });
    },
  });
}

// ---------- PAIEMENTS ----------
export function renderPayments(container) {
  const state = getState();
  if (!canAccess(state, 'payments', 'view')) {
    container.innerHTML = accessDeniedState('Paiements');
    return;
  }

  const draw = () => {
    const collected = state.payments.reduce((s, p) => s + toNumber(p.amount), 0);
    const remaining = state.invoices
      .filter((i) => i.status !== 'Annulée')
      .reduce((s, i) => s + computeInvoicePaymentSummary(i.id).remaining, 0);
    const lateCount = state.invoices.filter((i) => i.status === 'En retard').length;

    const rows = state.payments.map((p) => {
      const inv = state.invoices.find((i) => i.id === p.invoiceId);
      return `
        <tr>
          <td>${esc(formatDate(p.date))}</td>
          <td><strong>${esc(inv?.reference || '—')}</strong></td>
          <td>${esc(inv ? contactName(state, inv.clientId) : '—')}</td>
          <td>${esc(p.method)}</td>
          <td>${esc(p.reference || '—')}</td>
          <td><strong>${esc(formatMoney(p.amount))}</strong></td>
          <td class="cell-actions">
            ${canAccess(state, 'payments', 'delete') ? `<button type="button" class="icon-button" data-del-pay="${esc(p.id)}">${icon('trash', 14)}</button>` : ''}
          </td>
        </tr>
      `;
    });

    container.innerHTML = `
      ${pageShell(
        'GESTION COMMERCIALE',
        'Paiements',
        'Saisie manuelle des règlements reçus — aucun paiement bancaire simulé.',
        canAccess(state, 'payments', 'create')
          ? `<button type="button" class="button button-primary" id="newPaymentBtn">${icon('plus', 15)} Enregistrer un paiement</button>`
          : ''
      )}
      <div class="metric-grid">
        ${metricCard('Total encaissé', formatMoney(collected), `${state.payments.length} paiement(s)`, 'check', 'violet')}
        ${metricCard('Reste à recevoir', formatMoney(remaining), 'Sur factures actives', 'finance')}
        ${metricCard('Factures en retard', String(lateCount).padStart(2, '0'), 'À relancer', 'alert')}
      </div>
      ${panel(
        'Historique des paiements',
        'Chaque paiement met à jour le solde de sa facture.',
        dataTable(['Date', 'Facture', 'Client', 'Mode', 'Référence', 'Montant', ''], rows, 'Aucun paiement enregistré.')
      )}
    `;

    container.querySelector('#newPaymentBtn')?.addEventListener('click', () => openPaymentModal(null, draw));
    container.querySelectorAll('[data-del-pay]').forEach((b) => {
      b.addEventListener('click', () => {
        confirmDialog({
          title: 'Supprimer ce paiement ?',
          message: 'Le solde de la facture associée sera recalculé.',
          confirmLabel: 'Supprimer',
          danger: true,
          onConfirm: async () => {
            await deletePayment(b.dataset.delPay);
            showToast('Paiement retiré.');
            draw();
          },
        });
      });
    });
  };

  draw();
}

function openPaymentModal(presetInvoiceId = null, onSaved) {
  const state = getState();
  const unpaid = state.invoices.filter((i) => i.status !== 'Annulée');
  const presetSum = presetInvoiceId ? computeInvoicePaymentSummary(presetInvoiceId) : null;

  openModal({
    eyebrow: 'ENCAISSEMENT',
    title: 'Enregistrer un paiement',
    bodyHtml: `
      <form id="paymentForm" class="laz-form-grid">
        <label class="laz-field laz-field-full"><span>Facture associée *</span>
          <select name="invoiceId" required>
            ${unpaid
              .map((i) => {
                const s = computeInvoicePaymentSummary(i.id);
                return `<option value="${esc(i.id)}" ${i.id === presetInvoiceId ? 'selected' : ''}>${esc(i.reference)} — ${esc(contactName(state, i.clientId))} (reste ${esc(formatMoney(s.remaining))})</option>`;
              })
              .join('')}
          </select>
        </label>
        <label class="laz-field"><span>Montant *</span><input name="amount" type="number" step="0.01" min="0.01" required value="${presetSum ? esc(presetSum.remaining) : ''}"></label>
        <label class="laz-field"><span>Date *</span><input name="date" type="date" required value="${new Date().toISOString().slice(0, 10)}"></label>
        <label class="laz-field"><span>Mode de paiement</span>
          <select name="method"><option>Virement</option><option>Carte</option><option>Chèque</option><option>Espèces</option><option>Autre</option></select>
        </label>
        <label class="laz-field"><span>Référence</span><input name="reference" placeholder="N° virement / chèque"></label>
        <label class="laz-field laz-field-full"><span>Commentaire</span><textarea name="note" rows="2"></textarea></label>
        <div class="form-actions laz-field-full">
          <button type="button" class="button button-secondary" data-modal-close>Annuler</button>
          <button type="submit" class="button button-primary">Enregistrer</button>
        </div>
      </form>
    `,
    onMount: (modal) => {
      modal.querySelector('#paymentForm')?.addEventListener('submit', async (e) => {
        e.preventDefault();
        const d = Object.fromEntries(new FormData(e.currentTarget));
        await savePayment(d);
        closeModal();
        showToast('Paiement enregistré et solde facture mis à jour.');
        onSaved?.();
      });
    },
  });
}

// ---------- ACOMPTES & ÉCHÉANCES ----------
export function renderMilestones(container) {
  const state = getState();
  if (!canAccess(state, 'invoices', 'view')) {
    container.innerHTML = accessDeniedState('Acomptes & échéances');
    return;
  }

  const draw = () => {
    const upcomingTotal = state.milestones.filter((m) => m.status === 'À venir').reduce((s, m) => s + toNumber(m.amount), 0);
    const lateTotal = state.milestones.filter((m) => m.status === 'En retard').reduce((s, m) => s + toNumber(m.amount), 0);
    const paidTotal = state.milestones.filter((m) => m.status === 'Réglée').reduce((s, m) => s + toNumber(m.amount), 0);

    const rows = state.milestones.map(
      (m) => `
      <tr>
        <td><strong>${esc(m.label)}</strong><div class="cell-sub">${esc(m.type)}</div></td>
        <td>${esc(contactName(state, m.clientId))}</td>
        <td>${esc(projectName(state, m.projectId))}</td>
        <td>${esc(formatDate(m.dueDate))}</td>
        <td><strong>${esc(formatMoney(m.amount))}</strong></td>
        <td>${statusBadge(m.status)}</td>
        <td class="cell-actions">
          ${m.status !== 'Réglée' ? `<button type="button" class="text-button" data-mark-ms-paid="${esc(m.id)}">Marquer réglée</button>` : ''}
          <button type="button" class="icon-button" data-del-ms="${esc(m.id)}">${icon('trash', 14)}</button>
        </td>
      </tr>`
    );

    container.innerHTML = `
      ${pageShell(
        'GESTION COMMERCIALE',
        'Acomptes & échéances',
        'Planifiez les appels de fonds et suivez les sommes à venir.',
        `<button type="button" class="button button-primary" id="newMilestoneBtn">${icon('plus', 15)} Ajouter une échéance</button>`
      )}
      <div class="metric-grid">
        ${metricCard('Échéances à venir', formatMoney(upcomingTotal), 'Planifiées', 'clock', 'violet')}
        ${metricCard('En retard', formatMoney(lateTotal), 'À vérifier', 'alert')}
        ${metricCard('Réglées', formatMoney(paidTotal), 'Clôturées', 'check')}
      </div>
      ${panel('Échéancier', 'Suivi des acomptes et situations intermédiaires.', dataTable(['Libellé', 'Client', 'Chantier', 'Échéance', 'Montant', 'Statut', ''], rows, 'Aucune échéance.'))}
    `;

    container.querySelector('#newMilestoneBtn')?.addEventListener('click', () => {
      openModal({
        eyebrow: 'NOUVELLE ÉCHÉANCE',
        title: 'Ajouter une échéance',
        bodyHtml: `
          <form id="milestoneForm" class="laz-form-grid">
            <label class="laz-field laz-field-full"><span>Libellé *</span><input name="label" required placeholder="Ex. Acompte 30 % démarrage"></label>
            <label class="laz-field"><span>Client</span>
              <select name="clientId"><option value="">—</option>${state.contacts.map((c) => `<option value="${esc(c.id)}">${esc(c.name)}</option>`).join('')}</select>
            </label>
            <label class="laz-field"><span>Chantier</span>
              <select name="projectId"><option value="">—</option>${state.projects.map((p) => `<option value="${esc(p.id)}">${esc(p.name)}</option>`).join('')}</select>
            </label>
            <label class="laz-field"><span>Type</span><select name="type"><option>Acompte</option><option>Intermédiaire</option><option>Solde</option></select></label>
            <label class="laz-field"><span>Montant *</span><input name="amount" type="number" step="0.01" min="0" required></label>
            <label class="laz-field"><span>Date prévue *</span><input name="dueDate" type="date" required></label>
            <div class="form-actions laz-field-full">
              <button type="button" class="button button-secondary" data-modal-close>Annuler</button>
              <button type="submit" class="button button-primary">Ajouter</button>
            </div>
          </form>
        `,
        onMount: (modal) => {
          modal.querySelector('#milestoneForm')?.addEventListener('submit', async (e) => {
            e.preventDefault();
            await saveMilestone(Object.fromEntries(new FormData(e.currentTarget)));
            closeModal();
            showToast('Échéance enregistrée.');
            draw();
          });
        },
      });
    });

    container.querySelectorAll('[data-mark-ms-paid]').forEach((b) => {
      b.addEventListener('click', async () => {
        await updateMilestoneStatus(b.dataset.markMsPaid, 'Réglée');
        showToast('Échéance marquée comme réglée.');
        draw();
      });
    });
    container.querySelectorAll('[data-del-ms]').forEach((b) => {
      b.addEventListener('click', async () => {
        await deleteMilestone(b.dataset.delMs);
        showToast('Échéance supprimée.');
        draw();
      });
    });
  };

  draw();
}
