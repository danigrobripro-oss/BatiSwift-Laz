/**
 * BâtiSwift Laz — Composants UI partagés (modales, toasts, états vides/erreur, tableaux)
 */

import { esc } from './security.js';
import { icon } from './icons.js';

let toastTimer = null;

export function showToast(message, type = 'default') {
  const toast = document.getElementById('toast');
  if (!toast) return;
  toast.textContent = message;
  toast.className = `toast show ${type !== 'default' ? `toast-${type}` : ''}`;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.classList.remove('show'), 3000);
}

export function statusBadge(label) {
  const text = String(label || '—');
  const cls = /Payée|Accepté|Reçu|Terminé|Terminée|En cours|Actif|active/i.test(text)
    ? 'good'
    : /retard|Refusé|Annulé|Annulée|Expiré/i.test(text)
      ? 'bad'
      : 'pending';
  return `<span class="laz-status ${cls}">${esc(text)}</span>`;
}

export function pageShell(eyebrow, title, subtitle, actionsHtml = '') {
  return `
    <div class="page-heading">
      <div>
        <div class="eyebrow">${esc(eyebrow)}</div>
        <h1>${esc(title)}</h1>
        ${subtitle ? `<p class="page-subtitle">${esc(subtitle)}</p>` : ''}
      </div>
      ${actionsHtml ? `<div class="page-heading-actions">${actionsHtml}</div>` : ''}
    </div>
  `;
}

export function metricCard(label, value, sub, iconName = 'dashboard', tone = 'grey') {
  return `
    <article class="metric-card">
      <div class="metric-top">
        <span>${esc(label)}</span>
        <span class="metric-icon ${tone === 'violet' ? 'violet' : ''}">${icon(iconName, 14)}</span>
      </div>
      <strong class="metric-value">${esc(value)}</strong>
      <div class="metric-foot"><span>${esc(sub)}</span></div>
    </article>
  `;
}

export function panel(title, subtitle, bodyHtml, extraHtml = '') {
  return `
    <section class="panel laz-module-panel">
      <div class="panel-heading">
        <div>
          <h2>${esc(title)}</h2>
          ${subtitle ? `<p>${esc(subtitle)}</p>` : ''}
        </div>
        ${extraHtml}
      </div>
      ${bodyHtml}
    </section>
  `;
}

export function dataTable(headers, rowsHtml, emptyMessage = 'Aucun élément pour le moment.') {
  const head = headers.map((h) => `<th>${esc(h)}</th>`).join('');
  const body =
    rowsHtml.length > 0
      ? rowsHtml.join('')
      : `<tr><td colspan="${headers.length}" class="empty-cell">${esc(emptyMessage)}</td></tr>`;
  return `
    <div class="table-wrap">
      <table class="laz-table">
        <thead><tr>${head}</tr></thead>
        <tbody>${body}</tbody>
      </table>
    </div>
  `;
}

export function emptyState(title, desc, actionHtml = '') {
  return `
    <div class="laz-empty-state">
      <div class="laz-empty-icon">${icon('file', 22)}</div>
      <strong>${esc(title)}</strong>
      <p>${esc(desc)}</p>
      ${actionHtml}
    </div>
  `;
}

export function accessDeniedState(moduleLabel) {
  return `
    <div class="laz-empty-state">
      <div class="laz-empty-icon">${icon('shield', 22)}</div>
      <strong>Accès restreint</strong>
      <p>Votre rôle actuel ne dispose pas des permissions nécessaires pour consulter « ${esc(moduleLabel)} ». Les droits définitifs sont appliqués côté serveur.</p>
    </div>
  `;
}

export function openModal({ title, eyebrow = 'ACTION', bodyHtml, footerHtml = '', size = 'md', onMount }) {
  closeModal();
  const backdrop = document.createElement('div');
  backdrop.className = 'laz-form-backdrop';
  backdrop.id = 'lazDynamicModal';
  backdrop.innerHTML = `
    <div class="laz-form-modal laz-modal-${esc(size)}" role="dialog" aria-modal="true" aria-label="${esc(title)}">
      <div class="modal-heading">
        <div>
          <span class="eyebrow">${esc(eyebrow)}</span>
          <h2>${esc(title)}</h2>
        </div>
        <button type="button" class="icon-button" data-modal-close aria-label="Fermer">${icon('close', 18)}</button>
      </div>
      <div class="laz-modal-body">${bodyHtml}</div>
      ${footerHtml ? `<div class="laz-modal-footer">${footerHtml}</div>` : ''}
    </div>
  `;
  document.body.appendChild(backdrop);

  backdrop.addEventListener('click', (e) => {
    if (e.target === backdrop || e.target.closest('[data-modal-close]')) {
      closeModal();
    }
  });
  if (typeof onMount === 'function') {
    onMount(backdrop);
  }
  const firstInput = backdrop.querySelector('input, select, textarea, button.button-primary');
  if (firstInput) firstInput.focus();
  return backdrop;
}

export function closeModal() {
  const existing = document.getElementById('lazDynamicModal');
  if (existing) existing.remove();
}

export function confirmDialog({ title, message, confirmLabel = 'Confirmer', danger = false, onConfirm }) {
  openModal({
    eyebrow: 'CONFIRMATION',
    title,
    size: 'sm',
    bodyHtml: `<p class="modal-copy">${esc(message)}</p>`,
    footerHtml: `
      <div class="form-actions">
        <button type="button" class="button button-secondary" data-modal-close>Annuler</button>
        <button type="button" class="button ${danger ? 'button-danger' : 'button-primary'}" id="lazConfirmBtn">${esc(confirmLabel)}</button>
      </div>
    `,
    onMount: (modal) => {
      modal.querySelector('#lazConfirmBtn')?.addEventListener('click', async () => {
        closeModal();
        await onConfirm?.();
      });
    },
  });
}

export function bindTableFilter(container, inputSelector = '[data-filter-input]', tableSelector = '.laz-table tbody tr') {
  const input = container.querySelector(inputSelector);
  if (!input) return;
  input.addEventListener('input', () => {
    const q = input.value.trim().toLowerCase();
    container.querySelectorAll(tableSelector).forEach((tr) => {
      if (tr.querySelector('.empty-cell')) return;
      tr.hidden = Boolean(q) && !tr.textContent.toLowerCase().includes(q);
    });
  });
}

export function contactName(state, id) {
  if (!id) return '—';
  return state.contacts.find((c) => c.id === id)?.name || '—';
}

export function projectName(state, id) {
  if (!id) return 'Hors chantier';
  return state.projects.find((p) => p.id === id)?.name || '—';
}

export function memberName(state, id) {
  if (!id) return 'Non assigné';
  return state.members.find((m) => m.id === id)?.name || '—';
}
