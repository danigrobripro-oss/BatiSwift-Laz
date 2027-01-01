/**
 * Adaptation des contrats FastAPI (snake_case) vers le store Laz (camelCase).
 * Les mutations utilisent les endpoints REST dédiés, jamais /sync/push pour les créations.
 */

import { api, withIdempotencyKey } from './api.js';

const number = (value, fallback = 0) => {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
};
const text = (value, fallback = '') => (value === null || value === undefined ? fallback : String(value));
const list = (value) => (Array.isArray(value) ? value : []);

function mapBudget(budget) {
  const value = budget || {};
  return {
    plannedRevenue: number(value.planned_revenue ?? value.plannedRevenue),
    materials: number(value.materials),
    labor: number(value.labor),
    plannedHours: number(value.planned_hours ?? value.plannedHours),
    subcontract: number(value.subcontract),
    other: number(value.other),
  };
}

function mapLine(line, quote = false) {
  return {
    id: text(line.id),
    type: text(line.line_type ?? line.type, quote ? 'service' : 'service'),
    description: text(line.description),
    qty: number(line.qty, 1),
    unit: text(line.unit, 'u'),
    unitPrice: number(line.unit_price ?? line.unitPrice),
    position: number(line.position),
  };
}

function mapPayment(payment) {
  return {
    id: text(payment.id),
    invoiceId: text(payment.invoice_id),
    date: text(payment.paid_date ?? payment.date),
    amount: number(payment.amount),
    method: text(payment.method, 'Virement'),
    reference: text(payment.reference),
    note: text(payment.note),
    createdAt: text(payment.created_at),
  };
}

function normalizeInvoiceStatus(status) {
  const value = text(status);
  return ({ Partielle: 'Partiellement payée', Émise: 'Envoyée', Emise: 'Envoyée' })[value] || value;
}

export function mapSession(me) {
  if (!me) return null;
  const active = me.active_membership || {};
  const subscription = me.subscription || {};
  return {
    userId: text(me.user?.id),
    name: text(me.user?.full_name, 'Compte'),
    email: text(me.user?.email),
    role: text(active.role, 'member'),
    companyId: text(active.company_id),
    authenticated: true,
    subscription: {
      status: text(subscription.status, 'unknown'),
      registryStatus: text(subscription.registry_status, 'unavailable'),
      plan: text(subscription.plan),
      mode: text(subscription.mode),
      lazActive: subscription.laz_active === true,
      proActive: subscription.pro_active === true,
      maxUsers: Number.isInteger(subscription.max_users) ? subscription.max_users : null,
      currentPeriodEnd: text(subscription.current_period_end),
      cancelAtPeriodEnd: subscription.cancel_at_period_end === true,
      source: text(subscription.source),
      entitlementSources: list(subscription.entitlement_sources).map((source) => ({
        type: text(source.source_type),
        plan: text(source.plan_code),
        teamName: text(source.team_name),
        role: text(source.role),
      })),
    },
    memberships: list(me.memberships).map((membership) => ({
      id: text(membership.id),
      companyId: text(membership.company_id),
      companyName: text(membership.company_name),
      role: text(membership.role),
      hourlyRate: number(membership.hourly_rate),
      active: Boolean(membership.is_active),
    })),
  };
}

export function mapCompany(company) {
  if (!company) return null;
  const doc = company.doc_template || {};
  return {
    id: text(company.id),
    name: text(company.name, 'Mon entreprise'),
    trade: text(company.trade),
    address: text(company.address),
    email: text(company.email),
    phone: text(company.phone),
    website: text(company.website),
    registration: text(company.registration),
    prefs: {
      language: text(company.language, 'fr'),
      currency: text(company.currency, 'EUR'),
      dateFormat: text(company.date_format, 'fr-FR'),
      numberFormat: text(company.number_format, 'fr-FR'),
      timezone: text(company.timezone, 'Europe/Paris'),
      unitSystem: text(company.unit_system, 'metric'),
    },
    docTemplate: {
      accentColor: text(doc.accentColor || doc.accent, '#2C1B38'),
      headerNote: text(doc.headerNote || doc.header),
      footerNote: text(doc.footerNote || doc.footer),
      paymentTerms: text(doc.paymentTerms || doc.payment_terms),
      showLogoMonogram: doc.showLogoMonogram !== false,
    },
    subscriptionPlan: text(company.subscription_plan),
  };
}

export function mapMember(member) {
  return {
    // Le store utilise l'identifiant utilisateur pour les affectations.
    id: text(member.user_id ?? member.id),
    membershipId: text(member.id),
    name: text(member.full_name, 'Collaborateur'),
    email: text(member.email),
    role: text(member.role, 'member'),
    hourlyRate: number(member.hourly_rate),
    status: member.is_active === false ? 'inactive' : 'active',
  };
}

export function mapContact(contact) {
  return {
    id: text(contact.id),
    name: text(contact.name),
    company: text(contact.company_name),
    type: text(contact.contact_type, 'client'),
    email: text(contact.email),
    phone: text(contact.phone),
    address: text(contact.address),
    notes: text(contact.notes),
    createdAt: text(contact.created_at),
    updatedAt: text(contact.updated_at),
  };
}

