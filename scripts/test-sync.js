import assert from 'node:assert/strict';
import {
  confirmedIdMap,
  nextQueuePosition,
  normalizeSyncQueue,
  remapValue,
  resultEntityForMutation,
  rewriteQueueReferences,
} from '../frontend/js/core/sync.js';

const queue = normalizeSyncQueue([
  { id: 'op-quote', entityId: 'quo_local', action: 'create', createdAt: '2026-01-01T00:00:03Z' },
  { id: 'op-contact', entityId: 'cnt_local', action: 'create', createdAt: '2026-01-01T00:00:01Z' },
  { id: 'op-project', entityId: 'prj_local', action: 'create', createdAt: '2026-01-01T00:00:02Z' },
]);
assert.deepEqual(queue.map((operation) => operation.id), ['op-contact', 'op-project', 'op-quote']);
assert.equal(nextQueuePosition(queue), 4);

const confirmed = [
  {
    id: 'op-contact',
    localEntityId: 'cnt_local',
    entityId: 'cnt_server',
    serverEntityId: 'cnt_server',
    status: 'confirmed',
  },
  {
    id: 'op-project',
    localEntityId: 'prj_local',
    entityId: 'prj_server',
    serverEntityId: 'prj_server',
    serverVersion: 3,
    serverSnapshot: { updatedAt: '2026-01-02T00:00:00Z' },
    status: 'confirmed',
  },
  {
    id: 'op-project-update',
    localEntityId: 'prj_local',
    entityId: 'prj_local',
    action: 'update',
    status: 'pending',
    payload: { clientId: 'cnt_local', projectId: 'prj_local', nested: [{ id: 'cnt_local' }] },
  },
];
const idMap = confirmedIdMap(confirmed);
assert.equal(idMap.get('cnt_local'), 'cnt_server');
rewriteQueueReferences(confirmed, idMap);
const dependent = confirmed.find((operation) => operation.id === 'op-project-update');
assert.equal(dependent.entityId, 'prj_server');
assert.equal(dependent.payload.clientId, 'cnt_server');
assert.equal(dependent.payload.projectId, 'prj_server');
assert.equal(dependent.payload.nested[0].id, 'cnt_server');
assert.equal(dependent.baseVersion, 3);
assert.equal(dependent.baseUpdatedAt, '2026-01-02T00:00:00Z');
assert.deepEqual(remapValue({ ids: ['cnt_local', 'other'] }, idMap), { ids: ['cnt_server', 'other'] });

assert.equal(
  resultEntityForMutation({ entityType: 'purchase' }, { purchase: { id: 'pur_server' } }).id,
  'pur_server',
);
assert.equal(
  resultEntityForMutation({ entityType: 'expense' }, { expense: { id: 'exp_server' } }).id,
  'exp_server',
);

console.log('Tests unitaires de synchronisation : ordre, références, versions et résultats OK.');
