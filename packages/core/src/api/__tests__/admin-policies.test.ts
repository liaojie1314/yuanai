/** 策略合同保持版本、真实作用域与分页参数。 */
import { HttpResponse, http } from 'msw'
import { expect, it } from 'vitest'

import { server } from '../../../tests/mocks/server'
import { listAdminPolicies, listAdminRuns, publishAdminPolicy, listNodes } from '../admin'
import { API_BASE_URL } from '../client'

it('策略发布与分页请求保留明确主体和规则', async () => {
  server.use(
    http.get(`${API_BASE_URL}/admin/policies`, ({ request }) => {
      expect(new URL(request.url).searchParams.get('offset')).toBe('50')
      return HttpResponse.json({ versions: [], total: 50 })
    }),
    http.post(`${API_BASE_URL}/admin/policies`, async ({ request }) => {
      expect(await request.json()).toEqual({
        scope: 'platform',
        rules: { denied_tools: ['calculate'] },
      })
      return HttpResponse.json({
        id: 1,
        version: 1,
        scope: 'platform',
        rules: { denied_tools: ['calculate'] },
        tenantId: null,
        userId: null,
        assistantId: null,
        createdAt: '2026-11-06T00:00:00Z',
      })
    }),
    http.get(`${API_BASE_URL}/admin/agent-runs`, ({ request }) => {
      expect(new URL(request.url).searchParams.get('status')).toBe('failed')
      return HttpResponse.json([])
    }),
    http.get(`${API_BASE_URL}/admin/nodes`, ({ request }) => {
      expect(new URL(request.url).searchParams.get('offset')).toBe('50')
      return HttpResponse.json({ nodes: [] })
    })
  )
  expect((await listAdminPolicies('platform', 50, 50)).total).toBe(50)
  expect(
    (await publishAdminPolicy({ scope: 'platform', rules: { denied_tools: ['calculate'] } }))
      .version
  ).toBe(1)
  expect(await listAdminRuns('failed')).toEqual([])
  expect((await listNodes(50, 50)).nodes).toEqual([])
})
