/** admin/me api client 的 URL 与序列化契约测试（MSW 打到 HTTP 边界）。 */

import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { HttpResponse, http } from 'msw'
import { setupServer } from 'msw/node'

import { API_BASE_URL, setTokenGetter } from '../client'
import * as adminApi from '../admin'
import * as meApi from '../me'

const BASE = API_BASE_URL

const handlers = [
  http.get(`${BASE}/admin/overview`, ({ request }) => {
    expect(new URL(request.url).searchParams.get('hours')).toBe('24')
    return HttpResponse.json({
      data: {
        since: 'x',
        runs: { total: 1, succeeded: 1, failed: 0 },
        activeUsers: 1,
        tokens: 10,
        estimatedCostCny: 0.5,
        toolExecutions: { total: 1, succeeded: 1 },
        approvals: { total: 0 },
        nodes: { total: 1, online: 1 },
      },
    })
  }),
  http.put(`${BASE}/admin/feature-flags/tool.web_search.disabled`, async ({ request }) => {
    const body = (await request.json()) as Record<string, unknown>
    expect(body).toEqual({ enabled: true })
    return new HttpResponse(null, { status: 204 })
  }),
  http.post(`${BASE}/admin/models/deepseek-v4-flash/circuit`, async ({ request }) => {
    const body = (await request.json()) as Record<string, unknown>
    expect(body['state']).toBe('open')
    return new HttpResponse(null, { status: 204 })
  }),
  http.get(`${BASE}/me/permissions`, () => HttpResponse.json({ items: [], agentPaused: false })),
  http.put(`${BASE}/me/budgets`, async ({ request }) => {
    const body = (await request.json()) as Record<string, unknown>
    expect(body['monthlyCostCnyLimit']).toBe(10)
    return HttpResponse.json({ softWarnPercent: 80, monthlyCostCnyLimit: 10 })
  }),
]

const server = setupServer(...handlers)

describe('governance api clients', () => {
  beforeAll(() => {
    setTokenGetter(() => 'test-token')
    server.listen({ onUnhandledRequest: 'error' })
  })
  afterAll(() => server.close())

  it('请求打到预期 URL 与参数', async () => {
    const overview = await adminApi.getAdminOverview(24)
    expect(overview.runs.total).toBe(1)
    await expect(
      adminApi.updateFeatureFlag('tool.web_search.disabled', { enabled: true })
    ).resolves.toBeUndefined()
    await expect(adminApi.setModelCircuit('deepseek-v4-flash', 'open')).resolves.toBeUndefined()
  })

  it('me 接口按 camelCase 序列化', async () => {
    const perms = await meApi.getMyPermissions()
    expect(perms.agentPaused).toBe(false)
    const saved = await meApi.putMyBudgets({ monthlyCostCnyLimit: 10 })
    expect(saved.monthlyCostCnyLimit).toBe(10)
  })
})