export function mapProject(project, history = []) {
  return {
    id: text(project.id),
    name: text(project.name),
    type: text(project.project_type),
    address: text(project.address),
    clientId: project.client_id ? text(project.client_id) : null,
    managerId: project.manager_id ? text(project.manager_id) : null,
    assignedMemberIds: list(project.member_ids).map((id) => text(id)),
    restrictAccess: Boolean(project.restrict_access),
    startDate: text(project.start_date),
    endDate: text(project.end_date),
    status: text(project.status, 'À préparer'),
    progress: number(project.progress),
    description: text(project.description),
    sourceQuoteId: project.source_quote_id ? text(project.source_quote_id) : null,
    budget: mapBudget(project.budget),
    statusHistory: list(history).map((entry) => ({
      status: text(entry.status),
      at: text(entry.created_at),
      by: text(entry.changed_by),
    })),
    version: number(project.version, 1),
    createdAt: text(project.created_at),
    updatedAt: text(project.updated_at),
  };
}

export function mapQuote(quote) {
  return {
    id: text(quote.id),
    reference: text(quote.reference),
    clientId: quote.client_id ? text(quote.client_id) : null,
    projectId: quote.project_id ? text(quote.project_id) : null,
    object: text(quote.object),
    status: text(quote.status, 'Brouillon'),
    createdAt: text(quote.created_at),
    validUntil: text(quote.valid_until),
    notes: text(quote.notes),
    lines: list(quote.lines).map((line) => mapLine(line, true)),
    version: number(quote.version, 1),
    updatedAt: text(quote.updated_at),
  };
}

export function mapInvoice(invoice) {
  return {
    id: text(invoice.id),
    reference: text(invoice.reference),
    clientId: invoice.client_id ? text(invoice.client_id) : null,
    projectId: invoice.project_id ? text(invoice.project_id) : null,
    quoteId: invoice.quote_id ? text(invoice.quote_id) : null,
    type: text(invoice.invoice_type, 'standard'),
    object: text(invoice.object),
    status: normalizeInvoiceStatus(invoice.status),
    issuedAt: text(invoice.issued_at),
    dueDate: text(invoice.due_date),
    lines: list(invoice.lines).map((line) => mapLine(line)),
    version: number(invoice.version, 1),
    updatedAt: text(invoice.updated_at),
  };
}

export function mapMilestone(milestone) {
  return {
    id: text(milestone.id),
    clientId: milestone.client_id ? text(milestone.client_id) : null,
    projectId: milestone.project_id ? text(milestone.project_id) : null,
    invoiceId: milestone.invoice_id ? text(milestone.invoice_id) : null,
    label: text(milestone.label),
    type: text(milestone.milestone_type, 'Acompte'),
    amount: number(milestone.amount),
    dueDate: text(milestone.due_date),
    status: text(milestone.status, 'À venir'),
    createdAt: text(milestone.created_at),
    updatedAt: text(milestone.updated_at),
  };
}

export function mapExpense(expense) {
  return {
    id: text(expense.id),
    projectId: expense.project_id ? text(expense.project_id) : null,
    supplierId: expense.supplier_id ? text(expense.supplier_id) : null,
    category: text(expense.category, 'other'),
    label: text(expense.label),
    amount: number(expense.amount),
    date: text(expense.expense_date ?? expense.date),
    sourcePurchaseId: expense.source_purchase_id ? text(expense.source_purchase_id) : null,
    note: text(expense.note),
    createdAt: text(expense.created_at),
    updatedAt: text(expense.updated_at),
  };
}

export function mapPurchase(purchase) {
  return {
    id: text(purchase.id),
    reference: text(purchase.reference),
    supplierId: purchase.supplier_id ? text(purchase.supplier_id) : null,
    projectId: purchase.project_id ? text(purchase.project_id) : null,
    description: text(purchase.description),
    qty: number(purchase.qty, 1),
    unit: text(purchase.unit, 'lot'),
    amount: number(purchase.amount),
    status: text(purchase.status, 'À commander'),
    date: text(purchase.purchase_date ?? purchase.date),
    expenseId: purchase.recorded_expense_id ? text(purchase.recorded_expense_id) : null,
    createdAt: text(purchase.created_at),
    updatedAt: text(purchase.updated_at),
  };
}

export function mapTask(task) {
  return {
    id: text(task.id),
    projectId: task.project_id ? text(task.project_id) : null,
    assigneeId: task.assignee_id ? text(task.assignee_id) : null,
    title: text(task.title),
    date: text(task.task_date ?? task.date),
    type: text(task.task_type ?? task.type, 'Tâche'),
    priority: text(task.priority, 'medium'),
    status: text(task.status, 'À faire'),
    notes: text(task.notes),
    createdAt: text(task.created_at),
    updatedAt: text(task.updated_at),
  };
}

