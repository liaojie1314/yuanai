/** 死信 HTTP 契约保留稳定标识及脱敏字段。 */
import { HttpResponse, http } from 'msw'
import { expect, it } from 'vitest'
import type { DlqEntry } from '@yuanai/types'

import { server } from '../../../tests/mocks/server'
import { listDlq, reconcileDlq, retryDlq } from '../admin'
import { API_BASE_URL } from '../client'

it('死信列表与操作只提交选中的稳定标识', async () => {
  const item: DlqEntry = {
    id: 'entry',
    runId: 'source',
    errorCode: 'MODEL_TIMEOUT',
    retryCount: 4,
    state: 'pending',
  }
  server.use(
    http.get(`${API_BASE_URL}/admin/queues/dlq`, () => HttpResponse.json({ items: [item] })),
    http.post(`${API_BASE_URL}/admin/dlq/entry/retry`, () => HttpResponse.json({ retried: 'new' })),
    http.post(`${API_BASE_URL}/admin/dlq/entry/manual-reconciliation`, async ({ request }) => {
      expect(await request.json()).toEqual({ note: 'review' })
      return HttpResponse.json({ runId: 'source', status: 'manual_reconciliation' })
    })
  )
  expect((await listDlq()).items).toEqual([item])
  expect(await retryDlq('entry')).toEqual({ retried: 'new' })
  expect((await reconcileDlq('entry', 'review')).status).toBe('manual_reconciliation')
})
