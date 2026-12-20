/**
 * Modules Gestion des chantiers :
 * - Liste & création de chantiers
 * - Fiche chantier complète à 7 onglets :
 *   1. Vue d'ensemble (informations, historique des statuts, tâches)
 *   2. Budget & rentabilité (prévisionnel vs réel, main-d'œuvre heures, alertes expliquées)
 *   3. Achats
 *   4. Équipe & heures
 *   5. Planning
 *   6. Documents (multi-rattachés)
 *   7. Devis, factures & commentaires
 */

import { esc, toNumber } from '../core/security.js';
import { formatMoney, formatDate, t } from '../core/i18n.js';
import { icon } from '../core/icons.js';
import {
  getState,
  visibleProjects,
  saveProject,
  deleteProject,
  computeProjectProfitability,
  computeDocumentTotal,
  recordPurchaseAsExpense,
  saveTimeEntry,
  toggleProjectMember,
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
  memberName,
  accessDeniedState,
} from '../core/ui.js';
import { renderCommentThread } from './collaboration.js';
import { openInvoiceModal } from './commercial.js';

const PROJECT_STATUSES = ['À préparer', 'Planifié', 'En cours', 'En pause', 'Terminé', 'Archivé'];

export function renderProjects(container, { navigate }) {
  const state = getState();
  if (!canAccess(state, 'projects', 'view')) {
    container.innerHTML = accessDeniedState('Chantiers');
    return;
  }

  let statusFilter = 'all';

  const draw = () => {
    const all = visibleProjects(state);
    const list = statusFilter === 'all' ? all : all.filter((p) => p.status === statusFilter);

    const rows = list.map((p) => {
      const prof = computeProjectProfitability(p.id);
      return `
        <tr>
          <td>
            <button type="button" class="link-cell" data-open-project="${esc(p.id)}"><strong>${esc(p.name)}</strong></button>
            <div class="cell-sub">${esc(p.address || 'Adresse non renseignée')}</div>
          </td>
          <td>${esc(contactName(state, p.clientId))}</td>
          <td>${statusBadge(p.status)}</td>
          <td>
            <div class="inline-progress"><span>${esc(p.progress || 0)} %</span><div class="progress-track"><i style="width:${Math.min(100, Math.max(0, Number(p.progress) || 0))}%"></i></div></div>
          </td>
          <td>${esc(formatMoney(prof?.forecast.total || 0))}</td>
          <td><strong>${esc(formatMoney(prof?.actual.total || 0))}</strong></td>
          <td class="cell-actions">
            <button type="button" class="text-button" data-open-project="${esc(p.id)}">Ouvrir ${icon('arrowRight', 12)}</button>
            ${canAccess(state, 'projects', 'delete') ? `<button type="button" class="icon-button" data-del-project="${esc(p.id)}">${icon('trash', 14)}</button>` : ''}
          </td>
        </tr>
      `;
    });

    container.innerHTML = `
      ${pageShell(
        'GESTION DES CHANTIERS',
        'Tous les chantiers',
        'Cliquez sur un chantier pour ouvrir sa fiche complète (7 onglets).',
        canAccess(state, 'projects', 'create')
          ? `<button type="button" class="button button-primary" id="newProjectBtn">${icon('plus', 15)} Nouveau chantier</button>`
          : ''
      )}
      <div class="module-toolbar">
        <label class="module-search">${icon('search', 15)}<input data-filter-input placeholder="Rechercher un chantier, client, lieu…"></label>
        <select class="toolbar-select" id="projectStatusFilter" aria-label="Filtrer par statut">
          <option value="all">Tous les statuts (${all.length})</option>
          ${PROJECT_STATUSES.map((s) => `<option value="${esc(s)}" ${statusFilter === s ? 'selected' : ''}>${esc(s)}</option>`).join('')}
        </select>
      </div>
      ${panel(
        'Vos chantiers',
        'Périmètre filtré selon vos droits d’accès et affectations.',
        dataTable(['Chantier', 'Client', 'Statut', 'Avancement', 'Coûts prévus', 'Coûts réels', ''], rows, 'Aucun chantier.')
      )}
    `;

    bindTableFilter(container);
    container.querySelector('#projectStatusFilter')?.addEventListener('change', (e) => {
      statusFilter = e.target.value;
      draw();
    });
    container.querySelector('#newProjectBtn')?.addEventListener('click', () => openProjectForm(null, (p) => navigate('projectDetail', { id: p.id })));
    container.querySelectorAll('[data-open-project]').forEach((b) => {
      b.addEventListener('click', () => navigate('projectDetail', { id: b.dataset.openProject }));
    });
    container.querySelectorAll('[data-del-project]').forEach((b) => {
      b.addEventListener('click', () => {
        confirmDialog({
          title: 'Supprimer ce chantier ?',
          message: 'Cette action retirera la fiche chantier.',
          confirmLabel: 'Supprimer',
          danger: true,
          onConfirm: async () => {
            await deleteProject(b.dataset.delProject);
            showToast('Chantier supprimé.');
            draw();
          },
        });
      });
    });
  };

  draw();
}

