import assert from 'node:assert/strict';
import { api, checkApiHealth, setAccessToken, setApiBaseUrl } from '../frontend/js/core/api.js';
import {
  addDocumentLink,
  deleteContact,
  getState,
  getSyncQueue,
  hydrateRemoteWorkspace,
  resetWorkspace,
  resolveConflict,
  saveContact,
  saveDocument,
  saveExpense,
  saveInvoice,
  saveProject,
  savePurchase,
  saveQuote,
  saveTask,
  saveTimeEntry,
  syncPendingOperations,
  updateCompany,
} from '../frontend/js/core/store.js';

const baseUrl = process.env.LAZ_TEST_API_URL || 'http://127.0.0.1:8001';
const email = `sync-http-${Date.now()}@gmail.com`;
const password = `Test-${Date.now()}-Password!`;

setApiBaseUrl(baseUrl);
const registered = await api.auth.register({
  full_name: 'Test Synchronisation HTTP',
  email,
  password,
  company_name: 'Entreprise Synchronisation HTTP',
  trade: 'Test',
  language: 'fr',
  currency: 'EUR',
});
setAccessToken(registered.access_token);
await checkApiHealth();
await resetWorkspace('empty');
await hydrateRemoteWorkspace();

// Les écritures sont intentionnellement effectuées sans backend joignable.
setApiBaseUrl('http://127.0.0.1:9');
await checkApiHealth();
const contact = await saveContact({ name: 'Client hors ligne HTTP', company: 'Client HTTP', type: 'client' });
const project = await saveProject({
  name: 'Chantier hors ligne HTTP',
  clientId: contact.id,
  managerId: registered.user.id,
  assignedMemberIds: [registered.user.id],
  budget: { plannedRevenue: 1000 },
});
const quote = await saveQuote({
  clientId: contact.id,
  projectId: project.id,
  object: 'Devis hors ligne HTTP',
  lines: [{ description: 'Prestation', qty: 2, unitPrice: 100 }],
});
const invoice = await saveInvoice({
  clientId: contact.id,
  projectId: project.id,
  quoteId: quote.id,
  object: 'Facture hors ligne HTTP',
  lines: [{ description: 'Prestation', qty: 2, unitPrice: 100 }],
});
await saveExpense({
  projectId: project.id,
  supplierId: contact.id,
  category: 'materials',
  label: 'Dépense hors ligne HTTP',
  amount: 40,
  date: '2026-01-10',
});
await savePurchase({
  supplierId: contact.id,
  projectId: project.id,
  description: 'Achat hors ligne HTTP',
  amount: 30,
  date: '2026-01-11',
});
await saveTask({
  projectId: project.id,
  assigneeId: registered.user.id,
  title: 'Tâche hors ligne HTTP',
  date: '2026-01-20',
});
await saveTimeEntry({
  projectId: project.id,
  memberId: registered.user.id,
  hours: 2,
  hourlyRate: 45,
  date: '2026-01-12',
  note: 'Heures hors ligne HTTP',
});
const offlineFile = new Blob(['fichier hors ligne HTTP'], { type: 'text/plain' });
offlineFile.name = 'fichier-hors-ligne-http.txt';
await saveDocument({
  name: 'Document hors ligne HTTP',
  type: 'Document',
  source: 'local',
  file: offlineFile,
  links: [{ entityType: 'project', entityId: project.id }],
});
assert.equal(getSyncQueue().length, 9);
assert.ok(getSyncQueue().find((operation) => operation.entityType === 'document')?.remotePayload?.file);
assert.notEqual(contact.id, project.id);

// Rétablissement de la connexion réelle et reprise de la file ordonnée.
setApiBaseUrl(baseUrl);
setAccessToken(registered.access_token);
await checkApiHealth();
await hydrateRemoteWorkspace();
const result = await syncPendingOperations();
assert.equal(result.reason, 'ok', JSON.stringify(result));
assert.equal(getSyncQueue().length, 0);

