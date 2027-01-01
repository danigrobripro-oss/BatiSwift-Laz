/**
 * Vue : Planning & Équipe (vues Jour / Semaine / Mois / Liste, tâches, heures & collaborateurs)
 */

import { esc, initials } from '../core/security.js';
import { formatDate, formatMoney } from '../core/i18n.js';
import { icon } from '../core/icons.js';
import {
  getState,
  saveTask,
  deleteTask,
  saveTimeEntry,
  inviteMember,
  ROLE_LABELS,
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
  projectName,
  memberName,
  accessDeniedState,
} from '../core/ui.js';

export function renderPlanning(container) {
  const state = getState();
  if (!canAccess(state, 'planning', 'view')) {
    container.innerHTML = accessDeniedState('Planning & Équipe');
    return;
  }

  let viewMode = 'week';

  const draw = () => {
    const today = new Date();
    const todayStr = today.toISOString().slice(0, 10);
    const weekLimit = new Date(today.getTime() + 7 * 86400000).toISOString().slice(0, 10);

    let tasks = [...state.tasks].sort((a, b) => String(a.date || '').localeCompare(String(b.date || '')));
    if (viewMode === 'day') {
      tasks = tasks.filter((t) => t.date === todayStr);
    } else if (viewMode === 'week') {
      tasks = tasks.filter((t) => !t.date || t.date <= weekLimit);
    }

    const rows = tasks.map(
      (tk) => `
      <tr>
        <td><strong>${esc(tk.title)}</strong>${tk.notes ? `<div class="cell-sub">${esc(tk.notes)}</div>` : ''}</td>
        <td>${esc(projectName(state, tk.projectId))}</td>
        <td>${esc(formatDate(tk.date))}</td>
        <td>${esc(tk.type || 'Tâche')}</td>
        <td>${esc(memberName(state, tk.assigneeId))}</td>
        <td>${statusBadge(tk.status)}</td>
        <td class="cell-actions">
          ${canAccess(state, 'planning', 'edit') && tk.status !== 'Terminée' ? `<button type="button" class="text-button" data-done-task="${esc(tk.id)}">${icon('check', 13)} Terminer</button>` : ''}
          ${canAccess(state, 'planning', 'delete') ? `<button type="button" class="icon-button" data-del-task="${esc(tk.id)}">${icon('trash', 14)}</button>` : ''}
        </td>
      </tr>`
    );

    const monthGroups = {};
    if (viewMode === 'month') {
      state.tasks.forEach((tk) => {
        const key = (tk.date || 'Sans date').slice(0, 7);
        monthGroups[key] = monthGroups[key] || [];
        monthGroups[key].push(tk);
      });
    }

    const mainBody =
      viewMode === 'month'
        ? Object.keys(monthGroups).length
          ? `<div class="month-grid">${Object.entries(monthGroups)
              .sort()
              .map(
                ([m, list]) => `
                <section class="panel-soft">
                  <h3>${esc(m)}</h3>
                  ${list.map((tk) => `<div class="mini-row"><span><strong>${esc(formatDate(tk.date))}</strong> · ${esc(tk.title)}</span>${statusBadge(tk.status)}</div>`).join('')}
                </section>`
              )
              .join('')}</div>`
          : '<p class="muted-copy">Aucune tâche planifiée.</p>'
        : dataTable(['Tâche', 'Chantier', 'Date', 'Type', 'Responsable', 'Statut', ''], rows, 'Aucune tâche sur cette période.');

    container.innerHTML = `
      ${pageShell(
        'ORGANISATION TERRAIN',
        'Planning & Équipe',
        'Tâches, interventions, affectations et saisie des heures travaillées.',
        `${canAccess(state, 'planning', 'create') ? `<button type="button" class="button button-secondary" id="logTimeBtn">${icon('clock', 14)} Saisir des heures</button>
         <button type="button" class="button button-primary" id="newTaskBtn">${icon('plus', 15)} Ajouter une tâche</button>` : ''}`
      )}
      <div class="module-toolbar">
        <div class="view-switch">
          <button type="button" class="${viewMode === 'day' ? 'is-selected' : ''}" data-plan-mode="day">Jour</button>
          <button type="button" class="${viewMode === 'week' ? 'is-selected' : ''}" data-plan-mode="week">Semaine</button>
          <button type="button" class="${viewMode === 'month' ? 'is-selected' : ''}" data-plan-mode="month">Mois</button>
          <button type="button" class="${viewMode === 'list' ? 'is-selected' : ''}" data-plan-mode="list">Liste complète</button>
        </div>
        ${canAccess(state, 'settings', 'admin') ? `<button type="button" class="button button-secondary" id="inviteMemberBtn">${icon('contacts', 14)} Inviter un collaborateur</button>` : ''}
      </div>
      ${panel('Interventions & tâches', `Vue : ${viewMode}`, mainBody)}
      ${panel(
        'Équipe de l’entreprise',
        'Chaque collaborateur dispose de son propre compte personnel.',
        `<div class="team-grid">${state.members
          .map((m) => {
            const h = state.timeEntries.filter((te) => te.memberId === m.id).reduce((s, te) => s + Number(te.hours || 0), 0);
            const tCount = state.tasks.filter((tk) => tk.assigneeId === m.id && tk.status !== 'Terminée').length;
            return `<div class="team-person">
              <span class="user-avatar">${esc(initials(m.name))}</span>
              <strong>${esc(m.name)}</strong>
              <small>${esc(ROLE_LABELS[m.role] || m.role)} · ${esc(m.email)}</small>
              <small>${tCount} tâche(s) active(s) · ${h} h · ${esc(formatMoney(m.hourlyRate))}/h</small>
            </div>`;
          })
          .join('')}</div>`
      )}
    `;

    container.querySelectorAll('[data-plan-mode]').forEach((b) => {
      b.addEventListener('click', () => {
        viewMode = b.dataset.planMode;
        draw();
      });
    });
    container.querySelector('#newTaskBtn')?.addEventListener('click', () => openTaskModal(draw));
    container.querySelector('#logTimeBtn')?.addEventListener('click', () => openTimeModal(draw));
    container.querySelector('#inviteMemberBtn')?.addEventListener('click', () => openInviteModal(draw));

    container.querySelectorAll('[data-done-task]').forEach((b) => {
      b.addEventListener('click', async () => {
        await saveTask({ id: b.dataset.doneTask, status: 'Terminée' });
        showToast('Tâche terminée.');
        draw();
      });
    });
    container.querySelectorAll('[data-del-task]').forEach((b) => {
      b.addEventListener('click', () => {
        confirmDialog({
          title: 'Supprimer cette tâche ?',
          message: 'La tâche sera retirée du planning.',
          confirmLabel: 'Supprimer',
          danger: true,
          onConfirm: async () => {
            await deleteTask(b.dataset.delTask);
            showToast('Tâche supprimée.');
            draw();
          },
        });
      });
    });
  };

  draw();
}

