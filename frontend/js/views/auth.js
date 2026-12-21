/**
 * Écran d'authentification BâtiSwift Laz (relié au backend FastAPI /api/v1/auth/*)
 * Honnêteté SSO : n'invente pas de SSO fictif si l'écosystème BâtiSwift n'est pas configuré.
 */

import { esc } from '../core/security.js';
import { icon } from '../core/icons.js';
import { api, checkApiHealth, getApiStatus, setAccessToken } from '../core/api.js';
import { getState, hydrateRemoteWorkspace } from '../core/store.js';
import { openModal, closeModal, showToast } from '../core/ui.js';

export function openAuthModal(onAuthenticated) {
  const apiStatus = getApiStatus();
  const state = getState();

  const completeAuthentication = async (result, message) => {
    setAccessToken(result.access_token);
    closeModal();
    showToast(message);
    await checkApiHealth();
    const hydration = await hydrateRemoteWorkspace();
    const errorCount = Object.keys(hydration.errors || {}).length;
    if (errorCount > 0) {
      showToast(`Connexion active, mais ${errorCount} module(s) sont en erreur ou utilisent le cache local.`, 'error');
    }
    onAuthenticated?.(result);
  };

  openModal({
    eyebrow: 'COMPTE BÂTISWIFT',
    title: apiStatus.mode === 'fastapi' ? 'Connexion à votre espace' : 'Authentification backend',
    size: 'sm',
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
            <button type="button" class="button button-secondary" data-modal-close>Continuer en aperçu local</button>
          </div>
        `
        : `
          <div class="auth-brand"><img src="/assets/batiswift-logo.svg" alt="" width="36" height="36"><span>BâtiSwift Laz</span></div>
          <div class="view-switch auth-tabs">
            <button type="button" class="is-selected" data-auth-tab="login">Connexion</button>
            <button type="button" data-auth-tab="register">Créer un espace</button>
          </div>
          <form id="authLoginForm" class="laz-form-stack">
            <label class="laz-field"><span>E-mail</span><input name="email" type="email" required autocomplete="email"></label>
            <label class="laz-field"><span>Mot de passe</span><input name="password" type="password" required autocomplete="current-password"></label>
            <div class="auth-error" id="authError" hidden></div>
            <div class="form-actions">
              <button type="button" class="button button-secondary" data-modal-close>Annuler</button>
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
              <button type="button" class="button button-secondary" data-modal-close>Annuler</button>
              <button type="submit" class="button button-primary">Créer mon espace</button>
            </div>
          </form>
          <p class="form-disclaimer">Le jeton d’accès est conservé uniquement en mémoire (jamais dans localStorage). Session actuelle : ${esc(state.session?.name || 'invité')}.</p>
        `,
    onMount: (modal) => {
      if (apiStatus.mode !== 'fastapi') return;
      const loginForm = modal.querySelector('#authLoginForm');
      const regForm = modal.querySelector('#authRegisterForm');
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
          await completeAuthentication(res, 'Connexion réussie.');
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
