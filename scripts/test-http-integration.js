import assert from 'node:assert/strict';
import { api, checkApiHealth, setAccessToken, setApiBaseUrl } from '../frontend/js/core/api.js';
import { fetchRemoteWorkspace } from '../frontend/js/core/remote.js';
import {
  addComment,
  convertCommentToTask,
  convertQuoteToInvoice,
  convertQuoteToProject,
  getState,
  hydrateRemoteWorkspace,
  recordPurchaseAsExpense,
  resetWorkspace,
  saveContact,
  saveDocument,
  saveExpense,
  saveInvoice,
  savePayment,
  saveProject,
  savePurchase,
  saveQuote,
  saveTask,
  saveTimeEntry,
  updateCompany,
} from '../frontend/js/core/store.js';

const baseUrl = process.env.LAZ_TEST_API_URL || 'http://127.0.0.1:8001';
const stamp = Date.now();
const password = `Test-${stamp}-Password!`;

async function register(label) {
  setAccessToken(null);
  const registration = await api.auth.register({
    full_name: `Test HTTP ${label}`,
    email: `http-${label.toLowerCase()}-${stamp}@gmail.com`,
    password,
    company_name: `Entreprise HTTP ${label}`,
    trade: 'Test isolation',
    language: 'fr',
    currency: 'EUR',
  });
  setAccessToken(registration.access_token);
  await checkApiHealth();
  return registration;
}

async function expectStatus(promise, status) {
  await assert.rejects(promise, (error) => {
    assert.equal(error.status, status, error.message);
    return true;
  });
}

setApiBaseUrl(baseUrl);
const companyA = await register('A');
await resetWorkspace('empty');
await hydrateRemoteWorkspace();

const contact = await saveContact({
  name: 'Client HTTP A',
  company: 'Client HTTP A',
  type: 'client',
  email: `client-a-${stamp}@gmail.com`,
});
const updatedContact = await saveContact({
  id: contact.id,
  name: 'Client HTTP A modifié',
  company: 'Client HTTP A',
  type: 'client',
  email: `client-a-${stamp}@gmail.com`,
});
assert.equal(updatedContact.name, 'Client HTTP A modifié');

const project = await saveProject({
  name: 'Chantier HTTP A',
  clientId: contact.id,
  managerId: companyA.user.id,
  assignedMemberIds: [companyA.user.id],
  budget: { plannedRevenue: 1000, materials: 200 },
});
const updatedProject = await saveProject({ id: project.id, name: 'Chantier HTTP A modifié' });
assert.equal(updatedProject.name, 'Chantier HTTP A modifié');
assert.ok(updatedProject.assignedMemberIds.includes(companyA.user.id));

const quote = await saveQuote({
  clientId: contact.id,
  projectId: project.id,
  object: 'Devis HTTP A',
  lines: [{ description: 'Prestation', qty: 2, unitPrice: 100 }],
});
const updatedQuote = await saveQuote({
  id: quote.id,
  object: 'Devis HTTP A modifié',
  lines: [{ description: 'Prestation', qty: 3, unitPrice: 100 }],
});
assert.equal(updatedQuote.object, 'Devis HTTP A modifié');

const conversionQuote = await saveQuote({
  clientId: contact.id,
  object: 'Devis conversion HTTP A',
  lines: [{ description: 'Travaux supplémentaires', qty: 1, unitPrice: 250 }],
});
const convertedProject = await convertQuoteToProject(conversionQuote.id);
const convertedInvoice = await convertQuoteToInvoice(conversionQuote.id, 'final');
assert.ok(convertedProject.id && convertedInvoice.id);

const invoice = await saveInvoice({
  clientId: contact.id,
  projectId: project.id,
  quoteId: quote.id,
  object: 'Facture HTTP A',
  lines: [{ description: 'Prestation', qty: 2, unitPrice: 100 }],
});
const updatedInvoice = await saveInvoice({ id: invoice.id, object: 'Facture HTTP A modifiée' });
assert.equal(updatedInvoice.object, 'Facture HTTP A modifiée');
await savePayment({ invoiceId: invoice.id, amount: 25, date: '2026-01-15', method: 'Virement' });

const expense = await saveExpense({
  projectId: project.id,
  supplierId: contact.id,
  category: 'materials',
  label: 'Dépense HTTP A',
  amount: 80,
  date: '2026-01-10',
});
const updatedExpense = await saveExpense({ id: expense.id, amount: 90 });
assert.equal(updatedExpense.amount, 90);

const purchase = await savePurchase({
  supplierId: contact.id,
  projectId: project.id,
  description: 'Achat HTTP A',
  qty: 1,
  amount: 60,
  date: '2026-01-11',
});
const firstConversion = await recordPurchaseAsExpense(purchase.id);
const secondConversion = await recordPurchaseAsExpense(purchase.id);
assert.equal(firstConversion.created, true);
assert.equal(secondConversion.created, false);
assert.equal(getState().expenses.filter((item) => item.sourcePurchaseId === purchase.id).length, 1);

