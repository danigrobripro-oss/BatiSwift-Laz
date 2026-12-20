/**
 * BâtiSwift Laz — Client API centralisé vers le backend Python/FastAPI (/api/v1)
 *
 * Règles de sécurité :
 * - Les jetons d'accès (Bearer) sont conservés UNIQUEMENT en mémoire JS
 *   (jamais dans localStorage ni sessionStorage).
 * - L'URL du backend FastAPI est configurable via window.LAZ_CONFIG.apiBaseUrl
 *   ou depuis Paramètres -> Connexion API.
 * - Lorsque aucune URL API n'est configurée, le client expose honnêtement
 *   mode === 'local-preview' sans prétendre être connecté à PostgreSQL.
 */

const CONFIG_STORAGE_KEY = 'laz_api_base_url';

let accessToken = null; // strictement en mémoire
let refreshHandler = null;
let listeners = new Set();

function readConfiguredBaseUrl() {
  if (typeof window !== 'undefined' && window.LAZ_CONFIG?.apiBaseUrl) {
    return String(window.LAZ_CONFIG.apiBaseUrl).replace(/\/+$/, '');
  }
  try {
    const saved = localStorage.getItem(CONFIG_STORAGE_KEY);
    return saved ? saved.replace(/\/+$/, '') : '';
  } catch {
    return '';
  }
}

let apiBaseUrl = readConfiguredBaseUrl();
let apiHealth = { reachable: false, checkedAt: null, message: '' };

function notify() {
  const snapshot = getApiStatus();
  listeners.forEach((cb) => cb(snapshot));
}

export function subscribeApiStatus(cb) {
  listeners.add(cb);
  return () => listeners.delete(cb);
}

export function getApiBaseUrl() {
  return apiBaseUrl;
}

export function setApiBaseUrl(url) {
  const clean = String(url || '').trim().replace(/\/+$/, '');
  if (clean) {
    try {
      const parsed = new URL(clean);
      if (!['http:', 'https:'].includes(parsed.protocol)) {
        throw new Error('URL invalide : seul http:// ou https:// est autorisé.');
      }
    } catch {
      throw new Error('Veuillez saisir une URL HTTP(S) valide (ex. http://localhost:8000).');
    }
  }
  apiBaseUrl = clean;
  apiHealth = { reachable: false, checkedAt: null, message: '' };
  accessToken = null;
  try {
    if (clean) localStorage.setItem(CONFIG_STORAGE_KEY, clean);
    else localStorage.removeItem(CONFIG_STORAGE_KEY);
  } catch {
    // ignore storage errors
  }
  notify();
}

export function setAccessToken(token) {
  accessToken = token || null;
  notify();
}

export function getAccessToken() {
  return accessToken;
}

export function setRefreshHandler(fn) {
  refreshHandler = fn;
}

export function isApiConfigured() {
  return Boolean(apiBaseUrl);
}

export function getApiStatus() {
  return {
    configured: Boolean(apiBaseUrl),
    baseUrl: apiBaseUrl,
    reachable: apiHealth.reachable,
    checkedAt: apiHealth.checkedAt,
    message: apiHealth.message,
    authenticated: Boolean(accessToken),
    mode: apiBaseUrl && apiHealth.reachable ? 'fastapi' : 'local-preview',
  };
}

