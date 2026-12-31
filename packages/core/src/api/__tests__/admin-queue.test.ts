/** 队列 HTTP 契约区分真实零与不可用，保留完整窗口消费统计。 */
import { HttpResponse, http } from 'msw'
import { describe, expect, it } from 'vitest'
import type { QueueStats } from '@yuanai/types'

import { server } from '../../../tests/mocks/server'
import { getQueueStats } from '../admin'
import { API_BASE_URL } from '../client'

describe('admin queue contract', () => {
  it.each([true, false])('保留可用性与 nullable 数值：%s', async (available) => {
    const snapshot: QueueStats = {
      available,
      depth: available ? 0 : null,
      processing: available ? 2 : null,
      dlqDepth: available ? 1 : null,
      oldestEnqueuedAt: null,
      consumedPreviousMinute: available ? 3 : null,
      workerHeartbeats: {},
    }
    server.use(
      http.get(`${API_BASE_URL}/admin/queues`, () => HttpResponse.json({ data: snapshot }))
    )
    expect(await getQueueStats()).toEqual(snapshot)
  })
})