export function mapTimeEntry(entry) {
  return {
    id: text(entry.id),
    projectId: text(entry.project_id),
    memberId: entry.user_id ? text(entry.user_id) : null,
    date: text(entry.work_date ?? entry.date),
    hours: number(entry.hours),
    hourlyRate: number(entry.hourly_rate),
    note: text(entry.note),
    createdAt: text(entry.created_at),
    updatedAt: text(entry.updated_at),
  };
}

export function mapDocument(document, members = []) {
  const uploadedById = document.uploaded_by_id ? text(document.uploaded_by_id) : '';
  return {
    id: text(document.id),
    name: text(document.name),
    type: text(document.doc_type, 'Document'),
    source: document.source === 'external' ? 'external' : 'local',
    externalUrl: text(document.external_url),
    sizeLabel: document.size_bytes !== null && document.size_bytes !== undefined
      ? `${number(document.size_bytes)} octets`
      : text(document.mime_type, 'Document'),
    uploadedAt: text(document.created_at),
    updatedAt: text(document.updated_at),
    uploadedBy: members.find((member) => member.id === uploadedById)?.name || uploadedById,
    server: true,
    links: list(document.links).map((link) => ({
      entityType: text(link.entity_type),
      entityId: text(link.entity_id),
    })),
  };
}

export function mapNotification(notification) {
  return {
    id: text(notification.id),
    kind: text(notification.kind, 'info'),
    title: text(notification.title),
    body: text(notification.body),
    targetPage: text(notification.target_page, 'dashboard'),
    targetId: notification.target_id ? text(notification.target_id) : null,
    read: Boolean(notification.is_read),
    server: true,
    createdAt: text(notification.created_at),
  };
}

export function mapAuditLog(log) {
  return {
    id: text(log.id),
    action: text(log.action),
    summary: text(log.summary),
    actor: text(log.actor_name, 'Utilisateur'),
    createdAt: text(log.created_at),
  };
}

export function mapComment(comment, members = []) {
  const authorId = comment.author_id ? text(comment.author_id) : '';
  return {
    id: text(comment.id),
    entityType: text(comment.entity_type),
    entityId: text(comment.entity_id),
    parentId: comment.parent_id ? text(comment.parent_id) : null,
    authorId: authorId || null,
    authorName: members.find((member) => member.id === authorId)?.name || text(comment.author_name, authorId || 'Utilisateur'),
    body: text(comment.body),
    reactions: comment.reactions && typeof comment.reactions === 'object' ? comment.reactions : {},
    createdAt: text(comment.created_at),
    updatedAt: text(comment.updated_at),
  };
}

async function settledRequests(requests) {
  const keys = Object.keys(requests);
  const results = await Promise.allSettled(keys.map((key) => Promise.resolve().then(requests[key])));
  const values = {};
  const errors = {};
  results.forEach((result, index) => {
    const key = keys[index];
    if (result.status === 'fulfilled') values[key] = result.value;
    else errors[key] = result.reason?.message || 'Erreur API';
  });
  return { values, errors };
}

export async function fetchRemoteWorkspace() {
  const { values, errors } = await settledRequests({
    me: () => api.auth.me(),
    company: () => api.company.current(),
    members: () => api.company.members(),
    roles: () => api.company.roles(),
    contacts: () => api.contacts.list(),
    projects: () => api.projects.list(),
    quotes: () => api.quotes.list(),
    invoices: () => api.invoices.list(),
    payments: () => api.payments.list(),
    milestones: () => api.milestones.list(),
    expenses: () => api.finance.expenses(),
    purchases: () => api.purchases.list(),
    tasks: () => api.planning.tasks(),
    timeEntries: () => api.planning.timeEntries(),
    documents: () => api.documents.list(),
    notifications: () => api.notifications.list(),
    comments: () => api.comments.list(),
    auditLogs: () => api.auditLogs(100),
  });

  const data = {};
  if (values.me) data.session = mapSession(values.me);
  if (values.company) {
    const company = mapCompany(values.company);
    if (company) {
      data.company = company;
      delete data.company.subscriptionPlan;
    }
  }
  if (values.members) data.members = list(values.members).map(mapMember);
  if (values.roles?.roles) data.rolePermissions = values.roles.roles;
  if (values.contacts) data.contacts = list(values.contacts).map(mapContact);
  if (values.quotes) data.quotes = list(values.quotes).map(mapQuote);
  if (values.invoices) data.invoices = list(values.invoices).map(mapInvoice);
  if (values.payments) data.payments = list(values.payments).map(mapPayment);
  if (values.milestones) data.milestones = list(values.milestones).map(mapMilestone);
  if (values.expenses) data.expenses = list(values.expenses).map(mapExpense);
  if (values.purchases) data.purchases = list(values.purchases).map(mapPurchase);
  if (values.tasks) data.tasks = list(values.tasks).map(mapTask);
  if (values.timeEntries) data.timeEntries = list(values.timeEntries).map(mapTimeEntry);
  if (values.notifications) data.notifications = list(values.notifications).map(mapNotification);
  if (values.comments) data.comments = list(values.comments).map((comment) => mapComment(comment, data.members || []));
  if (values.auditLogs) data.auditLogs = list(values.auditLogs).map(mapAuditLog);

  if (values.projects) {
    const projects = list(values.projects);
    const histories = await Promise.allSettled(projects.map((project) => api.projects.history(project.id)));
    data.projects = projects.map((project, index) => mapProject(
      project,
      histories[index].status === 'fulfilled' ? histories[index].value : [],
    ));
    histories.forEach((result, index) => {
      if (result.status === 'rejected') errors[`projectHistory:${projects[index].id}`] = result.reason?.message || 'Historique indisponible';
    });
  }
  if (values.documents) data.documents = list(values.documents).map((document) => mapDocument(document, data.members || []));

  return { data, errors };
}

