/**
 * Composant réutilisable : Collaboration contextuelle
 * Fils de commentaires liés à un chantier, un devis ou une tâche, @mentions,
 * transformation d'un message en tâche.
 */

import { esc, initials } from '../core/security.js';
import { formatRelativeTime } from '../core/i18n.js';
import { icon } from '../core/icons.js';
import { getState, addComment, convertCommentToTask, canAccess } from '../core/store.js';
import { showToast } from '../core/ui.js';

export function renderCommentThread(container, entityType, entityId, onUpdated) {
  const draw = () => {
    const state = getState();
    const list = state.comments.filter((c) => c.entityType === entityType && c.entityId === entityId);
    const roots = list.filter((c) => !c.parentId);
    const canComment = canAccess(state, 'collaboration', 'create');
    const canCreateTask = canAccess(state, 'planning', 'create');

    const renderBody = (txt) =>
      esc(txt).replace(/@([\wÀ-ÿ]+)/g, '<span class="laz-mention">@$1</span>');

    container.innerHTML = `
      <div class="comment-thread">
        ${
          roots.length
            ? roots
                .map((c) => {
                  const replies = list.filter((r) => r.parentId === c.id);
                  return `
              <article class="comment-card">
                <span class="activity-avatar avatar-purple">${esc(initials(c.authorName))}</span>
                <div class="comment-content">
                  <div class="comment-meta">
                    <strong>${esc(c.authorName)}</strong>
                    <small>${esc(formatRelativeTime(c.createdAt))}</small>
                  </div>
                  <p>${renderBody(c.body)}</p>
                  <div class="comment-actions">
                    ${canComment ? `<button type="button" class="text-button" data-reply-to="${esc(c.id)}">Répondre</button>` : ''}
                    ${canCreateTask ? `<button type="button" class="text-button" data-to-task="${esc(c.id)}">${icon('check', 12)} Créer une tâche</button>` : ''}
                  </div>
                  ${
                    replies.length
                      ? `<div class="comment-replies">${replies
                          .map(
                            (r) => `
                        <div class="comment-reply">
                          <strong>${esc(r.authorName)}</strong> <small>${esc(formatRelativeTime(r.createdAt))}</small>
                          <p>${renderBody(r.body)}</p>
                        </div>`
                          )
                          .join('')}</div>`
                      : ''
                  }
                </div>
              </article>`;
                })
                .join('')
            : `<p class="muted-copy">Aucun commentaire pour le moment. Utilisez @nom pour mentionner un collaborateur.</p>`
        }

        ${canComment ? `<form class="comment-form" id="commentForm">
          <input type="hidden" name="parentId" value="">
          <div class="comment-reply-hint" id="replyHint" hidden>
            <span>Réponse à un commentaire</span>
            <button type="button" class="text-button" id="cancelReply">Annuler</button>
          </div>
          <textarea name="body" rows="2" required placeholder="Ajouter un commentaire, signaler un point chantier, @mentionner un collègue…"></textarea>
          <div class="form-actions">
            <button type="submit" class="button button-primary">${icon('message', 14)} Publier</button>
          </div>
        </form>` : ''}
      </div>
    `;

    const form = container.querySelector('#commentForm');
    const parentInput = form?.querySelector('[name="parentId"]');
    const replyHint = form?.querySelector('#replyHint');

    container.querySelectorAll('[data-reply-to]').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (!form || !parentInput || !replyHint) return;
        parentInput.value = btn.dataset.replyTo;
        replyHint.hidden = false;
        form.querySelector('textarea').focus();
      });
    });
    container.querySelector('#cancelReply')?.addEventListener('click', () => {
      if (!parentInput) return;
      parentInput.value = '';
      replyHint.hidden = true;
    });
    container.querySelectorAll('[data-to-task]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        await convertCommentToTask(btn.dataset.toTask);
        showToast('Commentaire transformé en tâche.');
        onUpdated?.();
      });
    });

    form?.addEventListener('submit', async (e) => {
      e.preventDefault();
      const body = form.querySelector('textarea').value.trim();
      if (!body) return;
      await addComment({
        entityType,
        entityId,
        body,
        parentId: parentInput?.value || null,
      });
      showToast('Commentaire publié.');
      draw();
      onUpdated?.();
    });
  };

  draw();
}
