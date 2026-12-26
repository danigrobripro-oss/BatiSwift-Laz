/**
 * Écran d'authentification BâtiSwift Laz (relié au backend FastAPI /api/v1/auth/*)
 * Honnêteté SSO : n'invente pas de SSO fictif si l'écosystème BâtiSwift n'est pas configuré.
 *
 * Déconnexion (Tâche 1) :
 * - appelle POST /auth/logout (révocation du refresh token côté serveur) ;
 * - purge le jeton en mémoire et les données locales de la session (store.logoutCurrentSession) ;
 * - si des opérations hors ligne en attente ne peuvent pas être synchronisées, la
 *   déconnexion est bloquée et un choix explicite est imposé (rester connecté /
 *   abandonner en connaissance de cause avec confirmation) — jamais de suppression silencieuse.
 *
 * Mode « required » (Tâche 3) : en production (allow_local_preview=false), l'écran de
 * connexion est forcé au démarrage et ne peut pas être fermé sans se connecter.
 */

import { esc } from '../core/security.js';
import { icon } from '../core/icons.js';
import { api, checkApiHealth, getApiStatus, setAccessToken } from '../core/api.js';
import {
  getState,
  hydrateRemoteWorkspace,
  logoutCurrentSession,
  prepareSessionExit,
  switchSession,
} from '../core/store.js';
import { openModal, closeModal, showToast } from '../core/ui.js';

const SSO_PENDING_LINK_KEY = 'laz.ssoPendingLink';

const SSO_ERROR_MESSAGES = {
  invalid_state: 'La connexion BâtiSwift a expiré. Veuillez réessayer.',
  token_exchange_failed: 'Le serveur d’identité BâtiSwift a refusé la connexion.',
  invalid_id_token: 'La validation de l’identité BâtiSwift a échoué.',
  account_disabled: 'Ce compte est désactivé.',
  account_conflict: 'Ce compte est déjà lié à une autre identité BâtiSwift.',
  oidc_discovery_failed: 'Le service d’authentification BâtiSwift est indisponible. Réessayez plus tard.',
  sso_not_configured: 'La connexion avec BâtiSwift n’est pas configurée sur ce serveur.',
  email_missing: 'Le fournisseur BâtiSwift n’a pas fourni d’e-mail pour ce compte.',
  email_not_verified: 'L’e-mail du compte BâtiSwift n’est pas vérifié. Vérifiez votre e-mail puis réessayez.',
};

/**
 * Gestion du retour du callback SSO (redirection backend vers l'app avec
 * ?sso=success | link_required | no_workspace | error). À appeler au démarrage,
 * APRÈS la réouverture silencieuse de session (cookie de refresh posé par le
 * callback). Les paramètres sont retirés de l'URL immédiatement.
 */
export function consumeSsoRedirect() {
  const params = new URLSearchParams(window.location.search);
  const sso = params.get('sso');
  if (!sso) return;
  const reason = params.get('reason') || '';
  const link = params.get('link') || '';
  params.delete('sso');
  params.delete('reason');
  params.delete('link');
  const query = params.toString();
  window.history.replaceState(null, '', window.location.pathname + (query ? `?${query}` : ''));

  if (sso === 'success') {
    showToast('Connexion avec votre compte BâtiSwift réussie.');
  } else if (sso === 'no_workspace') {
    // Fallback informatif : l'espace entreprise est normalement créé
    // automatiquement à la connexion SSO. Si ce cas subsiste (workspace
    // inactif), inviter à réessayer ou contacter le support.
    showToast(
      'Votre espace entreprise est créé automatiquement à la connexion BâtiSwift. Si vous ne parvenez pas à accéder à votre espace, réessayez la connexion ou contactez le support.',
      'error',
    );
  } else if (sso === 'link_required' && link) {
    // La liaison ne se fait JAMAIS automatiquement : elle sera confirmée
    // explicitement après un login par mot de passe (session Laz authentifiée).
    sessionStorage.setItem(SSO_PENDING_LINK_KEY, link);
    showToast(
      'Pour lier votre compte BâtiSwift, connectez-vous avec votre mot de passe Laz : la liaison vous sera demandée explicitement.',
      'error',
    );
    openAuthModal(() => {});
  } else if (sso === 'error') {
    showToast(SSO_ERROR_MESSAGES[reason] || 'La connexion avec BâtiSwift a échoué.', 'error');
  }
}