// ---------- Mutations REST dédiées ----------
// Les payloads ci-dessous sont construits à partir des schémas Pydantic du backend.
// Ils ne reprennent jamais les identifiants locaux comme identifiants serveur.

const has = (object, key) => Object.prototype.hasOwnProperty.call(object || {}, key);
const firstValue = (object, camelKey, snakeKey) => (has(object, camelKey) ? object[camelKey] : object[snakeKey]);
const nullableId = (value) => (value === null || value === undefined || value === '' ? null : text(value));
const dateValue = (value) => {
  if (value === null || value === undefined || value === '') return null;
  return text(value).slice(0, 10);
};
const copyField = (target, source, targetKey, sourceKeys, transform = (value) => value) => {
  for (const key of sourceKeys) {
    if (has(source, key)) {
      target[targetKey] = transform(source[key]);
      return;
    }
  }
};

function mapBudgetInput(budget = {}) {
  return {
    planned_revenue: number(budget.plannedRevenue ?? budget.planned_revenue),
    materials: number(budget.materials),
    labor: number(budget.labor),
    planned_hours: number(budget.plannedHours ?? budget.planned_hours),
    subcontract: number(budget.subcontract),
    other: number(budget.other),
  };
}

function mapQuoteLines(lines = []) {
  return list(lines).map((line) => ({
    line_type: text(line.type ?? line.line_type, 'service'),
    description: text(line.description),
    qty: number(line.qty, 1),
    unit: text(line.unit, 'u'),
    unit_price: number(line.unitPrice ?? line.unit_price),
  }));
}

function mapInvoiceLines(lines = []) {
  return list(lines).map((line) => ({
    description: text(line.description),
    qty: number(line.qty, 1),
    unit: text(line.unit, 'u'),
    unit_price: number(line.unitPrice ?? line.unit_price),
  }));
}

function mapContactPayload(data) {
  return {
    name: text(data.name),
    company_name: text(firstValue(data, 'company', 'company_name')),
    contact_type: text(firstValue(data, 'type', 'contact_type'), 'client'),
    email: text(data.email),
    phone: text(data.phone),
    address: text(data.address),
    notes: text(data.notes),
  };
}

function mapProjectPayload(data, { create = false, baseVersion = null } = {}) {
  const payload = {
    name: text(data.name),
    client_id: nullableId(firstValue(data, 'clientId', 'client_id')),
    manager_id: nullableId(firstValue(data, 'managerId', 'manager_id')),
    project_type: text(firstValue(data, 'type', 'project_type')),
    address: text(data.address),
    start_date: dateValue(firstValue(data, 'startDate', 'start_date')),
    end_date: dateValue(firstValue(data, 'endDate', 'end_date')),
    status: text(data.status, 'À préparer'),
    progress: number(data.progress),
    restrict_access: Boolean(firstValue(data, 'restrictAccess', 'restrict_access')),
    description: text(data.description),
  };
  if (create) {
    payload.source_quote_id = nullableId(firstValue(data, 'sourceQuoteId', 'source_quote_id'));
    payload.member_ids = list(data.assignedMemberIds).map((id) => text(id)).filter(Boolean);
    if (data.budget) payload.budget = mapBudgetInput(data.budget);
  }
  if (baseVersion !== null && baseVersion !== undefined) payload.version = number(baseVersion, 1);
  return payload;
}

function mapQuotePayload(data, { create = false, baseVersion = null } = {}) {
  const payload = {
    client_id: nullableId(firstValue(data, 'clientId', 'client_id')),
    project_id: nullableId(firstValue(data, 'projectId', 'project_id')),
    object: text(data.object),
    status: text(data.status, 'Brouillon'),
    valid_until: dateValue(firstValue(data, 'validUntil', 'valid_until')),
    notes: text(data.notes),
    lines: mapQuoteLines(data.lines),
  };
  // La référence est générée par FastAPI pour éviter les doublons de numérotation locale.
  if (!create && baseVersion !== null && baseVersion !== undefined) payload.version = number(baseVersion, 1);
  return payload;
}