export function openTaskModal(onSaved) {
  const state = getState();
  openModal({
    eyebrow: 'NOUVELLE TÂCHE',
    title: 'Ajouter une tâche ou intervention',
    bodyHtml: `
      <form id="taskForm" class="laz-form-grid">
        <label class="laz-field laz-field-full"><span>Intitulé *</span><input name="title" required></label>
        <label class="laz-field"><span>Chantier</span>
          <select name="projectId"><option value="">Général</option>${state.projects.map((p) => `<option value="${esc(p.id)}">${esc(p.name)}</option>`).join('')}</select>
        </label>
        <label class="laz-field"><span>Responsable</span>
          <select name="assigneeId">${state.members.map((m) => `<option value="${esc(m.id)}">${esc(m.name)}</option>`).join('')}</select>
        </label>
        <label class="laz-field"><span>Date *</span><input name="date" type="date" required value="${new Date().toISOString().slice(0, 10)}"></label>
        <label class="laz-field"><span>Type</span>
          <select name="type"><option>Tâche</option><option>Intervention</option><option>Livraison</option><option>Rendez-vous</option><option>Relance</option></select>
        </label>
        <label class="laz-field"><span>Priorité</span>
          <select name="priority"><option value="medium">Normale</option><option value="high">Haute</option><option value="low">Basse</option></select>
        </label>
        <label class="laz-field"><span>Statut</span>
          <select name="status"><option>À faire</option><option>Planifiée</option><option>En cours</option><option>Terminée</option></select>
        </label>
        <label class="laz-field laz-field-full"><span>Notes</span><textarea name="notes" rows="2"></textarea></label>
        <div class="form-actions laz-field-full">
          <button type="button" class="button button-secondary" data-modal-close>Annuler</button>
          <button type="submit" class="button button-primary">Ajouter</button>
        </div>
      </form>
    `,
    onMount: (modal) => {
      modal.querySelector('#taskForm')?.addEventListener('submit', async (e) => {
        e.preventDefault();
        const d = Object.fromEntries(new FormData(e.currentTarget));
        d.projectId = d.projectId || null;
        await saveTask(d);
        closeModal();
        showToast('Tâche ajoutée.');
        onSaved?.();
      });
    },
  });
}