/** Confirme la liaison d'identité BâtiSwift après un login par mot de passe. */
async function confirmPendingSsoLink() {
  const token = sessionStorage.getItem(SSO_PENDING_LINK_KEY);
  if (!token) return;
  sessionStorage.removeItem(SSO_PENDING_LINK_KEY);
  try {
    await api.auth.ssoLinkConfirm(token);
    showToast('Identité BâtiSwift liée à votre compte.');
  } catch (err) {
    showToast(err.message || 'La liaison du compte BâtiSwift a échoué.', 'error');
  }
}

function confirmPendingOperations({ message, confirmLabel, danger = false }) {
  // Choix explicite et non fermable : l'utilisateur doit trancher entre rester connecté
  // et confirmer l'abandon/changement. Aucune issue silencieuse n'est possible.
  return new Promise((resolve) => {
    openModal({
      eyebrow: 'CONFIRMATION',
      title: 'Opérations hors ligne en attente',
      size: 'sm',
      dismissible: false,
      bodyHtml: `<p class="modal-copy">${esc(message)}</p>`,
      footerHtml: `
        <div class="form-actions">
          <button type="button" class="button button-secondary" id="pendingStayBtn">Rester connecté</button>
          <button type="button" class="button ${danger ? 'button-danger' : 'button-primary'}" id="pendingConfirmBtn">${esc(confirmLabel)}</button>
        </div>
      `,
      onMount: (modal) => {
        modal.querySelector('#pendingStayBtn')?.addEventListener('click', () => {
          closeModal();
          resolve(false);
        });
        modal.querySelector('#pendingConfirmBtn')?.addEventListener('click', () => {
          closeModal();
          resolve(true);
        });
      },
    });
  });
}

