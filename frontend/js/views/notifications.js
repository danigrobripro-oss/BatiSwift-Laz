/**
 * Vue : Centre de notifications centralisé
 */

import { esc } from '../core/security.js';
import { formatRelativeTime } from '../core/i18n.js';
import { icon } from '../core/icons.js';
import { getState, markNotificationRead, markAllNotificationsRead } from '../core/store.js';
import { pageShell, panel, showToast } from '../core/ui.js';

export function renderNotifications(container, { navigate }) {
  let filter = 'all';

  const draw = () => {
    const state = getState();
    const list = state.notifications.filter((n) => (filter === 'unread' ? !n.read : true));

    container.innerHTML = `
      ${pageShell(
        'CENTRE DE ALERTES',
        'Notifications',
        'Alertes budget, devis, factures, tâches, achats et mentions.',
        `<button type="button" class="button button-secondary" id="notifMarkAll">Tout marquer comme lu</button>`
      )}
      <div class="module-toolbar">
        <div class="view-switch">
          <button type="button" class="${filter === 'all' ? 'is-selected' : ''}" data-notif-filter="all">Toutes (${state.notifications.length})</button>
          <button type="button" class="${filter === 'unread' ? 'is-selected' : ''}" data-notif-filter="unread">Non lues (${state.notifications.filter((n) => !n.read).length})</button>
        </div>
        ${
          typeof Notification !== 'undefined' && Notification.permission !== 'granted'
            ? `<button type="button" class="button button-secondary" id="enableBrowserNotif">${icon('bell', 14)} Activer les notifications appareil</button>`
            : ''
        }
      </div>
      ${panel(
        'Fil de notifications',
        'Cliquez sur une alerte pour ouvrir l’élément concerné.',
        list.length
          ? `<div class="attention-list">${list
              .map(
                (n) => `
              <button type="button" class="attention-item notification-row-btn ${n.read ? 'is-read' : ''}" data-open-notif="${esc(n.id)}">
                <span class="attention-icon ${n.kind === 'alert' ? 'attention-red' : n.kind === 'quote' ? 'attention-purple' : 'attention-grey'}">${icon(n.kind === 'alert' ? 'alert' : 'bell', 14)}</span>
                <span><strong>${esc(n.title)}</strong><small>${esc(n.body)} · ${esc(formatRelativeTime(n.createdAt))}</small></span>
                <span class="item-arrow">${icon('arrowRight', 14)}</span>
              </button>`
              )
              .join('')}</div>`
          : `<p class="muted-copy">Aucune notification dans cette vue.</p>`
      )}
    `;

    container.querySelector('#notifMarkAll')?.addEventListener('click', async () => {
      await markAllNotificationsRead();
      showToast('Toutes les notifications ont été marquées comme lues.');
      draw();
    });
    container.querySelectorAll('[data-notif-filter]').forEach((b) => {
      b.addEventListener('click', () => {
        filter = b.dataset.notifFilter;
        draw();
      });
    });
    container.querySelectorAll('[data-open-notif]').forEach((b) => {
      b.addEventListener('click', async () => {
        const n = state.notifications.find((x) => x.id === b.dataset.openNotif);
        if (!n) return;
        await markNotificationRead(n.id);
        navigate(n.targetPage || 'dashboard', n.targetId ? { id: n.targetId } : undefined);
      });
    });
    container.querySelector('#enableBrowserNotif')?.addEventListener('click', async () => {
      const perm = await Notification.requestPermission();
      showToast(perm === 'granted' ? 'Notifications appareil activées.' : 'Notifications refusées.');
      draw();
    });
  };

  draw();
}
