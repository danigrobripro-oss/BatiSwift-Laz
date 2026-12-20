/**
 * Vue : Contacts unifiés (Clients, Fournisseurs, Client & Fournisseur)
 * Une fiche unique rassemble devis, factures, achats, chantiers et documents associés.
 */

import { esc } from '../core/security.js';
import { formatMoney } from '../core/i18n.js';
import { icon } from '../core/icons.js';
import { getState, saveContact, deleteContact, canAccess } from '../core/store.js';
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
  accessDeniedState,
} from '../core/ui.js';

const TYPE_LABELS = {
  client: 'Client',
  supplier: 'Fournisseur',
  both: 'Client et fournisseur',
};

export function renderContacts(container, { navigate }) {
  const state = getState();
  if (!canAccess(state, 'contacts', 'view')) {
    container.innerHTML = accessDeniedState('Contacts');
    return;
  }

  let activeFilter = 'all';

  const draw = () => {
    const list = state.contacts.filter((c) => {
      if (activeFilter === 'all') return true;
      if (activeFilter === 'client') return c.type === 'client' || c.type === 'both';
      if (activeFilter === 'supplier') return c.type === 'supplier' || c.type === 'both';
      return true;
    });

    const rows = list.map((c) => {
      const nbQuotes = state.quotes.filter((q) => q.clientId === c.id).length;
      const nbPurchases = state.purchases.filter((p) => p.supplierId === c.id).length;
      return `
        <tr>
          <td>
            <button type="button" class="link-cell" data-view-contact="${esc(c.id)}"><strong>${esc(c.name)}</strong></button>
            ${c.company && c.company !== c.name ? `<div class="cell-sub">${esc(c.company)}</div>` : ''}
          </td>
          <td>${statusBadge(TYPE_LABELS[c.type] || c.type)}</td>
          <td>${esc(c.email || '—')}</td>
          <td>${esc(c.phone || '—')}</td>
          <td>${nbQuotes} devis · ${nbPurchases} achat(s)</td>
          <td class="cell-actions">
            <button type="button" class="icon-button" data-edit-contact="${esc(c.id)}" title="Modifier">${icon('edit', 14)}</button>
            ${canAccess(state, 'contacts', 'delete') ? `<button type="button" class="icon-button" data-del-contact="${esc(c.id)}" title="Supprimer">${icon('trash', 14)}</button>` : ''}
          </td>
        </tr>
      `;
    });

    container.innerHTML = `
      ${pageShell(
        'RÉPERTOIRE UNIFIÉ',
        'Contacts',
        'Une même fiche entreprise peut être à la fois cliente et fournisseur.',
        canAccess(state, 'contacts', 'create')
          ? `<button type="button" class="button button-primary" id="newContactBtn">${icon('plus', 15)} Nouveau contact</button>`
          : ''
      )}
      <div class="module-toolbar">
        <label class="module-search">${icon('search', 15)}<input data-filter-input placeholder="Rechercher un nom, e-mail, téléphone…"></label>
        <div class="view-switch">
          <button type="button" class="${activeFilter === 'all' ? 'is-selected' : ''}" data-contact-filter="all">Tous (${state.contacts.length})</button>
          <button type="button" class="${activeFilter === 'client' ? 'is-selected' : ''}" data-contact-filter="client">Clients</button>
          <button type="button" class="${activeFilter === 'supplier' ? 'is-selected' : ''}" data-contact-filter="supplier">Fournisseurs</button>
        </div>
      </div>
      ${panel(
        'Clients & fournisseurs',
        'Historique commercial centralisé sans doublon',
        dataTable(['Nom', 'Relation', 'E-mail', 'Téléphone', 'Activité liée', ''], rows, 'Aucun contact enregistré.')
      )}
    `;

    bindTableFilter(container);
    container.querySelector('#newContactBtn')?.addEventListener('click', () => openContactForm(null, draw));
    container.querySelectorAll('[data-contact-filter]').forEach((b) => {
      b.addEventListener('click', () => {
        activeFilter = b.dataset.contactFilter;
        draw();
      });
    });
    container.querySelectorAll('[data-edit-contact]').forEach((b) => {
      b.addEventListener('click', () => {
        const contact = state.contacts.find((c) => c.id === b.dataset.editContact);
        if (contact) openContactForm(contact, draw);
      });
    });
    container.querySelectorAll('[data-del-contact]').forEach((b) => {
      b.addEventListener('click', () => {
        const contact = state.contacts.find((c) => c.id === b.dataset.delContact);
        if (!contact) return;
        confirmDialog({
          title: 'Supprimer ce contact ?',
          message: `« ${contact.name} » sera retiré du répertoire.`,
          confirmLabel: 'Supprimer',
          danger: true,
          onConfirm: async () => {
            await deleteContact(contact.id);
            showToast('Contact supprimé.');
            draw();
          },
        });
      });
    });
    container.querySelectorAll('[data-view-contact]').forEach((b) => {
      b.addEventListener('click', () => openContactDetail(b.dataset.viewContact, navigate, draw));
    });
  };

  draw();
}