function mapInvoicePayload(data, { create = false, baseVersion = null } = {}) {
  const payload = {
    client_id: nullableId(firstValue(data, 'clientId', 'client_id')),
    project_id: nullableId(firstValue(data, 'projectId', 'project_id')),
    quote_id: nullableId(firstValue(data, 'quoteId', 'quote_id')),
    invoice_type: text(firstValue(data, 'type', 'invoice_type'), 'standard'),
    object: text(data.object),
    status: text(data.status, 'Brouillon'),
    issued_at: dateValue(firstValue(data, 'issuedAt', 'issued_at')),
    due_date: dateValue(firstValue(data, 'dueDate', 'due_date')),
    lines: mapInvoiceLines(data.lines),
  };
  if (!create) delete payload.quote_id;
  if (!create && baseVersion !== null && baseVersion !== undefined) payload.version = number(baseVersion, 1);
  return payload;
}

function mapPaymentPayload(data) {
  return {
    invoice_id: text(firstValue(data, 'invoiceId', 'invoice_id')),
    paid_date: dateValue(firstValue(data, 'date', 'paid_date')) || new Date().toISOString().slice(0, 10),
    amount: number(data.amount),
    method: text(data.method, 'Virement'),
    reference: text(data.reference),
    note: text(data.note),
  };
}

function mapMilestonePayload(data, partial = false) {
  const payload = {};
  if (!partial) {
    payload.client_id = nullableId(firstValue(data, 'clientId', 'client_id'));
    payload.project_id = nullableId(firstValue(data, 'projectId', 'project_id'));
    payload.invoice_id = nullableId(firstValue(data, 'invoiceId', 'invoice_id'));
    payload.label = text(data.label, 'Échéance');
    payload.milestone_type = text(firstValue(data, 'type', 'milestone_type'), 'Acompte');
    payload.amount = number(data.amount);
    payload.due_date = dateValue(firstValue(data, 'dueDate', 'due_date'));
    payload.status = text(data.status, 'À venir');
    return payload;
  }
  copyField(payload, data, 'label', ['label']);
  copyField(payload, data, 'milestone_type', ['type', 'milestone_type']);
  copyField(payload, data, 'amount', ['amount'], (value) => number(value));
  copyField(payload, data, 'due_date', ['dueDate', 'due_date'], dateValue);
  copyField(payload, data, 'status', ['status']);
  copyField(payload, data, 'invoice_id', ['invoiceId', 'invoice_id'], nullableId);
  return payload;
}

function mapExpensePayload(data, partial = false) {
  const payload = {};
  if (!partial) {
    payload.project_id = nullableId(firstValue(data, 'projectId', 'project_id'));
    payload.supplier_id = nullableId(firstValue(data, 'supplierId', 'supplier_id'));
    payload.category = text(data.category, 'other');
    payload.label = text(data.label, 'Dépense');
    payload.amount = number(data.amount);
    payload.expense_date = dateValue(firstValue(data, 'date', 'expense_date')) || new Date().toISOString().slice(0, 10);
    payload.note = text(data.note);
    return payload;
  }
  copyField(payload, data, 'project_id', ['projectId', 'project_id'], nullableId);
  copyField(payload, data, 'supplier_id', ['supplierId', 'supplier_id'], nullableId);
  copyField(payload, data, 'category', ['category']);
  copyField(payload, data, 'label', ['label']);
  copyField(payload, data, 'amount', ['amount'], (value) => number(value));
  copyField(payload, data, 'expense_date', ['date', 'expense_date'], dateValue);
  copyField(payload, data, 'note', ['note']);
  return payload;
}

function mapPurchasePayload(data, partial = false) {
  const payload = {};
  if (!partial) {
    payload.supplier_id = nullableId(firstValue(data, 'supplierId', 'supplier_id'));
    payload.project_id = nullableId(firstValue(data, 'projectId', 'project_id'));
    payload.description = text(data.description);
    payload.qty = number(data.qty, 1);
    payload.unit = text(data.unit, 'lot');
    payload.amount = number(data.amount);
    payload.status = text(data.status, 'À commander');
    payload.purchase_date = dateValue(firstValue(data, 'date', 'purchase_date'));
    return payload;
  }
  copyField(payload, data, 'supplier_id', ['supplierId', 'supplier_id'], nullableId);
  copyField(payload, data, 'project_id', ['projectId', 'project_id'], nullableId);
  copyField(payload, data, 'description', ['description']);
  copyField(payload, data, 'qty', ['qty'], (value) => number(value, 1));
  copyField(payload, data, 'unit', ['unit']);
  copyField(payload, data, 'amount', ['amount'], (value) => number(value));
  copyField(payload, data, 'status', ['status']);
  copyField(payload, data, 'purchase_date', ['date', 'purchase_date'], dateValue);
  return payload;
}