export function openAuthModal(onAuthenticated, { required = false } = {}) {
  const apiStatus = getApiStatus();
  const state = getState();
  const authenticated = Boolean(state.session?.authenticated) || apiStatus.authenticated;

  const completeAuthentication = async (result, message) => {
    const identity = {
      companyId: result.active_membership?.company_id,
      userId: result.user?.id,
      name: result.user?.full_name,
      email: result.user?.email,
      role: result.active_membership?.role,
    };
    // Avant tout changement de session : ne jamais supprimer silencieusement les
    // opérations hors ligne en attente. On tente la synchro avec l'ancienne session
    // (jeton encore en mémoire) ; si impossible, un choix explicite est demandé.
    const check = await prepareSessionExit();
    if (check.pending > 0) {
      const proceed = await confirmPendingOperations({
        message: `${check.pending} opération(s) hors ligne de votre session actuelle n'ont pas pu être synchronisées. Changer de compte maintenant les conserve sur cet appareil, isolées de la nouvelle session, et les synchronisera à la prochaine connexion de cette session.`,
        confirmLabel: 'Changer de compte quand même',
      });
      if (!proceed) return false; // L'utilisateur reste connecté à sa session actuelle.
    }
    setAccessToken(result.access_token);
    closeModal();
    showToast(message);
    await checkApiHealth();
    // Bascule isolée vers la session entreprise:utilisateur réelle : l'état et la file
    // de l'ancienne session restent dans IndexedDB sous leur propre clé.
    if (identity.companyId && identity.userId) {
      await switchSession(identity);
    }
    const hydration = await hydrateRemoteWorkspace();
    const errorCount = Object.keys(hydration.errors || {}).length;
    if (errorCount > 0) {
      showToast(`Connexion active, mais ${errorCount} module(s) sont en erreur ou utilisent le cache local.`, 'error');
    }
    onAuthenticated?.(result);
    return true;
  };

  const doLogout = async () => {
    const result = await logoutCurrentSession();
    if (result.blocked) {
      // Opérations en attente non synchronisables : choix explicite obligatoire.
      const proceed = await confirmPendingOperations({
        danger: true,
        message: `${result.pending} opération(s) hors ligne n'ont pas pu être synchronisées (${result.reason || 'backend injoignable'}). Si vous vous déconnectez maintenant, ces opérations seront supprimées de cet appareil. Les données déjà synchronisées côté serveur sont conservées.`,
        confirmLabel: 'Se déconnecter et abandonner',
      });
      if (!proceed) return; // Rester connecté.
      const forced = await logoutCurrentSession({ abandonPending: true });
      if (forced.ok) {
        closeModal();
        showToast('Déconnexion effectuée (opérations hors ligne abandonnées après confirmation).');
        onAuthenticated?.();
      }
      return;
    }
    if (result.ok) {
      closeModal();
      showToast(
        result.remoteRevoked === false
          ? 'Déconnexion locale effectuée. Serveur injoignable : la session distante restera active jusqu’à une reconnexion en ligne.'
          : 'Déconnexion effectuée.',
      );
      onAuthenticated?.();
    }
  };

  openModal({
    eyebrow: 'COMPTE BÂTISWIFT',
    title: apiStatus.mode === 'fastapi' ? 'Connexion à votre espace' : 'Authentification backend',
    size: 'sm',
    dismissible: !required,
    bodyHtml:
      apiStatus.mode !== 'fastapi'
        ? `
          <div class="auth-brand"><img src="/assets/batiswift-logo.svg" alt="" width="36" height="36"><span>BâtiSwift Laz</span></div>
          <div class="notice-box">
            <strong>Backend FastAPI non connecté</strong>
            <p>La prévisualisation actuelle utilise le stockage local du navigateur. Pour utiliser les comptes utilisateurs réels, l’isolation multi-entreprise et les sessions sécurisées, renseignez l’URL de votre serveur FastAPI dans <strong>Paramètres → Backend &amp; sécurité</strong>.</p>
          </div>
          <p class="modal-copy">L’intégration SSO avec le compte principal BâtiSwift nécessite le contrat d’identité de l’écosystème (non présent dans ce dépôt).</p>
          <div class="form-actions">
            ${required ? '' : '<button type="button" class="button button-secondary" data-modal-close>Continuer en aperçu local</button>'}
          </div>
        `
        : `
          <div class="auth-brand"><img src="/assets/batiswift-logo.svg" alt="" width="36" height="36"><span>BâtiSwift Laz</span></div>
          <div id="authSsoZone" hidden>
            <button type="button" class="button button-primary" id="authSsoBtn">Se connecter avec BâtiSwift</button>
          </div>
          ${authenticated ? `
          <div class="notice-box">
            <strong>Session active : ${esc(state.session?.name || 'Compte')}</strong>
            <p>Connecté à ${esc(state.company?.name || 'votre entreprise')}. La déconnexion révoque la session serveur et purge les données locales de cette session (les données déjà synchronisées côté serveur sont conservées).</p>
            <button type="button" class="button button-secondary" id="authLogoutBtn">${icon('logout', 14)} Se déconnecter</button>
          </div>
          ` : ''}
          <div class="view-switch auth-tabs">
            <button type="button" class="is-selected" data-auth-tab="login">Connexion</button>
            <button type="button" data-auth-tab="register">Créer un espace</button>
          </div>
          <form id="authLoginForm" class="laz-form-stack">
            <label class="laz-field"><span>E-mail</span><input name="email" type="email" required autocomplete="email"></label>
            <label class="laz-field"><span>Mot de passe</span><input name="password" type="password" required autocomplete="current-password"></label>
            <div class="auth-error" id="authError" hidden></div>
            <div class="form-actions">
              ${required ? '' : '<button type="button" class="button button-secondary" data-modal-close>Annuler</button>'}
              <button type="submit" class="button button-primary">${icon('shield', 14)} Se connecter</button>
            </div>
          </form>
          <form id="authRegisterForm" class="laz-form-stack" hidden>
            <label class="laz-field"><span>Nom complet</span><input name="full_name" required></label>
            <label class="laz-field"><span>Nom de l’entreprise</span><input name="company_name" required></label>
            <label class="laz-field"><span>E-mail</span><input name="email" type="email" required></label>
            <label class="laz-field"><span>Mot de passe (8 car. min.)</span><input name="password" type="password" minlength="8" required></label>
            <div class="auth-error" id="authRegError" hidden></div>
            <div class="form-actions">
              ${required ? '' : '<button type="button" class="button button-secondary" data-modal-close>Annuler</button>'}
              <button type="submit" class="button button-primary">Créer mon espace</button>
            </div>
          </form>
          <p class="form-disclaimer">Le jeton d’accès est conservé uniquement en mémoire (jamais dans localStorage). Session actuelle : ${esc(state.session?.name || 'invité')}.</p>
        `,
    onMount: (modal) => {
      modal.querySelector('#authLogoutBtn')?.addEventListener('click', doLogout);
      if (apiStatus.mode !== 'fastapi') return;
      // Bouton SSO visible uniquement si le backend confirme SSO enabled.
      api.auth.ssoStatus()
        .then((status) => {
          const zone = modal.querySelector('#authSsoZone');
          if (zone && status.enabled) zone.hidden = false;
        })
        .catch(() => {});
      modal.querySelector('#authSsoBtn')?.addEventListener('click', () => {
        const { baseUrl } = getApiStatus();
        if (baseUrl) window.location.assign(`${baseUrl}/api/v1/auth/sso/login`);
      });
      const loginForm = modal.querySelector('#authLoginForm');
      const regForm = modal.querySelector('#authRegisterForm');
      // En production, aucune création de compte indépendante : le backend
      // refuse /auth/register et le frontend masque l'onglet « Créer un espace ».
      api.auth.config()
        .then((config) => {
          if (config.allow_local_registration === false) {
            const registerTab = modal.querySelector('[data-auth-tab="register"]');
            if (registerTab) registerTab.hidden = true;
            if (regForm) regForm.hidden = true;
            if (loginForm) loginForm.hidden = false;
          }
        })
        .catch(() => {});
      modal.querySelectorAll('[data-auth-tab]').forEach((btn) => {
        btn.addEventListener('click', () => {
          modal.querySelectorAll('[data-auth-tab]').forEach((b) => b.classList.remove('is-selected'));
          btn.classList.add('is-selected');
          const isLogin = btn.dataset.authTab === 'login';
          loginForm.hidden = !isLogin;
          regForm.hidden = isLogin;
        });
      });

      loginForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        const errBox = modal.querySelector('#authError');
        errBox.hidden = true;
        try {
          const data = Object.fromEntries(new FormData(loginForm));
          const res = await api.auth.login(data);
          const completed = await completeAuthentication(res, 'Connexion réussie.');
          if (completed) await confirmPendingSsoLink();
        } catch (err) {
          errBox.textContent = err.message || 'Identifiants invalides.';
          errBox.hidden = false;
        }
      });

      regForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        const errBox = modal.querySelector('#authRegError');
        errBox.hidden = true;
        try {
          const data = Object.fromEntries(new FormData(regForm));
          const res = await api.auth.register(data);
          await completeAuthentication(res, 'Espace entreprise créé.');
        } catch (err) {
          errBox.textContent = err.message || 'Création impossible.';
          errBox.hidden = false;
        }
      });
    },
  });
}
