import assert from 'node:assert/strict';
import { api, checkApiHealth, setAccessToken, setApiBaseUrl } from '../frontend/js/core/api.js';
import { canAccess, createEmptyState, getState, getSyncQueue, resetWorkspace, saveContact, saveDocument } from '../frontend/js/core/store.js';

const testToken = `test-${Date.now()}`;

const accessState = createEmptyState();
accessState.session.authenticated = true;
assert.equal(canAccess(accessState, 'contacts', 'view'), true);
accessState.session.subscription = { registryStatus: 'available', lazActive: false };
assert.equal(canAccess(accessState, 'contacts', 'view'), true);
assert.equal(canAccess(accessState, 'contacts', 'create'), false);
accessState.session.subscription = { registryStatus: 'unavailable', lazActive: false };
assert.equal(canAccess(accessState, 'contacts', 'create'), true);
accessState.session.subscription = { registryStatus: 'available', lazActive: true };
assert.equal(canAccess(accessState, 'contacts', 'create'), true);

const jsonResponse = (body, status = 200) => new Response(JSON.stringify(body), {
  status,
  headers: { 'Content-Type': 'application/json' },
});

let contactPayload;
let failNetwork = false;
globalThis.fetch = async (url, options = {}) => {
  const target = String(url);
  if (target.endsWith('/health')) return jsonResponse({ status: 'ok' });
  if (target.endsWith('/api/v1/contacts') && options.method === 'POST') {
    if (failNetwork) throw new TypeError('Network unavailable');
    contactPayload = JSON.parse(options.body);
    return jsonResponse({
      id: 'cnt_server',
      company_id: 'cmp_server',
      ...contactPayload,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
    }, 201);
  }
  if (target.endsWith('/api/v1/contacts/cnt_server') && options.method === 'PATCH') {
    contactPayload = JSON.parse(options.body);
    return jsonResponse({
      id: 'cnt_server',
      company_id: 'cmp_server',
      ...contactPayload,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-02T00:00:00Z',
    });
  }
  if (target.endsWith('/api/v1/documents/upload') && options.method === 'POST') {
    assert.ok(options.body instanceof FormData);
    return jsonResponse({
      id: 'doc_server',
      name: 'Plan.txt',
      doc_type: 'Document',
      source: 'upload',
      uploaded_by_id: 'usr_owner',
      size_bytes: 4,
      links: [],
      created_at: '2026-01-01T00:00:00Z',
    }, 201);
  }
  if (target.endsWith('/api/v1/documents/doc_server/download')) {
    assert.equal(options.headers.Authorization, `Bearer ${testToken}`);
    return new Response('plan', { status: 200, headers: { 'Content-Type': 'text/plain' } });
  }
  throw new Error(`Unexpected request: ${options.method || 'GET'} ${target}`);
};

setApiBaseUrl('http://laz-test.local');
setAccessToken(testToken);
await checkApiHealth();
await resetWorkspace('empty');

const created = await saveContact({ name: 'Client REST', company: 'Acme', type: 'client' });
assert.equal(created.id, 'cnt_server');
assert.equal(getState().contacts[0].id, 'cnt_server');
assert.equal(contactPayload.company_name, 'Acme');
assert.equal(getSyncQueue().length, 0);

const updated = await saveContact({ id: 'cnt_server', name: 'Client modifié', company: 'Acme', type: 'client' });
assert.equal(updated.name, 'Client modifié');
assert.equal(getState().contacts[0].name, 'Client modifié');
assert.equal(contactPayload.name, 'Client modifié');

failNetwork = true;
const offline = await saveContact({ name: 'Client hors ligne', company: 'Acme', type: 'client' });
assert.notEqual(offline.id, 'cnt_server');
assert.equal(getSyncQueue().length, 1);
assert.equal(getState().meta.dataSource, 'local-pending');

failNetwork = false;
const file = new Blob(['plan'], { type: 'text/plain' });
file.name = 'Plan.txt';
const uploaded = await saveDocument({ name: 'Plan.txt', type: 'Document', source: 'local', file, links: [] });
assert.equal(uploaded.id, 'doc_server');
assert.equal(getState().documents[0].id, 'doc_server');
const downloaded = await api.documents.download('doc_server');
assert.equal(await downloaded.text(), 'plan');

console.log('Tests du store FastAPI : CRUD, réconciliation ID, file réseau et documents OK.');
