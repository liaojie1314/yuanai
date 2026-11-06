/** 系统健康 HTTP 契约保留不可用状态与数据来源。 */
import { HttpResponse, http } from 'msw'
import { expect, it } from 'vitest'
import type { AdminSystemHealth } from '@yuanai/types'

import { server } from '../../../tests/mocks/server'
import { getSystemHealth } from '../admin'
import { API_BASE_URL } from '../client'

it('不把缺失 worker 和 null 队列值转换成正常零', async () => {
  const snapshot: AdminSystemHealth = {
    status: 'degraded',
    db: 'ok',
    redis: 'fail',
    source: 'database_and_redis',
    queues: {
      available: false,
      depth: null,
      processing: null,
      dlqDepth: null,
      oldestEnqueuedAt: null,
      consumedPreviousMinute: null,
      workerHeartbeats: {},
    },
    workers: { agent_worker: 'missing' },
    disk: null,
  }
  server.use(
    http.get(`${API_BASE_URL}/admin/system-health`, () => HttpResponse.json({ data: snapshot }))
  )
  expect(await getSystemHealth()).toEqual(snapshot)
})