function mapTaskPayload(data, partial = false) {
  const payload = {};
  if (!partial) {
    payload.project_id = nullableId(firstValue(data, 'projectId', 'project_id'));
    payload.assignee_id = nullableId(firstValue(data, 'assigneeId', 'assignee_id'));
    payload.title = text(data.title);
    payload.task_date = dateValue(firstValue(data, 'date', 'task_date'));
    payload.task_type = text(firstValue(data, 'type', 'task_type'), 'Tâche');
    payload.priority = text(data.priority, 'medium');
    payload.status = text(data.status, 'À faire');
    payload.notes = text(data.notes);
    return payload;
  }
  copyField(payload, data, 'project_id', ['projectId', 'project_id'], nullableId);
  copyField(payload, data, 'assignee_id', ['assigneeId', 'assignee_id'], nullableId);
  copyField(payload, data, 'title', ['title']);
  copyField(payload, data, 'task_date', ['date', 'task_date'], dateValue);
  copyField(payload, data, 'task_type', ['type', 'task_type']);
  copyField(payload, data, 'priority', ['priority']);
  copyField(payload, data, 'status', ['status']);
  copyField(payload, data, 'notes', ['notes']);
  return payload;
}

function mapTimeEntryPayload(data, partial = false) {
  const payload = {};
  if (!partial) {
    payload.project_id = text(firstValue(data, 'projectId', 'project_id'));
    payload.user_id = nullableId(firstValue(data, 'memberId', 'user_id'));
    payload.work_date = dateValue(firstValue(data, 'date', 'work_date')) || new Date().toISOString().slice(0, 10);
    payload.hours = number(data.hours);
    payload.hourly_rate = number(firstValue(data, 'hourlyRate', 'hourly_rate'));
    payload.note = text(data.note);
    return payload;
  }
  copyField(payload, data, 'project_id', ['projectId', 'project_id'], text);
  copyField(payload, data, 'user_id', ['memberId', 'user_id'], nullableId);
  copyField(payload, data, 'work_date', ['date', 'work_date'], dateValue);
  copyField(payload, data, 'hours', ['hours'], (value) => number(value));
  copyField(payload, data, 'hourly_rate', ['hourlyRate', 'hourly_rate'], (value) => number(value));
  copyField(payload, data, 'note', ['note']);
  return payload;
}

function mapCompanyPayload(patch) {
  const payload = {};
  for (const key of ['name', 'trade', 'address', 'email', 'phone', 'website', 'registration']) {
    copyField(payload, patch, key, [key]);
  }
  const prefs = patch.prefs || {};
  const prefFields = {
    language: 'language',
    currency: 'currency',
    dateFormat: 'date_format',
    numberFormat: 'number_format',
    timezone: 'timezone',
    unitSystem: 'unit_system',
  };
  for (const [camelKey, snakeKey] of Object.entries(prefFields)) {
    copyField(payload, prefs, snakeKey, [camelKey, snakeKey]);
  }
  if (patch.docTemplate) payload.doc_template = { ...patch.docTemplate };
  return payload;
}

function mapDocumentExternalPayload(data) {
  return {
    name: text(data.name),
    doc_type: text(data.type, 'Lien externe'),
    external_url: text(data.externalUrl ?? data.external_url),
    links: list(data.links).map((link) => ({
      entity_type: text(link.entityType ?? link.entity_type),
      entity_id: text(link.entityId ?? link.entity_id),
    })),
  };
}

function mapCommentPayload(data) {
  return {
    entity_type: text(firstValue(data, 'entityType', 'entity_type')),
    entity_id: text(firstValue(data, 'entityId', 'entity_id')),
    parent_id: nullableId(firstValue(data, 'parentId', 'parent_id')),
    body: text(data.body),
  };
}

async function syncProjectMembers(projectId, desiredIds) {
  const desired = new Set(list(desiredIds).map((id) => text(id)).filter(Boolean));
  let current = await api.projects.get(projectId);
  const currentIds = new Set(list(current.member_ids).map((id) => text(id)));
  for (const userId of desired) {
    if (!currentIds.has(userId)) await api.projects.assignMember(projectId, { user_id: userId });
  }
  for (const userId of currentIds) {
    if (!desired.has(userId)) await api.projects.removeMember(projectId, userId);
  }
  current = await api.projects.get(projectId);
  return current;
}

async function mapProjectWithHistory(project) {
  const history = await api.projects.history(project.id).catch(() => []);
  return mapProject(project, history);
}

const remoteEntityGetters = {
  contact: (id) => api.contacts.get(id),
  project: (id) => api.projects.get(id),
  quote: (id) => api.quotes.get(id),
  invoice: (id) => api.invoices.get(id),
};

const remoteEntityListers = {
  payment: () => api.payments.list(),
  milestone: () => api.milestones.list(),
  expense: () => api.finance.expenses(),
  purchase: () => api.purchases.list(),
  task: () => api.planning.tasks(),
  time_entry: () => api.planning.timeEntries(),
  document: () => api.documents.list(),
  comment: () => api.comments.list(),
};

export async function fetchRemoteEntity(entityType, entityId) {
  if (remoteEntityGetters[entityType]) return remoteEntityGetters[entityType](entityId);
  if (!remoteEntityListers[entityType]) return null;
  const rows = await remoteEntityListers[entityType]();
  return list(rows).find((row) => row.id === entityId) || null;
}