export function openProjectForm(existing = null, onSaved) {
  const state = getState();
  const clients = state.contacts.filter((c) => c.type === 'client' || c.type === 'both');

  openModal({
    eyebrow: existing ? 'MODIFICATION CHANTIER' : 'NOUVEAU CHANTIER',
    title: existing ? existing.name : 'Créer un chantier',
    size: 'lg',
    bodyHtml: `
      <form id="projectForm" class="laz-form-grid">
        <label class="laz-field"><span>Nom du chantier *</span><input name="name" required value="${esc(existing?.name || '')}"></label>
        <label class="laz-field"><span>Type / corps de métier</span><input name="type" value="${esc(existing?.type || '')}" placeholder="Ex. Rénovation, Électricité"></label>
        <label class="laz-field"><span>Client</span>
          <select name="clientId">
            <option value="">— Aucun —</option>
            ${clients.map((c) => `<option value="${esc(c.id)}" ${existing?.clientId === c.id ? 'selected' : ''}>${esc(c.name)}</option>`).join('')}
          </select>
        </label>
        <label class="laz-field"><span>Responsable</span>
          <select name="managerId">
            ${state.members.map((m) => `<option value="${esc(m.id)}" ${existing?.managerId === m.id ? 'selected' : ''}>${esc(m.name)}</option>`).join('')}
          </select>
        </label>
        <label class="laz-field laz-field-full"><span>Adresse</span><input name="address" value="${esc(existing?.address || '')}"></label>
        <label class="laz-field"><span>Date de début</span><input name="startDate" type="date" value="${esc(existing?.startDate || '')}"></label>
        <label class="laz-field"><span>Fin prévisionnelle</span><input name="endDate" type="date" value="${esc(existing?.endDate || '')}"></label>
        <label class="laz-field"><span>Statut</span>
          <select name="status">${PROJECT_STATUSES.map((s) => `<option ${existing?.status === s ? 'selected' : ''}>${s}</option>`).join('')}</select>
        </label>
        <label class="laz-field"><span>Avancement (%)</span><input name="progress" type="number" min="0" max="100" value="${esc(existing?.progress ?? 0)}"></label>
        <label class="laz-field laz-field-full"><span>Description</span><textarea name="description" rows="2">${esc(existing?.description || '')}</textarea></label>
        <div class="form-actions laz-field-full">
          <button type="button" class="button button-secondary" data-modal-close>Annuler</button>
          <button type="submit" class="button button-primary">Enregistrer</button>
        </div>
      </form>
    `,
    onMount: (modal) => {
      modal.querySelector('#projectForm')?.addEventListener('submit', async (e) => {
        e.preventDefault();
        const d = Object.fromEntries(new FormData(e.currentTarget));
        if (existing?.id) d.id = existing.id;
        d.clientId = d.clientId || null;
        d.progress = toNumber(d.progress, 0);
        const saved = await saveProject(d);
        closeModal();
        showToast(existing ? 'Chantier mis à jour.' : 'Chantier créé.');
        onSaved?.(saved);
      });
    },
  });
}