export class ApiError extends Error {
  constructor(message, { status = 0, code = 'API_ERROR', details = null } = {}) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

export async function checkApiHealth() {
  if (!apiBaseUrl) {
    apiHealth = { reachable: false, checkedAt: new Date().toISOString(), message: 'Aucune URL FastAPI configurée.' };
    notify();
    return apiHealth;
  }
  try {
    const res = await fetch(`${apiBaseUrl}/health`, {
      method: 'GET',
      signal: AbortSignal.timeout(5000),
    });
    if (!res.ok) {
      apiHealth = { reachable: false, checkedAt: new Date().toISOString(), message: `HTTP ${res.status}` };
    } else {
      const data = await res.json().catch(() => ({}));
      apiHealth = {
        reachable: true,
        checkedAt: new Date().toISOString(),
        message: data?.status || 'ok',
      };
    }
  } catch (err) {
    apiHealth = {
      reachable: false,
      checkedAt: new Date().toISOString(),
      message: err?.message || 'Serveur FastAPI inaccessible',
    };
  }
  notify();
  return apiHealth;
}

async function rawRequest(path, options = {}, retry = true) {
  if (!apiBaseUrl) {
    throw new ApiError('Backend FastAPI non configuré', { status: 0, code: 'API_NOT_CONFIGURED' });
  }
  const url = `${apiBaseUrl}${path.startsWith('/') ? path : `/${path}`}`;
  const headers = {
    Accept: 'application/json',
    ...(options.headers || {}),
  };
  if (options.body && !(options.body instanceof FormData) && !headers['Content-Type']) {
    headers['Content-Type'] = 'application/json';
  }
  if (accessToken) {
    headers.Authorization = `Bearer ${accessToken}`;
  }

  let response;
  try {
    response = await fetch(url, {
      method: options.method || 'GET',
      headers,
      body:
        options.body && !(options.body instanceof FormData)
          ? JSON.stringify(options.body)
          : options.body,
      credentials: options.credentials || 'include',
      signal: AbortSignal.timeout(options.timeoutMs || 15000),
    });
  } catch (err) {
    throw new ApiError('Erreur réseau ou serveur indisponible', {
      status: 0,
      code: 'NETWORK_ERROR',
      details: err?.message,
    });
  }

  if (response.status === 401 && retry && typeof refreshHandler === 'function' && !path.includes('/auth/refresh')) {
    const refreshed = await refreshHandler();
    if (refreshed) {
      return rawRequest(path, options, false);
    }
  }

  if (response.status === 204) return null;

  const contentType = response.headers.get('content-type') || '';
  const payload = contentType.includes('application/json')
    ? await response.json().catch(() => null)
    : await response.text().catch(() => '');

  if (!response.ok) {
    const message =
      payload?.error?.message ||
      payload?.detail?.message ||
      (typeof payload?.detail === 'string' ? payload.detail : null) ||
      `Erreur serveur (${response.status})`;
    throw new ApiError(message, {
      status: response.status,
      code: payload?.error?.code || 'HTTP_ERROR',
      details: payload?.error?.details || payload,
    });
  }

  return payload;
}

export const api = {
  get: (path, query) => {
    const qs = query
      ? '?' +
        new URLSearchParams(
          Object.entries(query).filter(([, v]) => v !== undefined && v !== null && v !== '')
        ).toString()
      : '';
    return rawRequest(`${path}${qs}`, { method: 'GET' });
  },
  post: (path, body, opts = {}) => rawRequest(path, { ...opts, method: 'POST', body }),
  patch: (path, body, opts = {}) => rawRequest(path, { ...opts, method: 'PATCH', body }),
  put: (path, body, opts = {}) => rawRequest(path, { ...opts, method: 'PUT', body }),
  del: (path, opts = {}) => rawRequest(path, { ...opts, method: 'DELETE' }),

  // Auth
  auth: {
    register: (data) => api.post('/api/v1/auth/register', data),
    login: (data) => api.post('/api/v1/auth/login', data),
    refresh: () => api.post('/api/v1/auth/refresh'),
    logout: () => api.post('/api/v1/auth/logout'),
    me: () => api.get('/api/v1/auth/me'),
    ssoStatus: () => api.get('/api/v1/auth/sso-status'),
  },

  // Company & Workspace
  company: {
    current: () => api.get('/api/v1/companies/current'),
    update: (data) => api.patch('/api/v1/companies/current', data),
    members: () => api.get('/api/v1/companies/members'),
    invite: (data) => api.post('/api/v1/companies/invitations', data),
    updateMember: (id, data) => api.patch(`/api/v1/companies/members/${encodeURIComponent(id)}`, data),
    roles: () => api.get('/api/v1/companies/roles'),
    updateRoles: (role, permissions) => api.put('/api/v1/companies/roles', { role, permissions }),
  },

  // Dashboard & Search
  dashboard: () => api.get('/api/v1/dashboard/summary'),
  search: (q) => api.get('/api/v1/search', { q }),

  // Contacts
  contacts: {
    list: (params) => api.get('/api/v1/contacts', params),
    get: (id) => api.get(`/api/v1/contacts/${encodeURIComponent(id)}`),
    create: (data) => api.post('/api/v1/contacts', data),
    update: (id, data) => api.patch(`/api/v1/contacts/${encodeURIComponent(id)}`, data),
    remove: (id) => api.del(`/api/v1/contacts/${encodeURIComponent(id)}`),
  },

  // Commercial
  quotes: {
    list: (params) => api.get('/api/v1/quotes', params),
    get: (id) => api.get(`/api/v1/quotes/${encodeURIComponent(id)}`),
    create: (data) => api.post('/api/v1/quotes', data),
    update: (id, data) => api.patch(`/api/v1/quotes/${encodeURIComponent(id)}`, data),
    setStatus: (id, status) => api.patch(`/api/v1/quotes/${encodeURIComponent(id)}/status`, { status }),
    convertToProject: (id) => api.post(`/api/v1/quotes/${encodeURIComponent(id)}/convert-to-project`),
    convertToInvoice: (id, invoiceType = 'standard') =>
      api.post(`/api/v1/quotes/${encodeURIComponent(id)}/convert-to-invoice?invoice_type=${encodeURIComponent(invoiceType)}`),
    remove: (id) => api.del(`/api/v1/quotes/${encodeURIComponent(id)}`),
  },

  invoices: {
    list: (params) => api.get('/api/v1/invoices', params),
    create: (data) => api.post('/api/v1/invoices', data),
    update: (id, data) => api.patch(`/api/v1/invoices/${encodeURIComponent(id)}`, data),
    remove: (id) => api.del(`/api/v1/invoices/${encodeURIComponent(id)}`),
  },

  payments: {
    list: (params) => api.get('/api/v1/payments', params),
    create: (data) => api.post('/api/v1/payments', data),
    remove: (id) => api.del(`/api/v1/payments/${encodeURIComponent(id)}`),
  },

  milestones: {
    list: (params) => api.get('/api/v1/milestones', params),
    create: (data) => api.post('/api/v1/milestones', data),
    update: (id, data) => api.patch(`/api/v1/milestones/${encodeURIComponent(id)}`, data),
    remove: (id) => api.del(`/api/v1/milestones/${encodeURIComponent(id)}`),
  },

  // Projects
  projects: {
    list: (params) => api.get('/api/v1/projects', params),
    overview: (id) => api.get(`/api/v1/projects/${encodeURIComponent(id)}/overview`),
    profitability: (id) => api.get(`/api/v1/projects/${encodeURIComponent(id)}/profitability`),
    create: (data) => api.post('/api/v1/projects', data),
    update: (id, data) => api.patch(`/api/v1/projects/${encodeURIComponent(id)}`, data),
    setBudget: (id, data) => api.put(`/api/v1/projects/${encodeURIComponent(id)}/budget`, data),
    history: (id) => api.get(`/api/v1/projects/${encodeURIComponent(id)}/history`),
    assignMember: (id, data) => api.post(`/api/v1/projects/${encodeURIComponent(id)}/members`, data),
    removeMember: (id, userId) => api.del(`/api/v1/projects/${encodeURIComponent(id)}/members/${encodeURIComponent(userId)}`),
    remove: (id) => api.del(`/api/v1/projects/${encodeURIComponent(id)}`),
  },

  // Finance & Purchases
  finance: {
    summary: (params) => api.get('/api/v1/finance/summary', params),
    expenses: (params) => api.get('/api/v1/expenses', params),
    createExpense: (data) => api.post('/api/v1/expenses', data),
    updateExpense: (id, data) => api.patch(`/api/v1/expenses/${encodeURIComponent(id)}`, data),
    removeExpense: (id) => api.del(`/api/v1/expenses/${encodeURIComponent(id)}`),
  },

  purchases: {
    list: (params) => api.get('/api/v1/purchases', params),
    create: (data) => api.post('/api/v1/purchases', data),
    update: (id, data) => api.patch(`/api/v1/purchases/${encodeURIComponent(id)}`, data),
    recordAsExpense: (id) => api.post(`/api/v1/purchases/${encodeURIComponent(id)}/record-expense`),
    remove: (id) => api.del(`/api/v1/purchases/${encodeURIComponent(id)}`),
  },

  // Planning & Time
  planning: {
    tasks: (params) => api.get('/api/v1/tasks', params),
    createTask: (data) => api.post('/api/v1/tasks', data),
    updateTask: (id, data) => api.patch(`/api/v1/tasks/${encodeURIComponent(id)}`, data),
    removeTask: (id) => api.del(`/api/v1/tasks/${encodeURIComponent(id)}`),
    timeEntries: (params) => api.get('/api/v1/time-entries', params),
    createTimeEntry: (data) => api.post('/api/v1/time-entries', data),
    removeTimeEntry: (id) => api.del(`/api/v1/time-entries/${encodeURIComponent(id)}`),
  },

  // Documents
  documents: {
    list: (params) => api.get('/api/v1/documents', params),
    upload: (formData) => api.post('/api/v1/documents/upload', formData),
    createExternal: (data) => api.post('/api/v1/documents/external', data),
    link: (id, data) => api.post(`/api/v1/documents/${encodeURIComponent(id)}/links`, data),
    downloadUrl: (id) => `${apiBaseUrl}/api/v1/documents/${encodeURIComponent(id)}/download`,
    remove: (id) => api.del(`/api/v1/documents/${encodeURIComponent(id)}`),
  },

  // Collaboration & Notifications
  comments: {
    list: (entityType, entityId) => api.get('/api/v1/comments', { entity_type: entityType, entity_id: entityId }),
    create: (data) => api.post('/api/v1/comments', data),
    convertToTask: (id, data = {}) => api.post(`/api/v1/comments/${encodeURIComponent(id)}/convert-to-task`, data),
  },

  notifications: {
    list: () => api.get('/api/v1/notifications'),
    markRead: (id) => api.post(`/api/v1/notifications/${encodeURIComponent(id)}/read`),
    markAllRead: () => api.post('/api/v1/notifications/read-all'),
  },

  auditLogs: (limit = 100) => api.get('/api/v1/audit-logs', { limit }),

  proCapabilities: () => api.get('/api/v1/integrations/pro/capabilities'),

  // Sync
  sync: {
    push: (operations) => api.post('/api/v1/sync/push', { operations }),
    pull: (since) => api.get('/api/v1/sync/pull', { since }),
  },
};
