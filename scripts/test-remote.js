import assert from 'node:assert/strict';
import {
  mapCompany,
  mapContact,
  mapDocument,
  mapInvoice,
  mapMember,
  mapProject,
  mapSession,
  fetchRemoteWorkspace,
  applyRemoteMutation,
  isRemoteMutationSupported,
} from '../frontend/js/core/remote.js';
import { api } from '../frontend/js/core/api.js';

const contact = mapContact({
  id: 'cnt_1',
  name: 'Client Test',
  company_name: 'Entreprise Test',
  contact_type: 'client',
  email: 'client@example.com',
});
assert.equal(contact.company, 'Entreprise Test');
assert.equal(contact.type, 'client');

const member = mapMember({
  id: 'membership_1',
  user_id: 'user_1',
  full_name: 'Utilisateur Test',
  role: 'manager',
  hourly_rate: '42.50',
  is_active: true,
});
assert.equal(member.id, 'user_1');
assert.equal(member.membershipId, 'membership_1');
assert.equal(member.hourlyRate, 42.5);

const project = mapProject(
  {
    id: 'prj_1',
    name: 'Chantier Test',
    project_type: 'Rénovation',
    client_id: 'cnt_1',
    manager_id: 'user_1',
    member_ids: ['user_1', 'user_2'],
    restrict_access: true,
    budget: { planned_revenue: '1000.00', planned_hours: '10.00' },
  },
  [{ status: 'En cours', changed_by: 'Utilisateur Test', created_at: '2026-01-01T00:00:00Z' }],
);
assert.equal(project.clientId, 'cnt_1');
assert.deepEqual(project.assignedMemberIds, ['user_1', 'user_2']);
assert.equal(project.budget.plannedRevenue, 1000);
assert.equal(project.budget.plannedHours, 10);
assert.equal(project.statusHistory[0].by, 'Utilisateur Test');

const invoice = mapInvoice({
  id: 'inv_1',
  reference: 'FAC-1',
  invoice_type: 'standard',
  status: 'Partielle',
  issued_at: '2026-01-01',
  due_date: '2026-01-31',
  lines: [{ id: 'line_1', description: 'Prestation', qty: '2.000', unit_price: '125.50' }],
});
assert.equal(invoice.status, 'Partiellement payée');
assert.equal(invoice.issuedAt, '2026-01-01');
assert.equal(invoice.lines[0].unitPrice, 125.5);
assert.equal(invoice.lines[0].qty, 2);

const document = mapDocument(
  {
    id: 'doc_1',
    name: 'Plan.pdf',
    doc_type: 'Plan',
    source: 'upload',
    uploaded_by_id: 'user_1',
    size_bytes: 2048,
    links: [{ entity_type: 'project', entity_id: 'prj_1' }],
  },
  [member],
);
assert.equal(document.source, 'local');
assert.equal(document.uploadedBy, 'Utilisateur Test');
assert.equal(document.sizeLabel, '2048 octets');
assert.deepEqual(document.links, [{ entityType: 'project', entityId: 'prj_1' }]);

const session = mapSession({
  user: { id: 'user_1', full_name: 'Utilisateur Test', email: 'user@example.com' },
  active_membership: { company_id: 'cmp_1', role: 'owner' },
  memberships: [],
  subscription: {
    status: 'active',
    registry_status: 'available',
    plan: 'pro_equipe',
    mode: 'team',
    laz_active: true,
    pro_active: true,
    max_users: 10,
    current_period_end: '2026-12-31T23:59:59Z',
    cancel_at_period_end: false,
    entitlement_sources: [{
      source_type: 'team',
      plan_code: 'pro_equipe',
      team_name: 'Entreprise Test',
      role: 'member',
    }],
  },
});
assert.equal(session.userId, 'user_1');
assert.equal(session.companyId, 'cmp_1');
assert.equal(session.authenticated, true);
assert.deepEqual(session.subscription, {
  status: 'active',
  registryStatus: 'available',
  plan: 'pro_equipe',
  mode: 'team',
  lazActive: true,
  proActive: true,
  maxUsers: 10,
  currentPeriodEnd: '2026-12-31T23:59:59Z',
  cancelAtPeriodEnd: false,
  source: '',
  entitlementSources: [{
    type: 'team',
    plan: 'pro_equipe',
    teamName: 'Entreprise Test',
    role: 'member',
  }],
});

const company = mapCompany({
  id: 'cmp_1',
  name: 'Entreprise Test',
  language: 'fr',
  currency: 'EUR',
  doc_template: { accent: '#2C1B38', footer: 'Mentions' },
});
assert.equal(company.prefs.currency, 'EUR');
assert.equal(company.docTemplate.accentColor, '#2C1B38');
assert.equal(company.docTemplate.footerNote, 'Mentions');

// Les mutations sont testées avec un client API simulé : aucun serveur ni donnée réelle.
api.contacts.create = async (data) => ({ id: 'cnt_server', ...data });
const createdContact = await applyRemoteMutation({
  entityType: 'contact',
  action: 'create',
  entityId: 'cnt_local',
  payload: { name: 'Client REST', company: 'Entreprise REST', type: 'client' },
});
assert.equal(createdContact.entity.id, 'cnt_server');
assert.equal(createdContact.entity.company, 'Entreprise REST');

let quotePayload;
api.quotes.create = async (data) => {
  quotePayload = data;
  return { id: 'quo_server', reference: 'DEV-SERVER', object: data.object, lines: [] };
};
const createdQuote = await applyRemoteMutation({
  entityType: 'quote',
  action: 'create',
  entityId: 'quo_local',
  payload: { object: 'Travaux REST', lines: [{ description: 'Pose', qty: 2, unitPrice: 12.5 }] },
});
assert.equal(createdQuote.entity.id, 'quo_server');
assert.equal(quotePayload.reference, undefined);
assert.equal(quotePayload.lines[0].unit_price, 12.5);

let projectPayload;
api.projects.history = async () => [];
api.projects.create = async (data) => {
  projectPayload = data;
  return { id: 'prj_server', ...data, member_ids: [] };
};
const createdProject = await applyRemoteMutation({
  entityType: 'project',
  action: 'create',
  entityId: 'prj_local',
  payload: { name: 'Chantier REST', budget: { plannedRevenue: 1000 } },
});
assert.equal(createdProject.entity.id, 'prj_server');
assert.equal(projectPayload.budget.planned_revenue, 1000);

api.payments.create = async (data) => ({ id: 'pay_server', ...data });
api.invoices.get = async () => ({ id: 'inv_1', reference: 'FAC-1', status: 'Partielle', lines: [] });
const createdPayment = await applyRemoteMutation({
  entityType: 'payment',
  action: 'create',
  entityId: 'pay_local',
  payload: { invoiceId: 'inv_1', date: '2026-01-15', amount: 50 },
});
assert.equal(createdPayment.entity.id, 'pay_server');
assert.equal(createdPayment.invoice.status, 'Partiellement payée');

assert.equal(isRemoteMutationSupported({ entityType: 'document', action: 'create', payload: { source: 'local' } }), false);
assert.equal(isRemoteMutationSupported({ entityType: 'document', action: 'create', payload: { source: 'external' } }), true);

console.log('Tests d’adaptation FastAPI : 12 groupes OK.');