function openTimeModal(onSaved) {
  const state = getState();
  openModal({
    eyebrow: 'TEMPS DE TRAVAIL',
    title: 'Enregistrer des heures',
    bodyHtml: `
      <form id="timeForm" class="laz-form-grid">
        <label class="laz-field"><span>Chantier *</span>
          <select name="projectId" required>${state.projects.map((p) => `<option value="${esc(p.id)}">${esc(p.name)}</option>`).join('')}</select>
        </label>
        <label class="laz-field"><span>Collaborateur</span>
          <select name="memberId">${state.members.map((m) => `<option value="${esc(m.id)}">${esc(m.name)}</option>`).join('')}</select>
        </label>
        <label class="laz-field"><span>Heures *</span><input name="hours" type="number" step="0.5" min="0.5" required></label>
        <label class="laz-field"><span>Date</span><input name="date" type="date" value="${new Date().toISOString().slice(0, 10)}"></label>
        <label class="laz-field laz-field-full"><span>Travaux réalisés</span><input name="note" placeholder="Ex. Tirage câbles zone A"></label>
        <div class="form-actions laz-field-full">
          <button type="button" class="button button-secondary" data-modal-close>Annuler</button>
          <button type="submit" class="button button-primary">Enregistrer</button>
        </div>
      </form>
    `,
    onMount: (modal) => {
      modal.querySelector('#timeForm')?.addEventListener('submit', async (e) => {
        e.preventDefault();
        await saveTimeEntry(Object.fromEntries(new FormData(e.currentTarget)));
        closeModal();
        showToast('Heures enregistrées.');
        onSaved?.();
      });
    },
  });
}

function openInviteModal(onSaved) {
  openModal({
    eyebrow: 'ÉQUIPE',
    title: 'Inviter un collaborateur',
    size: 'sm',
    bodyHtml: `
      <form id="inviteForm" class="laz-form-stack">
        <label class="laz-field"><span>Nom complet *</span><input name="name" required></label>
        <label class="laz-field"><span>E-mail professionnel *</span><input name="email" type="email" required></label>
        <label class="laz-field"><span>Rôle</span>
          <select name="role">
            <option value="member">Collaborateur</option>
            <option value="manager">Responsable chantier</option>
            <option value="admin">Administrateur</option>
          </select>
        </label>
        <label class="laz-field"><span>Taux horaire coût interne</span><input name="hourlyRate" type="number" step="1" min="0" value="40"></label>
        <p class="form-disclaimer">L’envoi réel d’e-mail d’invitation sera déclenché par le backend FastAPI.</p>
        <div class="form-actions">
          <button type="button" class="button button-secondary" data-modal-close>Annuler</button>
          <button type="submit" class="button button-primary">Enregistrer l’invitation</button>
        </div>
      </form>
    `,
    onMount: (modal) => {
      modal.querySelector('#inviteForm')?.addEventListener('submit', async (e) => {
        e.preventDefault();
        await inviteMember(Object.fromEntries(new FormData(e.currentTarget)));
        closeModal();
        showToast('Invitation enregistrée.');
        onSaved?.();
      });
    },
  });
}
