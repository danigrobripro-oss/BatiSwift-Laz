/**
 * Utilitaires purs pour la file de synchronisation hors ligne.
 * Les opérations confirmées conservent leur correspondance local/serveur
 * tant qu'une opération dépendante ou en conflit n'est pas résolue.
 */

const timestamp = (value) => {
  const parsed = Date.parse(value || '');
  return Number.isFinite(parsed) ? parsed : 0;
};

export function normalizeSyncQueue(operations = []) {
  const sorted = [...operations].sort((a, b) => {
    const aPosition = Number.isFinite(a.position) ? a.position : null;
    const bPosition = Number.isFinite(b.position) ? b.position : null;
    if (aPosition !== null && bPosition !== null && aPosition !== bPosition) {
      return aPosition - bPosition;
    }
    const aTime = timestamp(a.createdAt);
    const bTime = timestamp(b.createdAt);
    if (aTime !== bTime) return aTime - bTime;
    return String(a.id || '').localeCompare(String(b.id || ''));
  });
  return sorted.map((operation, index) => ({
    ...operation,
    position: index + 1,
    status: operation.status || 'pending',
  }));
}

export function nextQueuePosition(queue = []) {
  return queue.reduce((maximum, operation) => Math.max(maximum, Number(operation.position) || 0), 0) + 1;
}

export function remapValue(value, idMap) {
  if (typeof value === 'string') return idMap.get(value) || value;
  if (Array.isArray(value)) return value.map((item) => remapValue(item, idMap));
  if (!value || typeof value !== 'object') return value;
  if (typeof Blob !== 'undefined' && value instanceof Blob) return value;
  if (value instanceof Date) return value;
  const result = {};
  for (const [key, child] of Object.entries(value)) result[key] = remapValue(child, idMap);
  return result;
}

export function confirmedIdMap(queue = []) {
  const idMap = new Map();
  for (const operation of queue) {
    if (operation.status !== 'confirmed' || !operation.serverEntityId) continue;
    const localId = operation.localEntityId || operation.entityId;
    if (localId) idMap.set(localId, operation.serverEntityId);
  }
  return idMap;
}

export function rewriteQueueReferences(queue = [], idMap = confirmedIdMap(queue)) {
  const confirmedEntities = new Map();
  for (const operation of queue) {
    if (operation.status !== 'confirmed' || !operation.serverEntityId) continue;
    const localId = operation.localEntityId || operation.entityId;
    confirmedEntities.set(localId, {
      id: operation.serverEntityId,
      version: operation.serverVersion,
      updatedAt: operation.serverSnapshot?.updatedAt,
    });
  }

  for (const operation of queue) {
    if (operation.status === 'confirmed') continue;
    const localId = operation.localEntityId || operation.entityId;
    const confirmed = confirmedEntities.get(localId);
    if (confirmed) {
      operation.entityId = confirmed.id;
      if (operation.action === 'update') {
        if (confirmed.version !== null && confirmed.version !== undefined) {
          operation.baseVersion = confirmed.version;
        }
        if (confirmed.updatedAt) operation.baseUpdatedAt = confirmed.updatedAt;
      }
    } else if (idMap.has(localId)) {
      operation.entityId = idMap.get(localId);
    }
    operation.payload = remapValue(operation.payload, idMap);
    if (operation.remotePayload) operation.remotePayload = remapValue(operation.remotePayload, idMap);
  }
  return queue;
}

export function resultEntityForMutation(mutation, result) {
  if (result.entity) return result.entity;
  if (mutation.entityType === 'purchase' && result.purchase) return result.purchase;
  if (mutation.entityType === 'expense' && result.expense) return result.expense;
  return null;
}