export function openContactForm(existing = null, onSaved) {
  openModal({
    eyebrow: existing ? 'MODIFICATION' : 'NOUVEAU CONTACT',
    title: existing ? existing.name : 'Ajouter un contact',
    bodyHtml: `
      <form id="contactForm" class="laz-form-grid">
        <label class="laz-field"><span>Nom / contact principal *</span><input name="name" required value="${esc(existing?.name || '')}"></label>
        <label class="laz-field"><span>Entreprise</span><input name="company" value="${esc(existing?.company || '')}"></label>
        <label class="laz-field"><span>Type de relation *</span>
          <select name="type" required>
            <option value="client" ${existing?.type === 'client' ? 'selected' : ''}>Client</option>
            <option value="supplier" ${existing?.type === 'supplier' ? 'selected' : ''}>Fournisseur</option>
            <option value="both" ${existing?.type === 'both' ? 'selected' : ''}>Client et fournisseur</option>
          </select>
        </label>
        <label class="laz-field"><span>E-mail</span><input name="email" type="email" value="${esc(existing?.email || '')}"></label>
        <label class="laz-field"><span>Téléphone</span><input name="phone" type="tel" value="${esc(existing?.phone || '')}"></label>
        <label class="laz-field"><span>Adresse</span><input name="address" value="${esc(existing?.address || '')}"></label>
        <label class="laz-field laz-field-full"><span>Notes internes</span><textarea name="notes" rows="3">${esc(existing?.notes || '')}</textarea></label>
        <div class="form-actions laz-field-full">
          <button type="button" class="button button-secondary" data-modal-close>Annuler</button>
          <button type="submit" class="button button-primary">Enregistrer</button>
        </div>
      </form>
    `,
    onMount: (modal) => {
      modal.querySelector('#contactForm')?.addEventListener('submit', async (e) => {
        e.preventDefault();
        const data = Object.fromEntries(new FormData(e.currentTarget));
        if (existing?.id) data.id = existing.id;
        await saveContact(data);
        closeModal();
        showToast(existing ? 'Contact mis à jour.' : 'Contact ajouté.');
        onSaved?.();
      });
    },
  });
}

function openContactDetail(contactId, navigate, onChanged) {
  const state = getState();
  const c = state.contacts.find((x) => x.id === contactId);
  if (!c) return;
  const projects = state.projects.filter((p) => p.clientId === c.id);
  const quotes = state.quotes.filter((q) => q.clientId === c.id);
  const invoices = state.invoices.filter((i) => i.clientId === c.id);
  const purchases = state.purchases.filter((p) => p.supplierId === c.id);
  const docs = state.documents.filter((d) => d.links?.some((l) => l.entityType === 'contact' && l.entityId === c.id));

  openModal({
    eyebrow: TYPE_LABELS[c.type] || 'CONTACT',
    title: c.name,
    size: 'lg',
    bodyHtml: `
      <div class="detail-meta-grid">
        <div><small>E-mail</small><strong>${esc(c.email || '—')}</strong></div>
        <div><small>Téléphone</small><strong>${esc(c.phone || '—')}</strong></div>
        <div><small>Adresse</small><strong>${esc(c.address || '—')}</strong></div>
        <div><small>Entreprise</small><strong>${esc(c.company || '—')}</strong></div>
      </div>
      ${c.notes ? `<div class="notice-box"><strong>Notes</strong><p>${esc(c.notes)}</p></div>` : ''}
      <div class="dashboard-grid">
        <section class="panel-soft">
          <h3>Chantiers (${projects.length})</h3>
          ${projects.length ? projects.map((p) => `<div class="mini-row"><button type="button" class="link-cell" data-goto-project="${esc(p.id)}">${esc(p.name)}</button> ${statusBadge(p.status)}</div>`).join('') : '<p class="muted-copy">Aucun chantier lié.</p>'}
        </section>
        <section class="panel-soft">
          <h3>Devis & factures (${quotes.length} / ${invoices.length})</h3>
          ${quotes.map((q) => `<div class="mini-row"><span>${esc(q.reference)} — ${esc(q.object)}</span> ${statusBadge(q.status)}</div>`).join('')}
          ${invoices.map((i) => `<div class="mini-row"><span>${esc(i.reference)}</span> ${statusBadge(i.status)}</div>`).join('')}
          ${!quotes.length && !invoices.length ? '<p class="muted-copy">Aucun document commercial lié.</p>' : ''}
        </section>
        <section class="panel-soft">
          <h3>Achats fournisseur (${purchases.length})</h3>
          ${purchases.length ? purchases.map((p) => `<div class="mini-row"><span>${esc(p.reference)} — ${esc(p.description)}</span><strong>${esc(formatMoney(p.amount))}</strong></div>`).join('') : '<p class="muted-copy">Aucun achat lié.</p>'}
        </section>
        <section class="panel-soft">
          <h3>Documents liés (${docs.length})</h3>
          ${docs.length ? docs.map((d) => `<div class="mini-row"><span>${esc(d.name)}</span><small>${esc(d.type)}</small></div>`).join('') : '<p class="muted-copy">Aucun document rattaché.</p>'}
        </section>
      </div>
    `,
    footerHtml: `
      <div class="form-actions">
        <button type="button" class="button button-secondary" id="editFromDetailBtn">${icon('edit', 14)} Modifier</button>
        <button type="button" class="button button-primary" data-modal-close>Fermer</button>
      </div>
    `,
    onMount: (modal) => {
      modal.querySelector('#editFromDetailBtn')?.addEventListener('click', () => {
        openContactForm(c, onChanged);
      });
      modal.querySelectorAll('[data-goto-project]').forEach((btn) => {
        btn.addEventListener('click', () => {
          closeModal();
          navigate('projectDetail', { id: btn.dataset.gotoProject });
        });
      });
    },
  });
}
