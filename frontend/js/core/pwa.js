/**
 * BâtiSwift Laz — Intégration PWA & état de connectivité hors ligne
 */

import { icon } from './icons.js';
import { openModal, showToast } from './ui.js';
import { syncPendingOperations, getSyncQueue } from './store.js';

let deferredPrompt = null;
let isInstalled = false;
let isIOS = false;

export function initPWA(onStatusChange) {
  isInstalled =
    window.matchMedia('(display-mode: standalone)').matches ||
    window.navigator.standalone === true;
  isIOS = /iphone|ipad|ipod/.test(window.navigator.userAgent.toLowerCase());

  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('/sw.js').catch(() => {
      // Service worker registration optional in restricted iframe previews
    });
  }

  window.addEventListener('beforeinstallprompt', (e) => {
    e.preventDefault();
    deferredPrompt = e;
    updateInstallButtons();
    onStatusChange?.();
  });

  window.addEventListener('appinstalled', () => {
    isInstalled = true;
    deferredPrompt = null;
    updateInstallButtons();
    showToast('BâtiSwift Laz installé.');
  });

  const refreshOnline = async () => {
    updateOfflineBanner();
    onStatusChange?.();
    if (navigator.onLine && getSyncQueue().length > 0) {
      const res = await syncPendingOperations();
      if (res.synced > 0) {
        showToast(`${res.synced} opération(s) synchronisée(s).`);
      }
    }
  };

  window.addEventListener('online', refreshOnline);
  window.addEventListener('offline', refreshOnline);

  updateInstallButtons();
  updateOfflineBanner();
}

export function getPWAState() {
  return {
    isInstallable: Boolean(deferredPrompt),
    isInstalled,
    isIOS,
    isOnline: navigator.onLine,
  };
}

export async function triggerInstall() {
  if (deferredPrompt) {
    await deferredPrompt.prompt();
    const { outcome } = await deferredPrompt.userChoice;
    if (outcome === 'accepted') {
      isInstalled = true;
      deferredPrompt = null;
      updateInstallButtons();
    }
    return;
  }
  if (isIOS) {
    openModal({
      eyebrow: 'INSTALLATION IOS',
      title: 'Installer sur iPhone / iPad',
      size: 'sm',
      bodyHtml: `
        <ol class="module-list">
          <li>Appuyez sur le bouton <strong>Partager</strong> dans Safari.</li>
          <li>Faites défiler et choisissez <strong>Sur l’écran d’accueil</strong>.</li>
          <li>Validez avec <strong>Ajouter</strong>.</li>
        </ol>
      `,
      footerHtml: `<div class="form-actions"><button type="button" class="button button-primary" data-modal-close>Compris</button></div>`,
    });
  }
}

export function updateInstallButtons() {
  document.querySelectorAll('[data-pwa-install]').forEach((btn) => {
    const show = !isInstalled && (Boolean(deferredPrompt) || isIOS);
    btn.hidden = !show;
  });
}

export function updateOfflineBanner() {
  const banner = document.getElementById('offlineBanner');
  if (!banner) return;
  if (navigator.onLine) {
    banner.hidden = true;
    return;
  }
  banner.hidden = false;
  const queued = getSyncQueue().length;
  banner.innerHTML = `${icon('wifiOff', 14)} <span>Mode hors connexion — données en cache utilisées${queued > 0 ? ` · ${queued} opération(s) en attente de synchronisation` : ''}.</span>`;
}