// ---------- FICHE CHANTIER 7 ONGLETS ----------
export function renderProjectDetail(container, { navigate, params }) {
  const state = getState();
  const allowedProjects = visibleProjects(state);
  const projectId = params?.id || allowedProjects[0]?.id;
  const project = allowedProjects.find((p) => p.id === projectId);

  if (!project) {
    renderProjects(container, { navigate });
    return;
  }

  let activeTab = params?.tab || 'overview';
  const tabs = [
    { id: 'overview', label: 'Vue d’ensemble' },
    { id: 'budget', label: 'Budget & rentabilité' },
    { id: 'purchases', label: 'Achats' },
    { id: 'team', label: 'Équipe & heures' },
    { id: 'planning', label: 'Planning' },
    { id: 'documents', label: 'Documents' },
    { id: 'commercial', label: 'Devis, factures & échanges' },
  ];

  const draw = () => {
    const p = getState().projects.find((x) => x.id === project.id);
    if (!p) {
      navigate('projects');
      return;
    }
    const prof = computeProjectProfitability(p.id);
    const pPurchases = getState().purchases.filter((x) => x.projectId === p.id);
    const pTasks = getState().tasks.filter((x) => x.projectId === p.id);
    const pTimes = getState().timeEntries.filter((x) => x.projectId === p.id);
    const pDocs = getState().documents.filter((d) => d.links?.some((l) => l.entityType === 'project' && l.entityId === p.id));
    const pQuotes = getState().quotes.filter((q) => q.projectId === p.id);
    const pInvoices = getState().invoices.filter((i) => i.projectId === p.id);

    let tabBody = '';

    if (activeTab === 'overview') {
      tabBody = `
        <div class="metric-grid">
          ${metricCard('Avancement', `${p.progress || 0} %`, p.status, 'projects', 'violet')}
          ${metricCard('Revenus prévus', formatMoney(prof.plannedRevenue), `Facturé : ${formatMoney(prof.invoicedTotal)}`, 'commercial')}
          ${metricCard('Coûts réels', formatMoney(prof.actual.total), `Budget : ${formatMoney(prof.forecast.total)}`, 'finance')}
          ${metricCard('Marge estimée', formatMoney(prof.actualMargin), `${prof.actualMarginRate} % (avant frais généraux)`, 'trendUp')}
        </div>
        <div class="dashboard-grid">
          ${panel(
            'Informations générales',
            'Données clés du chantier',
            `<div class="detail-meta-grid">
              <div><small>Client</small><strong>${esc(contactName(getState(), p.clientId))}</strong></div>
              <div><small>Responsable</small><strong>${esc(memberName(getState(), p.managerId))}</strong></div>
              <div><small>Adresse</small><strong>${esc(p.address || '—')}</strong></div>
              <div><small>Dates</small><strong>${esc(formatDate(p.startDate))} → ${esc(formatDate(p.endDate))}</strong></div>
            </div>
            ${p.description ? `<p class="modal-copy">${esc(p.description)}</p>` : ''}`
          )}
          ${panel(
            'Historique des statuts',
            'Traçabilité complète des changements.',
            `<ul class="module-list">${(p.statusHistory || [])
              .map((h) => `<li>${statusBadge(h.status)} · ${esc(formatDate(h.at))} — ${esc(h.by)}</li>`)
              .join('')}</ul>`
          )}
        </div>
      `;
    } else if (activeTab === 'budget') {
      tabBody = `
        <div class="notice-box">
          <strong>Lecture explicite de la rentabilité</strong>
          <p>${esc(t('margin_disclaimer'))} Chiffre d’affaires facturé (${esc(formatMoney(prof.invoicedTotal))}) et encaissements (${esc(formatMoney(prof.collectedTotal))}) sont affichés séparément des coûts (${esc(formatMoney(prof.actual.total))}).</p>
        </div>
        <div class="metric-grid">
          ${metricCard('Budget coûts prévu', formatMoney(prof.forecast.total), `${prof.forecast.hours} h prévues`, 'finance')}
          ${metricCard('Coûts réels', formatMoney(prof.actual.total), `${prof.actual.hours} h enregistrées`, 'trendUp', 'violet')}
          ${metricCard('Écart', formatMoney(prof.variance), prof.variance > 0 ? 'Dépassement' : 'Sous budget', 'alert')}
          ${metricCard('Marge chantier', formatMoney(prof.actualMargin), `${prof.actualMarginRate} % (prévu ${prof.forecastMarginRate} %)`, 'check')}
        </div>
        ${panel(
          'Alertes budget expliquées',
          'Aucune donnée financière n’est modifiée automatiquement.',
          prof.alerts.length
            ? prof.alerts
                .map(
                  (a) => `<div class="alert-card alert-${esc(a.level)}"><strong>${esc(a.title)}</strong><p>${esc(a.reason)}</p></div>`
                )
                .join('')
            : '<p class="muted-copy">Aucune alerte active sur ce chantier.</p>'
        )}
        <div class="dashboard-grid">
          ${panel(
            'Comparaison par poste',
            'Les achats convertis ne sont jamais comptés deux fois.',
            dataTable(
              ['Poste', 'Prévisionnel', 'Réel', 'Restant'],
              [
                ['Matériaux', prof.forecast.materials, prof.actual.materials],
                ['Main-d’œuvre (heures)', prof.forecast.labor, prof.actual.labor],
                ['Sous-traitance', prof.forecast.subcontract, prof.actual.subcontract],
                ['Autres coûts', prof.forecast.other, prof.actual.other],
              ].map(
                ([lbl, fc, ac]) =>
                  `<tr><td><strong>${esc(lbl)}</strong></td><td>${esc(formatMoney(fc))}</td><td>${esc(formatMoney(ac))}</td><td>${esc(formatMoney(fc - ac))}</td></tr>`
              )
            )
          )}
          ${panel(
            'Modifier le budget prévisionnel',
            'Actualise immédiatement les écarts et alertes.',
            `<form id="budgetForm" class="laz-form-grid">
              <label class="laz-field"><span>Revenus prévus</span><input name="plannedRevenue" type="number" step="0.01" value="${esc(prof.plannedRevenue)}"></label>
              <label class="laz-field"><span>Matériaux prévus</span><input name="materials" type="number" step="0.01" value="${esc(prof.forecast.materials)}"></label>
              <label class="laz-field"><span>Main-d’œuvre prévue</span><input name="labor" type="number" step="0.01" value="${esc(prof.forecast.labor)}"></label>
              <label class="laz-field"><span>Heures prévues</span><input name="plannedHours" type="number" step="0.5" value="${esc(prof.forecast.hours)}"></label>
              <label class="laz-field"><span>Sous-traitance prévue</span><input name="subcontract" type="number" step="0.01" value="${esc(prof.forecast.subcontract)}"></label>
              <label class="laz-field"><span>Autres coûts prévus</span><input name="other" type="number" step="0.01" value="${esc(prof.forecast.other)}"></label>
              <div class="form-actions laz-field-full">
                <button type="submit" class="button button-primary">Enregistrer le budget</button>
              </div>
            </form>`
          )}
        </div>
      `;
    } else if (activeTab === 'purchases') {
      tabBody = panel(
        'Achats affectés à ce chantier',
        'Convertissez un achat reçu en dépense unique (anti-double comptage).',
        dataTable(
          ['Réf.', 'Fournisseur', 'Description', 'Montant', 'Statut', 'Dépense liée'],
          pPurchases.map(
            (pu) => `<tr>
              <td><strong>${esc(pu.reference)}</strong></td>
              <td>${esc(contactName(getState(), pu.supplierId))}</td>
              <td>${esc(pu.description)}</td>
              <td>${esc(formatMoney(pu.amount))}</td>
              <td>${statusBadge(pu.status)}</td>
              <td>${pu.expenseId ? statusBadge('Comptabilisée') : `<button type="button" class="text-button" data-convert-pur="${esc(pu.id)}">Convertir en dépense</button>`}</td>
            </tr>`
          ),
          'Aucun achat lié à ce chantier.'
        ),
        `<a class="inline-link" href="#purchases" data-page="purchases">Gérer les achats</a>`
      );
    } else if (activeTab === 'team') {
      tabBody = `
        <div class="dashboard-grid">
          ${panel(
            'Équipe affectée',
            'Activez ou retirez les accès au chantier par collaborateur.',
            `<div class="checklist-list">${getState().members
              .map((m) => {
                const assigned = (p.assignedMemberIds || []).includes(m.id);
                return `<label class="checklist-row"><input type="checkbox" data-toggle-member="${esc(m.id)}" ${assigned ? 'checked' : ''}><span><strong>${esc(m.name)}</strong><small>${esc(m.email)} · ${esc(formatMoney(m.hourlyRate))}/h</small></span></label>`;
              })
              .join('')}</div>`
          )}
          ${panel(
            'Saisir des heures (alimente la main-d’œuvre)',
            'Chaque saisie met à jour instantanément le coût réel main-d’œuvre du chantier.',
            `<form id="quickTimeForm" class="laz-form-grid">
              <label class="laz-field"><span>Collaborateur</span>
                <select name="memberId">${getState().members.map((m) => `<option value="${esc(m.id)}">${esc(m.name)}</option>`).join('')}</select>
              </label>
              <label class="laz-field"><span>Heures *</span><input name="hours" type="number" step="0.5" min="0.5" required></label>
              <label class="laz-field"><span>Date</span><input name="date" type="date" value="${new Date().toISOString().slice(0, 10)}"></label>
              <label class="laz-field"><span>Note</span><input name="note" placeholder="Intervention réalisée"></label>
              <div class="form-actions laz-field-full"><button type="submit" class="button button-primary">Ajouter les heures</button></div>
            </form>`
          )}
        </div>
        ${panel(
          'Heures enregistrées',
          `Total : ${prof.actual.hours} h · Coût main-d’œuvre : ${formatMoney(prof.actual.labor)}`,
          dataTable(
            ['Date', 'Collaborateur', 'Heures', 'Taux horaire', 'Coût', 'Note'],
            pTimes.map(
              (te) => `<tr><td>${esc(formatDate(te.date))}</td><td>${esc(memberName(getState(), te.memberId))}</td><td>${esc(te.hours)} h</td><td>${esc(formatMoney(te.hourlyRate))}</td><td><strong>${esc(formatMoney(te.hours * te.hourlyRate))}</strong></td><td>${esc(te.note || '—')}</td></tr>`
            ),
            'Aucune heure enregistrée.'
          )
        )}
      `;
    } else if (activeTab === 'planning') {
      tabBody = panel(
        'Tâches & interventions du chantier',
        'Rattachées au planning global de l’entreprise.',
        dataTable(
          ['Tâche', 'Date', 'Type', 'Responsable', 'Statut'],
          pTasks.map(
            (tk) => `<tr><td><strong>${esc(tk.title)}</strong></td><td>${esc(formatDate(tk.date))}</td><td>${esc(tk.type)}</td><td>${esc(memberName(getState(), tk.assigneeId))}</td><td>${statusBadge(tk.status)}</td></tr>`
          ),
          'Aucune tâche rattachée.'
        ),
        `<a class="inline-link" href="#planning" data-page="planning">Ouvrir le planning</a>`
      );
    } else if (activeTab === 'documents') {
      tabBody = panel(
        'Documents & liens rattachés',
        'Un même document peut être partagé entre plusieurs fiches sans copie.',
        dataTable(
          ['Nom', 'Type', 'Source', 'Ajouté par', 'Date'],
          pDocs.map(
            (d) => `<tr><td><strong>${esc(d.name)}</strong></td><td>${esc(d.type)}</td><td>${d.source === 'external' ? statusBadge('Lien externe') : statusBadge('Fichier')}</td><td>${esc(d.uploadedBy)}</td><td>${esc(formatDate(d.uploadedAt))}</td></tr>`
          ),
          'Aucun document rattaché à ce chantier.'
        ),
        `<a class="inline-link" href="#documents" data-page="documents">Ajouter un document</a>`
      );
    } else if (activeTab === 'commercial') {
      tabBody = `
        <div class="dashboard-grid">
          ${panel(
            'Devis liés',
            'Propositions commerciales rattachées',
            dataTable(
              ['Référence', 'Objet', 'Montant', 'Statut'],
              pQuotes.map((q) => `<tr><td><strong>${esc(q.reference)}</strong></td><td>${esc(q.object)}</td><td>${esc(formatMoney(computeDocumentTotal(q.lines)))}</td><td>${statusBadge(q.status)}</td></tr>`),
              'Aucun devis lié.'
            )
          )}
          ${panel(
            'Factures liées',
            'Créez une facture directement depuis ce chantier.',
            dataTable(
              ['Référence', 'Objet', 'Montant', 'Statut'],
              pInvoices.map((i) => `<tr><td><strong>${esc(i.reference)}</strong></td><td>${esc(i.object)}</td><td>${esc(formatMoney(computeDocumentTotal(i.lines)))}</td><td>${statusBadge(i.status)}</td></tr>`),
              'Aucune facture liée.'
            ),
            `<button type="button" class="button button-secondary" id="projectInvoiceBtn">${icon('plus', 14)} Facturer</button>`
          )}
        </div>
        ${panel(
          'Commentaires & échanges terrain',
          'Discutez autour du chantier, @mentionnez un collègue ou convertissez un message en tâche.',
          `<div id="projectCommentsMount"></div>`
        )}
      `;
    }

    container.innerHTML = `
      ${pageShell(
        'FICHE CHANTIER',
        p.name,
        `${contactName(getState(), p.clientId)} · ${p.address || 'Adresse non renseignée'}`,
        `<button type="button" class="button button-secondary" id="backProjectsBtn">${icon('arrowLeft', 14)} Liste</button>
         <button type="button" class="button button-primary" id="editProjectBtn">${icon('edit', 14)} Modifier</button>`
      )}
      <div class="laz-tabs" role="tablist">
        ${tabs.map((tb) => `<button type="button" role="tab" class="laz-tab ${activeTab === tb.id ? 'is-active' : ''}" data-tab="${tb.id}">${esc(tb.label)}</button>`).join('')}
      </div>
      <div class="laz-tab-panel">${tabBody}</div>
    `;

    container.querySelector('#backProjectsBtn')?.addEventListener('click', () => navigate('projects'));
    container.querySelector('#editProjectBtn')?.addEventListener('click', () => openProjectForm(p, () => draw()));
    container.querySelectorAll('[data-tab]').forEach((b) => {
      b.addEventListener('click', () => {
        activeTab = b.dataset.tab;
        draw();
      });
    });

    container.querySelector('#budgetForm')?.addEventListener('submit', async (e) => {
      e.preventDefault();
      const d = Object.fromEntries(new FormData(e.currentTarget));
      await saveProject({
        id: p.id,
        budget: {
          plannedRevenue: toNumber(d.plannedRevenue, 0),
          materials: toNumber(d.materials, 0),
          labor: toNumber(d.labor, 0),
          plannedHours: toNumber(d.plannedHours, 0),
          subcontract: toNumber(d.subcontract, 0),
          other: toNumber(d.other, 0),
        },
      });
      showToast('Budget prévisionnel enregistré.');
      draw();
    });

    container.querySelectorAll('[data-convert-pur]').forEach((b) => {
      b.addEventListener('click', async () => {
        const res = await recordPurchaseAsExpense(b.dataset.convertPur);
        showToast(res.created ? 'Achat converti en dépense unique.' : 'Déjà converti (doublon évité).');
        draw();
      });
    });

    container.querySelectorAll('[data-toggle-member]').forEach((chk) => {
      chk.addEventListener('change', async () => {
        await toggleProjectMember(p.id, chk.dataset.toggleMember);
        showToast('Affectation mise à jour.');
        draw();
      });
    });

    container.querySelector('#quickTimeForm')?.addEventListener('submit', async (e) => {
      e.preventDefault();
      const d = Object.fromEntries(new FormData(e.currentTarget));
      await saveTimeEntry({ ...d, projectId: p.id });
      showToast('Heures enregistrées et coût main-d’œuvre actualisé.');
      draw();
    });

    container.querySelector('#projectInvoiceBtn')?.addEventListener('click', () => {
      openInvoiceModal(p.id, () => draw());
    });

    const commentsMount = container.querySelector('#projectCommentsMount');
    if (commentsMount) {
      renderCommentThread(commentsMount, 'project', p.id, () => {});
    }
  };

  draw();
}