const task = await saveTask({
  projectId: project.id,
  assigneeId: companyA.user.id,
  title: 'Tâche HTTP A',
  date: '2026-01-20',
  priority: 'high',
});
const updatedTask = await saveTask({ id: task.id, status: 'Terminée' });
assert.equal(updatedTask.status, 'Terminée');
const timeEntry = await saveTimeEntry({
  projectId: project.id,
  memberId: companyA.user.id,
  hours: 2,
  hourlyRate: 45,
  date: '2026-01-12',
});
const updatedTimeEntry = await api.planning.updateTimeEntry(timeEntry.id, { hours: 3 });
assert.equal(Number(updatedTimeEntry.hours), 3);

const comment = await addComment({ entityType: 'project', entityId: project.id, body: 'Commentaire HTTP A' });
const taskFromComment = await convertCommentToTask(comment.id);
assert.ok(taskFromComment.id);

const externalDocument = await saveDocument({
  name: 'Lien HTTP A',
  type: 'Document',
  source: 'external',
  externalUrl: 'https://example.com/document-http-a.pdf',
  links: [{ entityType: 'project', entityId: project.id }],
});
assert.equal(externalDocument.source, 'external');
const file = new Blob(['document HTTP A'], { type: 'text/plain' });
file.name = 'document-http-a.txt';
const uploadedDocument = await saveDocument({
  name: 'Fichier HTTP A',
  type: 'Document',
  source: 'local',
  file,
  links: [{ entityType: 'project', entityId: project.id }],
});
const downloaded = await api.documents.download(uploadedDocument.id);
assert.equal(await downloaded.text(), 'document HTTP A');

await updateCompany({ trade: 'BTP HTTP A', prefs: { currency: 'EUR' } });
assert.equal(getState().company.trade, 'BTP HTTP A');

const workspace = await fetchRemoteWorkspace();
assert.deepEqual(Object.fromEntries(Object.entries(workspace.errors).filter(([key]) => [
  'me', 'company', 'members', 'roles', 'contacts', 'projects', 'quotes', 'invoices',
  'expenses', 'purchases', 'tasks', 'timeEntries', 'documents', 'comments',
].includes(key))), {});
assert.ok(workspace.data.contacts.some((item) => item.id === contact.id));
assert.ok(workspace.data.projects.some((item) => item.id === project.id));
assert.ok(workspace.data.quotes.some((item) => item.id === quote.id));
assert.ok(workspace.data.invoices.some((item) => item.id === invoice.id));
assert.ok(workspace.data.expenses.some((item) => item.id === expense.id));
assert.ok(workspace.data.purchases.some((item) => item.id === purchase.id));
assert.ok(workspace.data.tasks.some((item) => item.id === task.id));
assert.ok(workspace.data.timeEntries.some((item) => item.id === timeEntry.id));
assert.ok(workspace.data.comments.some((item) => item.id === comment.id));
assert.ok(workspace.data.documents.some((item) => item.id === uploadedDocument.id));

// Renouvellement réel du refresh token avec rotation et révocation de l'ancien couple.
const loginResponse = await fetch(`${baseUrl}/api/v1/auth/login`, {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ email: `http-a-${stamp}@gmail.com`, password }),
});
assert.equal(loginResponse.status, 200);
const loginCookie = loginResponse.headers.get('set-cookie')?.split(';')[0];
assert.ok(loginCookie);
const refreshResponse = await fetch(`${baseUrl}/api/v1/auth/refresh`, {
  method: 'POST',
  headers: { Cookie: loginCookie },
});
assert.equal(refreshResponse.status, 200);
const refreshed = await refreshResponse.json();
assert.ok(refreshed.access_token);
const oldCookieRefresh = await fetch(`${baseUrl}/api/v1/auth/refresh`, {
  method: 'POST',
  headers: { Cookie: loginCookie },
});
assert.equal(oldCookieRefresh.status, 401);

// Isolation réelle entre deux entreprises et refus d'un jeton invalide.
const companyB = await register('B');
const contactB = await api.contacts.create({
  name: 'Contact entreprise B',
  company_name: 'Entreprise B',
  contact_type: 'client',
});
setAccessToken(companyA.access_token);
await expectStatus(api.contacts.get(contactB.id), 404);
const contactsA = await api.contacts.list();
assert.equal(contactsA.some((item) => item.id === contactB.id), false);
setAccessToken(companyB.access_token);
const contactsB = await api.contacts.list();
assert.equal(contactsB.some((item) => item.id === contactB.id), true);
setAccessToken(`jeton-invalide-${Date.now()}`);
await expectStatus(api.contacts.list(), 401);
setAccessToken(companyA.access_token);

console.log('Tests HTTP intégrants OK : authentification, refresh, CRUD, conversions, documents, commentaires, paramètres et isolation.');