export function mapRemoteEntity(entityType, entity, members = []) {
  if (!entity) return null;
  const mappers = {
    contact: mapContact,
    project: mapProject,
    quote: mapQuote,
    invoice: mapInvoice,
    payment: mapPayment,
    milestone: mapMilestone,
    expense: mapExpense,
    purchase: mapPurchase,
    task: mapTask,
    time_entry: mapTimeEntry,
    document: (value) => mapDocument(value, members),
    comment: (value) => mapComment(value, members),
  };
  return mappers[entityType] ? mappers[entityType](entity) : entity;
}

export function isRemoteMutationSupported(mutation) {
  if (!mutation?.entityType || !mutation?.action) return false;
  const { entityType, action } = mutation;
  if (entityType === 'document' && action === 'create') {
    const payload = mutation.remotePayload || mutation.payload;
    return payload?.source === 'external' || Boolean(payload?.file);
  }
  const genericEntities = new Set([
    'contact', 'project', 'quote', 'invoice', 'payment', 'milestone', 'expense',
    'purchase', 'task', 'time_entry', 'document', 'comment',
  ]);
  if (genericEntities.has(entityType) && ['create', 'update', 'delete'].includes(action)) return true;
  return [
    'company:update',
    'rbac:update',
    'member:invite',
    'member:update',
    'project:assign_members',
    'document:link',
    'notification:read',
    'notification:read_all',
  ].includes(`${entityType}:${action}`);
}

export function applyRemoteMutation(mutation, members = []) {
  const key = mutation.id || `${mutation.entityType}:${mutation.action}:${mutation.entityId}`;
  return withIdempotencyKey(key, () => applyRemoteMutationInner(mutation, members));
}