const contacts = await api.contacts.list();
const projects = await api.projects.list();
const quotes = await api.quotes.list();
const invoices = await api.invoices.list();
const expenses = await api.finance.expenses();
const purchases = await api.purchases.list();
const tasks = await api.planning.tasks();
const timeEntries = await api.planning.timeEntries();
const documents = await api.documents.list();
const serverContact = contacts.find((item) => item.name === 'Client hors ligne HTTP');
const serverProject = projects.find((item) => item.name === 'Chantier hors ligne HTTP');
const serverQuote = quotes.find((item) => item.object === 'Devis hors ligne HTTP');
const serverInvoice = invoices.find((item) => item.object === 'Facture hors ligne HTTP');
const serverExpense = expenses.find((item) => item.label === 'Dépense hors ligne HTTP');
const serverPurchase = purchases.find((item) => item.description === 'Achat hors ligne HTTP');
const serverTask = tasks.find((item) => item.title === 'Tâche hors ligne HTTP');
const serverTimeEntry = timeEntries.find((item) => item.note === 'Heures hors ligne HTTP');
const serverDocument = documents.find((item) => item.name === 'Document hors ligne HTTP');
assert.ok(serverContact && serverProject && serverQuote && serverInvoice);
assert.ok(serverExpense && serverPurchase && serverTask && serverTimeEntry && serverDocument);
assert.equal(contacts.filter((item) => item.name === 'Client hors ligne HTTP').length, 1);
assert.equal(projects.filter((item) => item.name === 'Chantier hors ligne HTTP').length, 1);
assert.equal(serverProject.client_id, serverContact.id);
assert.equal(serverQuote.client_id, serverContact.id);
assert.equal(serverQuote.project_id, serverProject.id);
assert.equal(serverInvoice.quote_id, serverQuote.id);
assert.equal(serverInvoice.project_id, serverProject.id);
assert.equal(serverExpense.project_id, serverProject.id);
assert.equal(serverExpense.supplier_id, serverContact.id);
assert.equal(serverPurchase.project_id, serverProject.id);
assert.equal(serverPurchase.supplier_id, serverContact.id);
assert.equal(serverTask.project_id, serverProject.id);
assert.equal(serverTimeEntry.project_id, serverProject.id);
assert.ok(serverDocument.links.some((link) => link.entity_id === serverProject.id));
assert.equal(await (await api.documents.download(serverDocument.id)).text(), 'fichier hors ligne HTTP');
assert.equal(getState().contacts.find((item) => item.id === serverContact.id).name, serverContact.name);
assert.equal(getState().quotes.find((item) => item.id === serverQuote.id).projectId, serverProject.id);
assert.ok(invoice.id.startsWith('inv_'));

// Modification hors ligne puis modification distante : le conflit doit être détecté.
setApiBaseUrl('http://127.0.0.1:9');
await checkApiHealth();
await saveContact({ id: serverContact.id, name: 'Client local après conflit', company: 'Client HTTP', type: 'client' });
await saveProject({
  id: serverProject.id,
  name: 'Chantier local après conflit',
  clientId: serverContact.id,
  managerId: registered.user.id,
  assignedMemberIds: [registered.user.id],
  budget: { plannedRevenue: 1200 },
});
assert.equal(getSyncQueue().length, 2);

const remoteUpdate = await fetch(`${baseUrl}/api/v1/contacts/${serverContact.id}`, {
  method: 'PATCH',
  headers: {
    Authorization: `Bearer ${registered.access_token}`,
    'Content-Type': 'application/json',
  },
  body: JSON.stringify({ name: 'Modification distante HTTP' }),
});
assert.equal(remoteUpdate.status, 200);

setApiBaseUrl(baseUrl);
setAccessToken(registered.access_token);
await checkApiHealth();
const conflictResult = await syncPendingOperations();
assert.equal(conflictResult.conflicts, 1, JSON.stringify(conflictResult));
assert.equal(getSyncQueue().length, 2);
const conflict = getState().syncConflicts.find((item) => item.entityType === 'contact');
assert.ok(conflict);
await resolveConflict(conflict.id, 'local');
assert.equal(getSyncQueue().length, 0);

const updatedContacts = await api.contacts.list();
const updatedProjects = await api.projects.list();
assert.equal(updatedContacts.filter((item) => item.id === serverContact.id).length, 1);
assert.equal(updatedContacts.find((item) => item.id === serverContact.id).name, 'Client local après conflit');
assert.equal(updatedProjects.find((item) => item.id === serverProject.id).name, 'Chantier local après conflit');

// Échec d'une création dépendante : la création confirmée ne doit pas être dupliquée.
setApiBaseUrl('http://127.0.0.1:9');
await checkApiHealth();
await saveContact({ name: 'Client reprise après échec', company: 'Client HTTP', type: 'client' });
await saveQuote({
  clientId: getState().contacts[0].id,
  projectId: 'prj_inexistant',
  object: 'Devis reprise après échec',
  lines: [{ description: 'Prestation', qty: 1, unitPrice: 50 }],
});
assert.equal(getSyncQueue().length, 2);
setApiBaseUrl(baseUrl);
setAccessToken(registered.access_token);
await checkApiHealth();
const failedResult = await syncPendingOperations();
assert.equal(failedResult.conflicts, 1, JSON.stringify(failedResult));
assert.equal(getSyncQueue().length, 2);
let retryContacts = await api.contacts.list();
assert.equal(retryContacts.filter((item) => item.name === 'Client reprise après échec').length, 1);
await syncPendingOperations();
retryContacts = await api.contacts.list();
assert.equal(retryContacts.filter((item) => item.name === 'Client reprise après échec').length, 1);

