/** admin/me api client 的 URL 与序列化契约测试（MSW 打到 HTTP 边界）。 */

import { beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { HttpResponse, http } from 'msw'
import { server } from '../../../tests/mocks/server'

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
  http.get(`${BASE}/me/permissions`, () =>
    HttpResponse.json({
      items: [],
      total: 0,
      counts: { tool: 0, connection: 0, device: 0, memory: 0, automation: 0 },
      agentPaused: false,
    })
  ),
  http.put(`${BASE}/me/budgets`, async ({ request }) => {
    const body: unknown = await request.json()
    expect(body).toEqual({ monthlyCostCnyLimit: '10' })
    return HttpResponse.json({
      softWarnPercent: 80,
      monthlyTokenLimit: null,
      monthlyCostCnyLimit: '10.0000',
      dailyCostCnyLimit: null,
    })
  }),
]

describe('governance api clients', () => {
  beforeAll(() => {
    setTokenGetter(() => 'test-token')
  })
  beforeEach(() => server.use(...handlers))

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
    const saved = await meApi.putMyBudgets({ monthlyCostCnyLimit: '10' })
    expect(saved.monthlyCostCnyLimit).toBe('10.0000')
  })

  it('权限分页参数与撤销数量按实际接口传递', async () => {
    server.use(
      http.get(`${BASE}/me/permissions`, ({ request }) => {
        const params = new URL(request.url).searchParams
        expect(params.get('kind')).toBe('connection')
        expect(params.get('limit')).toBe('20')
        expect(params.get('offset')).toBe('40')
        return HttpResponse.json({ items: [], total: 41, agentPaused: false })
      }),
      http.post(`${BASE}/me/revoke-all/connections`, () => HttpResponse.json({ revoked: 2 }))
    )
    expect((await meApi.getMyPermissions('connection', 20, 40)).total).toBe(41)
    expect(await meApi.revokeAll('connections')).toEqual({ revoked: 2 })
  })

  it('诊断契约保留哈希、精确授权时限和新运行标识', async () => {
    server.use(
      http.get(`${BASE}/admin/agent-runs/source/diagnostic`, () =>
        HttpResponse.json({
          run: {
            id: 'source',
            status: 'failed',
            model: 'deepseek-v4-flash',
            estimatedCostCny: 0.12,
            goalHash: 'hash',
            goalStructure: 'str',
            reservedTokens: 0,
            reservedCostCny: 0,
          },
          timeline: [],
          steps: [],
          tools: [
            {
              id: 'tool',
              toolName: 'calculate',
              status: 'failed',
              argumentsHash: 'hash',
              argumentsStructure: { expression: 'str' },
              resultStructure: {},
              sideEffect: 'none',
              argumentsPreview: { expression: '1 + 1' },
            },
          ],
          contentExpiresAt: '2026-11-05T08:00:00Z',
        })
      ),
      http.post(`${BASE}/admin/agent-runs/source/steps/1/retry`, () =>
        HttpResponse.json({ runId: 'replacement', status: 'succeeded' }, { status: 202 })
      )
    )
    const diagnostic = await adminApi.getRunDiagnostic('source')
    expect(diagnostic.run.goalHash).toBe('hash')
    expect(diagnostic.tools[0]?.argumentsPreview).toEqual({ expression: '1 + 1' })
    expect(diagnostic.contentExpiresAt).toBe('2026-11-05T08:00:00Z')
    expect(await adminApi.retryRunStep('source', 1)).toEqual({
      runId: 'replacement',
      status: 'succeeded',
    })
  })

  it('主动授权与撤销使用限定运行和字段，不丢失 nullable 状态字段', async () => {
    server.use(
      http.post(`${BASE}/me/diagnostics/grant`, async ({ request }) => {
        expect(await request.json()).toEqual({
          runId: 'owned',
          fields: ['arguments'],
          durationMinutes: 15,
        })
        return HttpResponse.json({
          id: 'grant',
          runId: 'owned',
          fields: ['arguments'],
          durationMinutes: 15,
          expiresAt: '2026-11-05T08:00:00Z',
          status: 'approved',
          ticket: 'user-grant',
        })
      }),
      http.post(`${BASE}/me/diagnostics/grant/revoke`, () =>
        HttpResponse.json({
          id: 'grant',
          runId: 'owned',
          fields: ['arguments'],
          durationMinutes: 15,
          expiresAt: null,
          status: 'revoked',
          ticket: 'user-grant',
        })
      ),
      http.post(`${BASE}/admin/break-glass/request/deny`, () =>
        HttpResponse.json({
          id: 'request',
          targetUserId: 'owned',
          requestedBy: 'operator',
          ticket: 'INC-1',
          reason: 'diagnostics',
          fields: ['arguments'],
          durationMinutes: 15,
          runId: null,
          expiresAt: null,
          status: 'denied',
          approvedBy: 'security',
          decidedAt: '2026-11-05T08:00:00Z',
          mfaVerified: false,
          createdAt: '2026-11-05T07:00:00Z',
        })
      )
    )
    expect(
      (
        await meApi.grantMyDiagnostics({
          runId: 'owned',
          fields: ['arguments'],
          durationMinutes: 15,
        })
      ).runId
    ).toBe('owned')
    expect((await meApi.revokeMyDiagnostics('grant')).expiresAt).toBeNull()
    const denied = await adminApi.denyBreakGlass('request')
    expect(denied.status).toBe('denied')
    expect(denied.expiresAt).toBeNull()
  })
})
