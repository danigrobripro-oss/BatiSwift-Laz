import assert from 'node:assert/strict';
import { api, checkApiHealth, setAccessToken, setApiBaseUrl } from '../frontend/js/core/api.js';
import { fetchRemoteWorkspace } from '../frontend/js/core/remote.js';

const baseUrl = process.env.LAZ_TEST_API_URL || 'http://127.0.0.1:8000';
setApiBaseUrl(baseUrl);
const health = await checkApiHealth();
assert.equal(health.reachable, true, `API injoignable : ${health.message}`);

const email = `remote-${Date.now()}@gmail.com`;
const registered = await api.auth.register({
  full_name: 'Test Hydratation',
  email,
  password: `Test-${Date.now()}-Password!`,
  company_name: 'Entreprise Hydratation Test',
  trade: 'Test',
  language: 'fr',
  currency: 'EUR',
});
setAccessToken(registered.access_token);

const { data, errors } = await fetchRemoteWorkspace();
const criticalErrors = Object.fromEntries(
  Object.entries(errors).filter(([key]) => ['me', 'company', 'members', 'roles', 'contacts', 'projects'].includes(key)),
);
assert.deepEqual(criticalErrors, {}, `Erreurs critiques : ${JSON.stringify(criticalErrors)}`);
assert.equal(data.session.userId, registered.user.id);
assert.equal(data.company.name, 'Entreprise Hydratation Test');
for (const key of ['contacts', 'projects', 'quotes', 'invoices', 'payments', 'expenses', 'purchases', 'tasks', 'documents', 'notifications']) {
  assert.deepEqual(data[key], [], `${key} devrait être vide pour le nouvel espace`);
}

console.log(`Test HTTP FastAPI : authentification et hydratation OK (${baseUrl}).`);
if (Object.keys(errors).length > 0) {
  console.log(`Modules non critiques en erreur : ${Object.keys(errors).join(', ')}`);
}