const queuedQuote = getSyncQueue().find((operation) => operation.entityType === 'quote');
queuedQuote.payload.projectId = serverProject.id;
const retryConflict = getState().syncConflicts.find((item) => item.entityType === 'quote');
assert.ok(retryConflict);
await resolveConflict(retryConflict.id, 'local');
assert.equal(getSyncQueue().length, 0);
const retryQuotes = await api.quotes.list();
assert.equal(retryQuotes.filter((item) => item.object === 'Devis reprise après échec').length, 1);
assert.equal(retryQuotes.find((item) => item.object === 'Devis reprise après échec').project_id, serverProject.id);

// Réponse perdue après la création serveur : le rejouement doit réutiliser le résultat idempotent.
const originalFetch = globalThis.fetch;
let loseContactResponse = false;
globalThis.fetch = async (url, options = {}) => {
  const response = await originalFetch(url, options);
  if (loseContactResponse && String(url).endsWith('/api/v1/contacts') && (options.method || 'GET') === 'POST') {
    loseContactResponse = false;
    throw new TypeError('Réponse réseau perdue après création serveur');
  }
  return response;
};
setApiBaseUrl(baseUrl);
setAccessToken(registered.access_token);
await checkApiHealth();
loseContactResponse = true;
const uncertainContact = await saveContact({ name: 'Client réponse perdue HTTP', company: 'Client HTTP', type: 'client' });
assert.ok(uncertainContact.id);
assert.equal(getSyncQueue().length, 1);
globalThis.fetch = originalFetch;
setApiBaseUrl(baseUrl);
setAccessToken(registered.access_token);
await checkApiHealth();
const uncertainResult = await syncPendingOperations();
assert.equal(uncertainResult.reason, 'ok', JSON.stringify(uncertainResult));
const uncertainContacts = await api.contacts.list();
assert.equal(uncertainContacts.filter((item) => item.name === 'Client réponse perdue HTTP').length, 1);
assert.equal(getSyncQueue().length, 0);

// Une hydratation serveur ne doit effacer ni une modification ni une suppression locales.
setApiBaseUrl(baseUrl);
setAccessToken(registered.access_token);
await checkApiHealth();
const hydrationUpdate = await saveContact({ name: 'Contact hydratation cible', company: 'Client HTTP', type: 'client' });
const hydrationDelete = await saveContact({ name: 'Contact suppression hydratation', company: 'Client HTTP', type: 'client' });
setApiBaseUrl('http://127.0.0.1:9');
await checkApiHealth();
await saveContact({ id: hydrationUpdate.id, name: 'Modification locale conservée', company: 'Client HTTP', type: 'client' });
await deleteContact(hydrationDelete.id);
assert.equal(getSyncQueue().length, 2);
setApiBaseUrl(baseUrl);
setAccessToken(registered.access_token);
await checkApiHealth();
await hydrateRemoteWorkspace();
assert.equal(
  getState().contacts.find((item) => item.id === hydrationUpdate.id)?.name,
  'Modification locale conservée',
);
assert.equal(getState().contacts.some((item) => item.id === hydrationDelete.id), false);
const hydrationResult = await syncPendingOperations();
assert.equal(hydrationResult.reason, 'ok', JSON.stringify(hydrationResult));
const hydratedContacts = await api.contacts.list();
assert.equal(hydratedContacts.find((item) => item.id === hydrationUpdate.id).name, 'Modification locale conservée');
assert.equal(hydratedContacts.some((item) => item.id === hydrationDelete.id), false);

// Les paramètres entreprise et les liens de documents sont aussi rejoués après hydratation.
setApiBaseUrl(baseUrl);
setAccessToken(registered.access_token);
await checkApiHealth();
const hydrationDocument = await saveDocument({
  name: 'Document lien hydratation', type: 'Document', source: 'external',
  externalUrl: 'https://example.com/document-hydratation.txt', links: [],
});
setApiBaseUrl('http://127.0.0.1:9');
await checkApiHealth();
await updateCompany({ trade: 'Modification locale entreprise' });
await addDocumentLink(hydrationDocument.id, 'project', serverProject.id);
assert.equal(getSyncQueue().length, 2);
setApiBaseUrl(baseUrl);
setAccessToken(registered.access_token);
await checkApiHealth();
await hydrateRemoteWorkspace();
assert.equal(getState().company.trade, 'Modification locale entreprise');
assert.ok(getState().documents.find((item) => item.id === hydrationDocument.id)?.links
  .some((link) => link.entityType === 'project' && link.entityId === serverProject.id));
const specialResult = await syncPendingOperations();
assert.equal(specialResult.reason, 'ok', JSON.stringify(specialResult));
const specialCompany = await api.company.current();
assert.equal(specialCompany.trade, 'Modification locale entreprise');
const specialDocuments = await api.documents.list();
assert.ok(specialDocuments.find((item) => item.id === hydrationDocument.id)?.links
  .some((link) => link.entity_type === 'project' && link.entity_id === serverProject.id));

console.log(`Synchronisation HTTP dépendante OK : ${result.synced} créations, références, reprise, conflits, idempotence réseau et hydratation locale vérifiés.`);
