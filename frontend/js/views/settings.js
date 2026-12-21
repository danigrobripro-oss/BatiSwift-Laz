/**
 * Vue : Paramètres & administration complète
 * Onglets : Entreprise, Équipe & RBAC, Préférences internationales, Modèles documents,
 *           Backend & sécurité, Hors ligne & sync, Abonnement Laz, Journal d'audit.
 */

import { esc } from '../core/security.js';
import {
  SUPPORTED_LOCALES,
  SUPPORTED_CURRENCIES,
  SUPPORTED_TIMEZONES,
  SUPPORTED_UNITS,
  formatRelativeTime,
} from '../core/i18n.js';
import { icon } from '../core/icons.js';
import { getApiStatus, setApiBaseUrl, checkApiHealth } from '../core/api.js';
import {
  getState,
  getSyncQueue,
  updateCompany,
  updateRolePermission,
  PERMISSION_MODULES,
  ROLE_LABELS,
  switchPreviewRole,
  resetWorkspace,
  syncPendingOperations,
  resolveConflict,
} from '../core/store.js';
import { pageShell, panel, dataTable, statusBadge, confirmDialog, showToast } from '../core/ui.js';
import { openAuthModal } from './auth.js';

export function renderSettings(container, { onLocaleChanged, onRoleChanged }) {
  let tab = 'company';

  const tabs = [
    { id: 'company', label: 'Entreprise' },
    { id: 'rbac', label: 'Rôles & permissions' },
    { id: 'i18n', label: 'International' },
    { id: 'templates', label: 'Modèles documents' },
    { id: 'backend', label: 'Backend & sécurité' },
    { id: 'sync', label: 'Sync & hors ligne' },
    { id: 'subscription', label: 'Abonnement Laz' },
    { id: 'audit', label: 'Journal d’audit' },
  ];

  const draw = () => {
    const state = getState();
    const apiStatus = getApiStatus();
    const queue = getSyncQueue();
    let body = '';

    if (tab === 'company') {
      body = panel(
        'Identité de l’entreprise',
        'Ces informations alimentent l’en-tête de vos devis et factures.',
        `<form id="companyForm" class="laz-form-grid">
          <label class="laz-field"><span>Nom de l’entreprise *</span><input name="name" required value="${esc(state.company.name)}"></label>
          <label class="laz-field"><span>Corps de métier</span><input name="trade" value="${esc(state.company.trade || '')}"></label>
          <label class="laz-field"><span>E-mail</span><input name="email" type="email" value="${esc(state.company.email || '')}"></label>
          <label class="laz-field"><span>Téléphone</span><input name="phone" value="${esc(state.company.phone || '')}"></label>
          <label class="laz-field laz-field-full"><span>Adresse</span><input name="address" value="${esc(state.company.address || '')}"></label>
          <label class="laz-field"><span>Identifiant légal / immatriculation</span><input name="registration" value="${esc(state.company.registration || '')}"></label>
          <label class="laz-field"><span>Site web</span><input name="website" value="${esc(state.company.website || '')}"></label>
          <div class="form-actions laz-field-full"><button type="submit" class="button button-primary">Enregistrer</button></div>
        </form>`
      );
    } else if (tab === 'rbac') {
      body = `
        <div class="notice-box">
          <strong>Contrôle d’accès serveur & simulation de profil</strong>
          <p>En production, toutes les permissions ci-dessous sont vérifiées par le backend FastAPI. En mode aperçu, vous pouvez changer de rôle pour tester le filtrage des écrans et chantiers.</p>
        </div>
        ${panel(
          'Tester la vue par rôle (aperçu)',
          'Vérifiez ce que voient un dirigeant, un responsable ou un collaborateur.',
          `<div class="onboarding-actions">${Object.entries(ROLE_LABELS)
            .map(
              ([code, label]) =>
                `<button type="button" class="button ${state.session.role === code ? 'button-primary' : 'button-secondary'}" data-switch-role="${code}">${esc(label)}</button>`
            )
            .join('')}</div>`
        )}
        ${panel(
          'Matrice de permissions (admin / responsable / collaborateur)',
          'Le rôle Propriétaire conserve toujours tous les droits.',
          `<div class="table-wrap"><table class="laz-table">
            <thead><tr><th>Module</th><th>Admin (consulter / créer / suppr.)</th><th>Responsable (consulter / créer)</th><th>Collaborateur (consulter / créer)</th></tr></thead>
            <tbody>${PERMISSION_MODULES.map((mod) => {
              const chk = (role, act) => {
                const on = (state.rolePermissions[role]?.[mod] || []).includes(act);
                return `<label class="inline-chk"><input type="checkbox" data-rbac="${role}:${mod}:${act}" ${on ? 'checked' : ''}> ${act}</label>`;
              };
              return `<tr>
                <td><strong>${esc(mod)}</strong></td>
                <td>${chk('admin', 'view')} ${chk('admin', 'create')} ${chk('admin', 'delete')}</td>
                <td>${chk('manager', 'view')} ${chk('manager', 'create')}</td>
                <td>${chk('member', 'view')} ${chk('member', 'create')}</td>
              </tr>`;
            }).join('')}</tbody>
          </table></div>`
        )}
      `;
    } else if (tab === 'i18n') {
      const p = state.company.prefs;
      body = panel(
        'Préférences internationales',
        'BâtiSwift Laz reste un logiciel unique configurable par entreprise (sans moteur fiscal national).',
        `<form id="i18nForm" class="laz-form-grid">
          <label class="laz-field"><span>Langue d’interface</span>
            <select name="language">${SUPPORTED_LOCALES.map((l) => `<option value="${l.code}" ${p.language === l.code ? 'selected' : ''}>${esc(l.label)}</option>`).join('')}</select>
          </label>
          <label class="laz-field"><span>Devise</span>
            <select name="currency">${SUPPORTED_CURRENCIES.map((c) => `<option value="${c}" ${p.currency === c ? 'selected' : ''}>${c}</option>`).join('')}</select>
          </label>
          <label class="laz-field"><span>Format de date</span>
            <select name="dateFormat">
              <option value="fr-FR" ${p.dateFormat === 'fr-FR' ? 'selected' : ''}>JJ/MM/AAAA (fr-FR)</option>
              <option value="en-GB" ${p.dateFormat === 'en-GB' ? 'selected' : ''}>DD/MM/YYYY (en-GB)</option>
              <option value="en-US" ${p.dateFormat === 'en-US' ? 'selected' : ''}>MM/DD/YYYY (en-US)</option>
              <option value="de-DE" ${p.dateFormat === 'de-DE' ? 'selected' : ''}>DD.MM.YYYY (de-DE)</option>
            </select>
          </label>
          <label class="laz-field"><span>Format numérique</span>
            <select name="numberFormat">
              <option value="fr-FR" ${p.numberFormat === 'fr-FR' ? 'selected' : ''}>1 234,56 (fr-FR)</option>
              <option value="en-US" ${p.numberFormat === 'en-US' ? 'selected' : ''}>1,234.56 (en-US)</option>
              <option value="de-CH" ${p.numberFormat === 'de-CH' ? 'selected' : ''}>1'234.56 (CH)</option>
            </select>
          </label>
          <label class="laz-field"><span>Fuseau horaire</span>
            <select name="timezone">${SUPPORTED_TIMEZONES.map((tz) => `<option value="${tz}" ${p.timezone === tz ? 'selected' : ''}>${tz}</option>`).join('')}</select>
          </label>
          <label class="laz-field"><span>Unités de mesure</span>
            <select name="unitSystem">${SUPPORTED_UNITS.map((u) => `<option value="${u.code}" ${p.unitSystem === u.code ? 'selected' : ''}>${esc(u.label)}</option>`).join('')}</select>
          </label>
          <div class="form-actions laz-field-full"><button type="submit" class="button button-primary">Appliquer les préférences</button></div>
        </form>`
      );
    } else if (tab === 'templates') {
      const tp = state.company.docTemplate;
      body = panel(
        'Modèles de devis & factures',
        'Le symbole officiel BâtiSwift est utilisé dans les documents au format SVG.',
        `<form id="tplForm" class="laz-form-grid">
          <label class="laz-field"><span>Couleur d’accent</span><input name="accentColor" type="color" value="${esc(tp.accentColor || '#2C1B38')}"></label>
          <label class="laz-field"><span>En-tête court</span><input name="headerNote" value="${esc(tp.headerNote || '')}"></label>
          <label class="laz-field laz-field-full"><span>Conditions de paiement</span><input name="paymentTerms" value="${esc(tp.paymentTerms || '')}"></label>
          <label class="laz-field laz-field-full"><span>Mentions & pied de document</span><textarea name="footerNote" rows="3">${esc(tp.footerNote || '')}</textarea></label>
          <div class="form-actions laz-field-full"><button type="submit" class="button button-primary">Enregistrer le modèle</button></div>
        </form>`
      );
    } else if (tab === 'backend') {
      body = `
        ${panel(
          'Connexion au backend Python / FastAPI',
          'Aucun secret ni clé API n’est stocké dans le frontend.',
          `<div class="detail-meta-grid">
            <div><small>Mode actif</small><strong>${apiStatus.mode === 'fastapi' ? 'FastAPI connecté' : 'Aperçu local navigateur'}</strong></div>
            <div><small>URL configurée</small><strong>${esc(apiStatus.baseUrl || 'Aucune')}</strong></div>
            <div><small>Session</small><strong>${apiStatus.authenticated ? 'Authentifiée (jeton en mémoire)' : 'Non authentifiée'}</strong></div>
            <div><small>État santé</small><strong>${esc(apiStatus.message || 'Non vérifié')}</strong></div>
          </div>
          <form id="apiUrlForm" class="laz-form-stack">
            <label class="laz-field"><span>URL du backend FastAPI (ex. http://localhost:8000)</span>
              <input name="apiUrl" type="url" placeholder="http://localhost:8000" value="${esc(apiStatus.baseUrl || '')}">
            </label>
            <div class="form-actions">
              <button type="button" class="button button-secondary" id="openAuthFromSettingsBtn">${icon('shield', 14)} Connexion / compte</button>
              <button type="submit" class="button button-primary">Enregistrer & tester</button>
            </div>
          </form>`
        )}
        ${panel(
          'Gestion des données locales (aperçu)',
          'Partez sur un espace vierge ou chargez explicitement un jeu de données fictives de démonstration.',
          `<div class="onboarding-actions">
            <button type="button" class="button button-secondary" id="resetEmptyBtn">Vider vers un espace vierge</button>
            <button type="button" class="button button-secondary" id="resetDemoBtn">Charger les données fictives de démonstration</button>
          </div>`
        )}
      `;
    } else if (tab === 'sync') {
      body = `
        ${panel(
          'File d’attente hors connexion',
          `${queue.length} opération(s) dans la file de synchronisation REST.`,
          `<div class="form-actions"><button type="button" class="button button-primary" id="syncNowBtn">${icon('sync', 14)} Synchroniser maintenant</button></div>
          ${dataTable(
            ['Type', 'Action', 'ID', 'Horodatage', 'Statut'],
            queue.slice(0, 20).map((op) => `<tr><td>${esc(op.entityType)}</td><td>${esc(op.action)}</td><td>${esc(op.entityId)}</td><td>${esc(formatRelativeTime(op.createdAt))}</td><td>${statusBadge(op.status)}</td></tr>`),
            'Aucune opération en attente.'
          )}`
        )}
        ${panel(
          'Conflits de synchronisation',
          'Aucun écrasement silencieux : chaque conflit demande une décision explicite.',
          state.syncConflicts.length
            ? state.syncConflicts
                .map(
                  (c) => `<div class="alert-card alert-warning"><strong>${esc(c.entityType)} #${esc(c.entityId)}</strong><p>${esc(c.reason || 'Modification concurrente détectée')}</p>
                    <div class="onboarding-actions">
                      <button type="button" class="button button-secondary" data-resolve-conflict="${esc(c.id)}:server">Garder la version serveur</button>
                      <button type="button" class="button button-primary" data-resolve-conflict="${esc(c.id)}:local">Forcer ma version locale</button>
                    </div></div>`
                )
                .join('')
            : '<p class="muted-copy">Aucun conflit détecté.</p>'
        )}
      `;
    } else if (tab === 'subscription') {
      body = panel(
        'Abonnement BâtiSwift Laz',
        'Géré exclusivement dans Laz (indépendant de la marketplace BâtiSwift).',
        `<div class="detail-meta-grid">
          <div><small>Offre</small><strong>${esc(state.company.subscription?.plan || 'Non configuré')}</strong></div>
          <div><small>Statut</small><strong>${esc(state.company.subscription?.status || '—')}</strong></div>
        </div>
        <p class="modal-copy">${esc(state.company.subscription?.note || '')}</p>`
      );
    } else if (tab === 'audit') {
      body = panel(
        'Journal d’audit',
        'Historique des opérations importantes.',
        dataTable(
          ['Action', 'Description', 'Utilisateur', 'Date'],
          state.auditLogs.map((a) => `<tr><td><strong>${esc(a.action)}</strong></td><td>${esc(a.summary)}</td><td>${esc(a.actor)}</td><td>${esc(formatRelativeTime(a.createdAt))}</td></tr>`),
          'Aucune entrée d’audit.'
        )
      );
    }

    container.innerHTML = `
      ${pageShell('ADMINISTRATION', 'Paramètres', 'Espace entreprise, permissions, internationalisation et connexion backend.')}
      <div class="laz-tabs" role="tablist">
        ${tabs.map((tb) => `<button type="button" role="tab" class="laz-tab ${tab === tb.id ? 'is-active' : ''}" data-tab="${tb.id}">${esc(tb.label)}</button>`).join('')}
      </div>
      <div class="laz-tab-panel">${body}</div>
    `;

    container.querySelectorAll('[data-tab]').forEach((b) => {
      b.addEventListener('click', () => {
        tab = b.dataset.tab;
        draw();
      });
    });

    container.querySelector('#companyForm')?.addEventListener('submit', async (e) => {
      e.preventDefault();
      await updateCompany(Object.fromEntries(new FormData(e.currentTarget)));
      showToast('Informations entreprise enregistrées.');
      draw();
    });

    container.querySelectorAll('[data-switch-role]').forEach((b) => {
      b.addEventListener('click', async () => {
        await switchPreviewRole(b.dataset.switchRole);
        onRoleChanged?.();
        showToast(`Vue active : ${ROLE_LABELS[b.dataset.switchRole]}.`);
        draw();
      });
    });

    container.querySelectorAll('[data-rbac]').forEach((chk) => {
      chk.addEventListener('change', async () => {
        const [role, mod, act] = chk.dataset.rbac.split(':');
        await updateRolePermission(role, mod, act, chk.checked);
        showToast('Permission mise à jour.');
      });
    });

    container.querySelector('#i18nForm')?.addEventListener('submit', async (e) => {
      e.preventDefault();
      await updateCompany({ prefs: Object.fromEntries(new FormData(e.currentTarget)) });
      onLocaleChanged?.();
      showToast('Préférences internationales appliquées.');
      draw();
    });

    container.querySelector('#tplForm')?.addEventListener('submit', async (e) => {
      e.preventDefault();
      await updateCompany({ docTemplate: Object.fromEntries(new FormData(e.currentTarget)) });
      showToast('Modèle de document enregistré.');
      draw();
    });

    container.querySelector('#apiUrlForm')?.addEventListener('submit', async (e) => {
      e.preventDefault();
      const val = new FormData(e.currentTarget).get('apiUrl');
      try {
        setApiBaseUrl(val);
        const h = await checkApiHealth();
        showToast(h.reachable ? 'Backend FastAPI joignable.' : `Backend injoignable : ${h.message}`);
        draw();
      } catch (err) {
        showToast(err.message, 'error');
      }
    });

    container.querySelector('#openAuthFromSettingsBtn')?.addEventListener('click', () => openAuthModal(() => draw()));

    container.querySelector('#resetEmptyBtn')?.addEventListener('click', () => {
      confirmDialog({
        title: 'Passer en espace vierge ?',
        message: 'Toutes les données locales de démonstration seront effacées.',
        confirmLabel: 'Vider',
        danger: true,
        onConfirm: async () => {
          await resetWorkspace('empty');
          onLocaleChanged?.();
          showToast('Espace vierge prêt.');
          draw();
        },
      });
    });

    container.querySelector('#resetDemoBtn')?.addEventListener('click', async () => {
      await resetWorkspace('demo');
      onLocaleChanged?.();
      showToast('Jeu d’aperçu rechargé.');
      draw();
    });

    container.querySelector('#syncNowBtn')?.addEventListener('click', async () => {
      const res = await syncPendingOperations();
      showToast(res.reason === 'ok' ? `${res.synced} synchronisée(s), ${res.conflicts} conflit(s).` : res.reason);
      draw();
    });

    container.querySelectorAll('[data-resolve-conflict]').forEach((b) => {
      b.addEventListener('click', async () => {
        const [cid, resolution] = b.dataset.resolveConflict.split(':');
        await resolveConflict(cid, resolution);
        showToast('Conflit résolu.');
        draw();
      });
    });
  };

  draw();
}
