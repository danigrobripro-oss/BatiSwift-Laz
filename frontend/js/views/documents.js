/**
 * Vue : Documents & stockage
 * Supporte l'ajout de métadonnées/fichiers locaux ET de liens externes (clairement identifiés),
 * ainsi que le rattachement multiple à un chantier, contact ou achat sans dupliquer le fichier.
 */

import { esc, safeUrl } from '../core/security.js';
import { api } from '../core/api.js';
import { formatDate } from '../core/i18n.js';
import { icon } from '../core/icons.js';
import {
  getState,
  visibleProjects,
  saveDocument,
  addDocumentLink,
  deleteDocument,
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
  projectName,
  contactName,
  accessDeniedState,
} from '../core/ui.js';

export function renderDocuments(container) {
  const state = getState();
  if (!canAccess(state, 'documents', 'view')) {
    container.innerHTML = accessDeniedState('Documents');
    return;
  }

  const formatLinks = (links = []) => {
    if (!links.length) return '—';
    return links
      .map((l) => {
        if (l.entityType === 'project') return projectName(state, l.entityId);
        if (l.entityType === 'contact') return contactName(state, l.entityId);
        if (l.entityType === 'purchase') return state.purchases.find((p) => p.id === l.entityId)?.reference || 'Achat';
        return l.entityType;
      })
      .join(', ');
  };

  const draw = () => {
    const canCreate = canAccess(state, 'documents', 'create');
    const canEdit = canAccess(state, 'documents', 'edit');
    const canDelete = canAccess(state, 'documents', 'delete');
    const rows = state.documents.map((d) => {
      const extUrl = d.source === 'external' ? safeUrl(d.externalUrl) : '';
      return `
        <tr>
          <td><strong>${esc(d.name)}</strong><div class="cell-sub">${esc(d.sizeLabel || '')}</div></td>
          <td>${esc(d.type)}</td>
          <td>${d.source === 'external' ? statusBadge('Lien externe') : statusBadge('Importé')}</td>
          <td>${esc(formatLinks(d.links))}</td>
          <td>${esc(d.uploadedBy)}</td>
          <td>${esc(formatDate(d.uploadedAt))}</td>
          <td class="cell-actions">
            ${extUrl ? `<a class="text-button" href="${esc(extUrl)}" target="_blank" rel="noopener noreferrer">${icon('link', 13)} Ouvrir</a>` : ''}
            ${d.server === true && d.source !== 'external' ? `<button type="button" class="text-button" data-download-doc="${esc(d.id)}">${icon('download', 13)} Télécharger</button>` : ''}
            ${canEdit ? `<button type="button" class="text-button" data-link-doc="${esc(d.id)}">Rattacher</button>` : ''}
            ${canDelete ? `<button type="button" class="icon-button" data-del-doc="${esc(d.id)}">${icon('trash', 14)}</button>` : ''}
          </td>
        </tr>
      `;
    });

    container.innerHTML = `
      ${pageShell(
        'BIBLIOTHÈQUE DOCUMENTAIRE',
        'Documents',
        'Un même fichier ou lien peut être rattaché à plusieurs chantiers, clients ou achats.',
        `${canCreate ? `<button type="button" class="button button-secondary" id="addExternalDocBtn">${icon('link', 14)} Lien externe</button>
         <label class="button button-primary">${icon('upload', 14)} Importer un fichier<input type="file" id="docFileInput" hidden multiple></label>` : ''}`
      )}
      <div class="module-toolbar">
        <label class="module-search">${icon('search', 15)}<input data-filter-input placeholder="Rechercher un document, type, chantier…"></label>
      </div>
      <div class="notice-box">
        <strong>Stockage séparé</strong>
        <p>En mode aperçu local, seules les métadonnées des fichiers importés sont conservées. En ligne, les fichiers sont téléversés via FastAPI ; le stockage fichier/S3 est configuré côté backend.</p>
      </div>
      ${panel(
        'Tous les documents',
        'Les liens externes sont clairement distingués des fichiers hébergés par Laz.',
        dataTable(['Nom', 'Type', 'Source', 'Rattachements', 'Ajouté par', 'Date', ''], rows, 'Aucun document enregistré.')
      )}
    `;

    bindTableFilter(container);
    container.querySelector('#docFileInput')?.addEventListener('change', async (e) => {
      const MAX_BYTES = 26_214_400;
      const files = [...(e.target.files || [])];
      let added = 0;
      for (const file of files) {
        if (file.size > MAX_BYTES) {
          showToast(`« ${file.name} » dépasse la limite de 25 Mo.`, 'error');
          continue;
        }
        const kb = Math.max(1, Math.round(file.size / 1024));
        await saveDocument({
          name: file.name,
          type: file.type.startsWith('image/') ? 'Photo chantier' : 'Document',
          source: 'local',
          sizeLabel: `${kb} Ko (métadonnée locale)`,
          file,
          links: [],
        });
        added += 1;
      }
      if (added) {
        showToast(`${added} fichier(s) référencé(s) dans la bibliothèque.`);
        draw();
      }
    });

    container.querySelector('#addExternalDocBtn')?.addEventListener('click', () => {
      openModal({
        eyebrow: 'LIEN EXTERNE',
        title: 'Référencer un document externe',
        size: 'sm',
        bodyHtml: `
          <form id="extDocForm" class="laz-form-stack">
            <label class="laz-field"><span>Nom du document *</span><input name="name" required placeholder="Ex. Plan architecte v2.pdf"></label>
            <label class="laz-field"><span>URL https:// *</span><input name="externalUrl" type="url" required placeholder="https://..."></label>
            <label class="laz-field"><span>Type</span>
              <select name="type"><option>Plan</option><option>Justificatif</option><option>Photo chantier</option><option>Contrat</option><option>Document</option></select>
            </label>
            <label class="laz-field"><span>Rattacher à un chantier</span>
              <select name="projectId"><option value="">— Aucun —</option>${visibleProjects(state).map((p) => `<option value="${esc(p.id)}">${esc(p.name)}</option>`).join('')}</select>
            </label>
            <p class="form-disclaimer">BâtiSwift Laz conserve uniquement le lien : il ne prétend pas héberger ce fichier.</p>
            <div class="form-actions">
              <button type="button" class="button button-secondary" data-modal-close>Annuler</button>
              <button type="submit" class="button button-primary">Ajouter le lien</button>
            </div>
          </form>
        `,
        onMount: (modal) => {
          modal.querySelector('#extDocForm')?.addEventListener('submit', async (e) => {
            e.preventDefault();
            const d = Object.fromEntries(new FormData(e.currentTarget));
            const clean = safeUrl(d.externalUrl);
            if (!clean || !/^https?:\/\//.test(clean)) {
              showToast('Seuls les liens http:// ou https:// sont acceptés.', 'error');
              return;
            }
            await saveDocument({
              name: d.name,
              type: d.type,
              source: 'external',
              externalUrl: clean,
              links: d.projectId ? [{ entityType: 'project', entityId: d.projectId }] : [],
            });
            closeModal();
            showToast('Lien documentaire enregistré.');
            draw();
          });
        },
      });
    });

    container.querySelectorAll('[data-link-doc]').forEach((b) => {
      b.addEventListener('click', () => {
        const docId = b.dataset.linkDoc;
        openModal({
          eyebrow: 'MULTI-RATTACHEMENT',
          title: 'Rattacher ce document',
          size: 'sm',
          bodyHtml: `
            <form id="docLinkForm" class="laz-form-stack">
              <label class="laz-field"><span>Chantier</span>
                <select name="projectId"><option value="">—</option>${visibleProjects(state).map((p) => `<option value="${esc(p.id)}">${esc(p.name)}</option>`).join('')}</select>
              </label>
              <label class="laz-field"><span>Client / Fournisseur</span>
                <select name="contactId"><option value="">—</option>${state.contacts.map((c) => `<option value="${esc(c.id)}">${esc(c.name)}</option>`).join('')}</select>
              </label>
              <div class="form-actions">
                <button type="button" class="button button-secondary" data-modal-close>Annuler</button>
                <button type="submit" class="button button-primary">Rattacher</button>
              </div>
            </form>
          `,
          onMount: (modal) => {
            modal.querySelector('#docLinkForm')?.addEventListener('submit', async (e) => {
              e.preventDefault();
              const d = Object.fromEntries(new FormData(e.currentTarget));
              if (d.projectId) await addDocumentLink(docId, 'project', d.projectId);
              if (d.contactId) await addDocumentLink(docId, 'contact', d.contactId);
              closeModal();
              showToast('Rattachement ajouté sans duplication.');
              draw();
            });
          },
        });
      });
    });

    container.querySelectorAll('[data-download-doc]').forEach((button) => {
      button.addEventListener('click', async () => {
        const documentId = button.dataset.downloadDoc;
        try {
          const blob = await api.documents.download(documentId);
          const documentName = state.documents.find((item) => item.id === documentId)?.name || 'document';
          const objectUrl = URL.createObjectURL(blob);
          const link = window.document.createElement('a');
          link.href = objectUrl;
          link.download = documentName;
          window.document.body.appendChild(link);
          link.click();
          link.remove();
          window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
        } catch (error) {
          showToast(error.message || 'Téléchargement impossible.', 'error');
        }
      });
    });

    container.querySelectorAll('[data-del-doc]').forEach((b) => {
      b.addEventListener('click', () => {
        confirmDialog({
          title: 'Retirer ce document ?',
          message: 'La référence sera supprimée de la bibliothèque.',
          confirmLabel: 'Retirer',
          danger: true,
          onConfirm: async () => {
            await deleteDocument(b.dataset.delDoc);
            showToast('Document retiré.');
            draw();
          },
        });
      });
    });
  };

  draw();
}
