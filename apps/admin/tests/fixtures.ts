import type { AdminOverview, AdminSystemHealth, RunDiagnostic, User } from '@yuanai/types'

/** 所有测试身份和数据均为合成值。 */
export const USER: User = {
  id: 'admin-one',
  username: 'Admin One',
  email: 'admin@example.test',
  avatarUrl: null,
  createdAt: '2026-11-07T00:00:00Z',
  role: 'platform_admin',
  mfaEnabled: true,
}
export const QUEUE = {
  available: true,
  depth: 4,
  processing: 1,
  dlqDepth: 1,
  consumedPreviousMinute: 12,
  oldestEnqueuedAt: '2026-11-07T00:00:00Z',
  workerHeartbeats: { agent: '2026-11-07T00:00:00Z' },
}
export const OVERVIEW: AdminOverview = {
  since: '2026-11-07T00:00:00Z',
  source: 'database',
  runs: { total: 99, succeeded: 90, failed: 9, successRate: 90 / 99 },
  activeUsers: 8,
  tokens: 900,
  estimatedCostCny: 3,
  reservedTokens: 10,
  reservedCostCny: 1,
  latency: { p50Seconds: 4, p95Seconds: 8, averageQueueSeconds: 2 },
  failureHotspots: [{ code: 'SYNTHETIC_FAILURE', count: 9 }],
  safetyEvents: [],
  waitingBudget: 0,
  toolExecutions: { total: 10, succeeded: 8 },
  approvals: { total: 3, avgWaitSeconds: 3 },
  nodes: { total: 2, online: 1 },
}
export const HEALTH: AdminSystemHealth = {
  status: 'ok',
  db: 'ok',
  redis: 'ok',
  queues: QUEUE,
  workers: { 'synthetic-worker': 'ok' },
  disk: { totalBytes: 2 ** 30, usedBytes: 0, freeBytes: 2 ** 30 },
  source: 'database_and_redis',
}
export const DIAGNOSTIC: RunDiagnostic = {
  run: {
    id: 'run-1',
    status: 'failed',
    model: 'synthetic-model',
    estimatedCostCny: 1,
    goalHash: 'safe-hash',
    goalStructure: 'string',
    reservedTokens: 0,
    reservedCostCny: 0,
  },
  timeline: [{ sequence: 1, eventType: 'run.created', createdAt: '2026-11-07T00:00:00Z' }],
  steps: [
    {
      sequence: 1,
      kind: 'tool',
      status: 'failed',
      errorCode: 'SYNTHETIC_FAILURE',
      inputStructure: { query: 'string' },
      outputStructure: {},
    },
  ],
  tools: [
    {
      id: 'tool-1',
      toolName: 'calculate',
      status: 'failed',
      argumentsHash: 'args-hash',
      argumentsStructure: { expression: 'string' },
      argumentsPreview: { expression: 'authorized-content' },
      resultStructure: {},
      sideEffect: 'read_only',
    },
  ],
  contentExpiresAt: '2099-11-07T00:00:00Z',
}