async function applyRemoteMutationInner(mutation, members = []) {
  const { entityType, action, entityId } = mutation;
  const data = mutation.remotePayload || mutation.payload || {};
  const key = `${entityType}:${action}`;

  if (key === 'contact:create') return { entity: mapContact(await api.contacts.create(mapContactPayload(data))) };
  if (key === 'contact:update') return { entity: mapContact(await api.contacts.update(entityId, mapContactPayload(data))) };
  if (key === 'contact:delete') {
    await api.contacts.remove(entityId);
    return { entity: null, refresh: true };
  }

  if (key === 'project:create') {
    const isConversion = Boolean(data.remoteConversion && data.sourceQuoteId);
    let project = isConversion
      ? await api.quotes.convertToProject(data.sourceQuoteId)
      : await api.projects.create(mapProjectPayload(data, { create: true }));
    if (isConversion && data.assignedMemberIds) project = await syncProjectMembers(project.id, data.assignedMemberIds);
    return { entity: await mapProjectWithHistory(project) };
  }
  if (key === 'project:update') {
    let project = await api.projects.update(entityId, mapProjectPayload(data, { baseVersion: mutation.baseVersion }));
    if (data.budget) await api.projects.setBudget(entityId, mapBudgetInput(data.budget));
    project = data.assignedMemberIds
      ? await syncProjectMembers(entityId, data.assignedMemberIds)
      : await api.projects.get(entityId);
    return { entity: await mapProjectWithHistory(project) };
  }
  if (key === 'project:delete') {
    await api.projects.remove(entityId);
    return { entity: null, refresh: true };
  }
  if (key === 'project:assign_members') {
    const project = await syncProjectMembers(entityId, data.assignedMemberIds || []);
    return { entity: await mapProjectWithHistory(project) };
  }

  if (key === 'quote:create') return { entity: mapQuote(await api.quotes.create(mapQuotePayload(data, { create: true }))) };
  if (key === 'quote:update') return { entity: mapQuote(await api.quotes.update(entityId, mapQuotePayload(data, { baseVersion: mutation.baseVersion }))) };
  if (key === 'quote:delete') {
    await api.quotes.remove(entityId);
    return { entity: null, refresh: true };
  }

  if (key === 'invoice:create') {
    const invoice = data.remoteConversion && data.quoteId
      ? await api.quotes.convertToInvoice(data.quoteId, data.type || 'standard')
      : await api.invoices.create(mapInvoicePayload(data, { create: true }));
    return { entity: mapInvoice(invoice) };
  }
  if (key === 'invoice:update') return { entity: mapInvoice(await api.invoices.update(entityId, mapInvoicePayload(data, { baseVersion: mutation.baseVersion }))) };
  if (key === 'invoice:delete') {
    await api.invoices.remove(entityId);
    return { entity: null, refresh: true };
  }

  if (key === 'payment:create') {
    const payment = await api.payments.create(mapPaymentPayload(data));
    const invoice = await api.invoices.get(payment.invoice_id);
    return { entity: mapPayment(payment), invoice: mapInvoice(invoice) };
  }
  if (key === 'payment:delete') {
    await api.payments.remove(entityId);
    const invoice = data.invoiceId ? await api.invoices.get(data.invoiceId) : null;
    return { entity: null, invoice: invoice ? mapInvoice(invoice) : null, refresh: !invoice };
  }

  if (key === 'milestone:create') return { entity: mapMilestone(await api.milestones.create(mapMilestonePayload(data))) };
  if (key === 'milestone:update') return { entity: mapMilestone(await api.milestones.update(entityId, mapMilestonePayload(data, true))) };
  if (key === 'milestone:delete') {
    await api.milestones.remove(entityId);
    return { entity: null };
  }

  if (key === 'expense:create' && data.sourcePurchaseId) {
    const expense = await api.purchases.recordAsExpense(data.sourcePurchaseId);
    return { entity: mapExpense(expense) };
  }
  if (key === 'expense:create') return { entity: mapExpense(await api.finance.createExpense(mapExpensePayload(data))) };
  if (key === 'expense:update') return { entity: mapExpense(await api.finance.updateExpense(entityId, mapExpensePayload(data, true))) };
  if (key === 'expense:delete') {
    await api.finance.removeExpense(entityId);
    return { entity: null };
  }

  if (key === 'purchase:create') return { entity: mapPurchase(await api.purchases.create(mapPurchasePayload(data))) };
  if (key === 'purchase:update' && data.remoteRecordExpense) {
    const expense = await api.purchases.recordAsExpense(entityId);
    if (data.status) await api.purchases.update(entityId, { status: data.status });
    const purchases = await api.purchases.list();
    const purchase = list(purchases).find((item) => item.id === entityId);
    return { expense: mapExpense(expense), purchase: purchase ? mapPurchase(purchase) : null };
  }
  if (key === 'purchase:update') return { entity: mapPurchase(await api.purchases.update(entityId, mapPurchasePayload(data, true))) };
  if (key === 'purchase:delete') {
    await api.purchases.remove(entityId);
    return { entity: null };
  }

  if (key === 'task:create') return { entity: mapTask(await api.planning.createTask(mapTaskPayload(data))) };
  if (key === 'task:update') return { entity: mapTask(await api.planning.updateTask(entityId, mapTaskPayload(data, true))) };
  if (key === 'task:delete') {
    await api.planning.removeTask(entityId);
    return { entity: null };
  }

  if (key === 'time_entry:create') return { entity: mapTimeEntry(await api.planning.createTimeEntry(mapTimeEntryPayload(data))) };
  if (key === 'time_entry:update') return { entity: mapTimeEntry(await api.planning.updateTimeEntry(entityId, mapTimeEntryPayload(data, true))) };
  if (key === 'time_entry:delete') {
    await api.planning.removeTimeEntry(entityId);
    return { entity: null };
  }

  if (key === 'document:create' && data.file) {
    const form = new FormData();
    form.append('file', data.file, data.file.name);
    form.append('name', text(data.name));
    form.append('doc_type', text(data.type, 'Document'));
    const firstLink = list(data.links)[0];
    if (firstLink) {
      form.append('entity_type', text(firstLink.entityType ?? firstLink.entity_type));
      form.append('entity_id', text(firstLink.entityId ?? firstLink.entity_id));
    }
    let document = await api.documents.upload(form);
    for (const link of list(data.links).slice(1)) {
      document = await api.documents.link(document.id, {
        entity_type: text(link.entityType ?? link.entity_type),
        entity_id: text(link.entityId ?? link.entity_id),
      });
    }
    return { entity: mapDocument(document, members) };
  }
  if (key === 'document:create') return { entity: mapDocument(await api.documents.createExternal(mapDocumentExternalPayload(data)), members) };
  if (key === 'document:link') return { entity: mapDocument(await api.documents.link(entityId, {
    entity_type: text(data.entityType ?? data.entity_type),
    entity_id: text(data.entityId ?? data.entity_id),
  }), members) };
  if (key === 'document:delete') {
    await api.documents.remove(entityId);
    return { entity: null };
  }

  if (key === 'comment:create') return { entity: mapComment(await api.comments.create(mapCommentPayload(data)), members) };

  if (key === 'notification:read') return { entity: mapNotification(await api.notifications.markRead(entityId)) };
  if (key === 'notification:read_all') {
    await api.notifications.markAllRead();
    return { entity: null, refresh: true };
  }

  if (key === 'company:update') return { company: mapCompany(await api.company.update(mapCompanyPayload(data))) };
  if (key === 'rbac:update') {
    const result = await api.company.updateRoles(data.role, data.permissions || {});
    return { role: data.role, permissions: result.permissions || data.permissions || {} };
  }
  if (key === 'member:invite') {
    const invitation = await api.company.invite({
      email: text(data.email),
      full_name: text(data.name),
      role: text(data.role, 'member'),
      hourly_rate: number(data.hourlyRate, 40),
    });
    return { discardLocal: true, invitation };
  }
  if (key === 'member:update') {
    const member = await api.company.updateMember(data.membershipId || entityId, {
      role: data.role,
      hourly_rate: number(data.hourlyRate),
      is_active: data.status === 'active',
    });
    return { entity: mapMember(member) };
  }

  throw new Error(`Mutation FastAPI non prise en charge : ${key}`);
}
